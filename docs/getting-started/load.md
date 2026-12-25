# Evaluate load and bottlenecks

`stackweight evaluate` answers the load questions for a stack: how much demand each
resource carries for a given amount of business activity, which resources run out of
capacity first, and at what multiple of today's activity they do. It prices the stack in
the same run, with the usage the load produces.

It needs three things besides the stack:

1. A price snapshot per provider, as for [`stackweight estimate`](estimate.md).
2. A load definition file that describes the application's activity.
3. A benchmark library with capacities. The library shipped with the package is used
   unless you give `--benchmarks DIR`.

Like `estimate`, it works offline and gives the same JSON for the same inputs.

## The definition file

A definition file has four parts. Drivers are the numbers that describe the business,
actions are what users do, operations are what each action costs the infrastructure, and
relations say which resources receive each operation. This is part of the file the
repository uses for its test stack, `packages/core/tests/fixtures/definitions/dating_app.yaml`:

```yaml
version: 1
drivers:
  users: {kind: count, value: 1000}
  messages_per_user: {kind: rate, value: 1, per: users, every: second}
  images_per_user: {kind: rate, value: 1, per: users, every: second}
  peak_factor: {kind: count, value: 3}

actions:
  upload_image:
    rate: "drivers.images_per_user * drivers.users * 0.5"
    ops: {api_request: 1, object_put: 1, bytes_in: 500KiB, db_write: 1, cpu_ms: 40}

relations:
  - op: object_put
    to: "aws_s3_bucket.media"
  - op: api_request
    to: "aws_lb.api"
    then: {to: "aws_instance.api[*]", split: even}
```

Rates are CEL expressions over the drivers. Peak load is average load times
`peak_factor`. A relation whose target matches no resource is a warning, not an error, so
the file keeps working as the stack changes. Warnings are printed on standard error;
errors stop the command with exit code 1 and one line per problem.

## Try it with the fixtures

The fixture prices are made up (every SKU starts with `FIXTURE-`); do not use them for a
real estimate.

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_dating_app.rows.jsonl \
  --out aws-fixture.jsonl.gz --source "fixture: made-up prices"

uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_dating_app \
  --prices aws-fixture.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/dating_app.yaml \
  --usage packages/core/tests/fixtures/usage/aws_dating_app.yaml
```

The output starts with the cost summary that `estimate` prints, then the load results:

```text
Scenario: baseline
Total: 341.45 USD per month
Range: 327.38 to 364.91 USD per month
Coverage: 97% of resources (7 priced, 3 with assumptions, 26 free, 1 not priced, 0 excluded)

Bottlenecks (8 of 8, by peak use):
RANK  RESOURCE                           DIMENSION         PEAK USE  SATURATION SCALE
   1  aws_s3_bucket.media                object_put_per_s     42.9%             2.33x
   2  aws_instance.api[0]                network_bps          41.3%             2.42x
   3  aws_instance.api[1]                network_bps          41.3%             2.42x
   4  aws_instance.api[2]                network_bps          41.3%             2.42x
   5  aws_cloudfront_distribution.media  network_bps           4.1%             24.4x
   6  aws_s3_bucket.media                object_get_per_s      0.7%              147x
   7  aws_cloudfront_distribution.media  object_get_per_s      0.6%              167x
   8  aws_nat_gateway.a                  network_bps           0.1%                 -
Saturation scale: the multiple of today's drivers at which peak use reaches 100%.

Unserved demand: none
Not assessable: 12 resource dimensions
  3  no benchmark for aws_instance on api_request_per_s
  3  no benchmark for aws_instance on cpu_ms_per_s
  2  no benchmark for aws_db_instance on db_write_per_s
  1  no benchmark for aws_lb on api_request_per_s
  1  no benchmark for aws_lb on network_bps
  1  no benchmark for aws_s3_bucket on network_bps
  1  storage growth per month is not compared with a capacity

Prices: aws aws-20261201T000000Z-f9b747dc0c9c
```

## Reading the result

- **Bottlenecks** are the resource dimensions that have a capacity, ranked by peak use.
  Peak use above 100% means the resource cannot carry the peak load. `unbounded` means
  the demand is too large to hold as a number. `--top N` sets how many rows the table
  lists; the JSON has all of them.
- `pods` and `nodes` are for Kubernetes: what the load makes an autoscaler start, against the
  most it may start. See [Load on pods](kubernetes.md#load-on-pods).
- **Saturation scale** is the multiple of every count driver at which peak use reaches
  100%. `2.33x` means the bucket's write rate runs out at 2.33 times today's users. `-`
  means it stays under 100% up to the largest scale searched.
- **Unserved demand** is demand that reaches no resource: its target is switched off in
  the scenario (`target excluded`) or matches nothing in the stack (`no match`).
- **Not assessable** counts the resource dimensions that carry demand but have no
  capacity to compare it with, grouped by reason. Add benchmark entries to assess them.

`--format json` gives the full evaluation: the estimate with every line item, the load
result with demand, utilisation, the working behind each figure (`trace`), the division of
operations by action and resource, the hops traffic takes (`routing.hops`), and the sweep
when asked for.

Each hop is one step along the relations: `source` and `target` (an address, or `internet`
where traffic enters the stack or leaves it through a `via` gateway), the `operation`, its
`unit` (`ops/s` for counted operations such as requests and writes, `B/s` for bytes,
`ms/s` for compute time, `MB` or `connections` for concurrency), `per_s_avg` at average load
and `by_action`, each action's part. A `via` resource is a hop of its own. The web
workspace's Load flow view draws the counted hops. Its wall time is left
out, so the same inputs give the same file, byte for byte.

## Usage figures and the load

The load engine produces monthly usage for the cost models (object requests, bytes
processed, data out), so `evaluate` needs no usage file for those. A figure in `--usage`
replaces the load's figure for the same address and key, and fills keys the load does not
produce, such as stored bytes.

In the example above the usage file sets every usage figure the cost depends on, so the
total matches `stackweight estimate` with the same file. Leave `--usage` out to price what
the load produces instead.

## Scenarios

A scenario file changes the stack or the load for one run, without editing the
Terraform. It holds the fields of a scenario: `name`, `overrides`, `toggles`,
`added_resources`, `attribute_fills`, `variable_fills`, `load_inputs` and `pricing`.

```yaml
name: double the users
load_inputs:
  driver_values: {users: 2000}
```

```sh
uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_dating_app \
  --prices aws-fixture.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/dating_app.yaml \
  --scenario double-users.yaml --top 3
```

```text
Scenario: double the users
...
Bottlenecks (3 of 8, by peak use):
RANK  RESOURCE             DIMENSION         PEAK USE  SATURATION SCALE
   1  aws_s3_bucket.media  object_put_per_s     85.7%             1.17x
   2  aws_instance.api[0]  network_bps          82.6%             1.21x
   3  aws_instance.api[1]  network_bps          82.6%             1.21x
```

Other changes a scenario can make:

```yaml
name: smaller fleet, no media bucket
overrides:
  aws_instance.api: {count: 2}                  # resize a group
  aws_db_instance.main: {instance_class: db.t3.large}
toggles:
  aws_s3_bucket.media: false                    # its demand shows as unserved
load_inputs:
  peak_factor: 2.5
pricing:
  discount_pct: {aws: 10}
```

An address that matches nothing in the stack stops the command with exit code 1.
`--adjustments FILE` replaces the scenario's `pricing` section.

## Sweep

`--sweep` evaluates the load and the cost at 20 driver scales from 0.1x to 5x and adds a
table of the monthly total and the highest peak use at each scale, with the resource
dimension it belongs to. Use it to see how cost and headroom move together as activity
grows.

Routing is linear in the action rates, so the sweep routes each action once, at one event
per second, and adds the actions up at each point's rates; this holds for any rate
expression, including actions whose rate does not follow the count drivers. Between points
only the resources whose usage changed are priced again. The points are computed coarse
first (both ends, then the middle, then the points between), so a partial result already
spans the whole range. On the 500-resource test stack a 20-point sweep takes about half a
second. On a terminal `stackweight evaluate` shows how far it has got on one line of
standard error, such as `Load sweep: point 7 of 20, 35%, about 10 s left`; `--quiet` hides
it (see the [progress line](../reference/cli.md#progress-line)).

## Progress in the web app

The web app shows the same steps while it calculates:

- After an upload, the scan's card shows the server's step under "Evaluating" with its
  counts and time left, and the card's bar fills as the baseline is evaluated.
- In the scan workspace, an edit shows a small progress pill over the diagram and fills the
  line under the scenario bar; the status bar shows "evaluating" with the percentage.
- An edited scenario is evaluated first without the sweep, so the figures come back fast.
  When the charts are open, the sweep follows and the sweep and heatmap charts show its
  progress ("Load sweep: point 7 of 20, about 12 s left"). Its first five points arrive on
  the progress stream as soon as they are computed, so the charts draw the whole range
  early and fill in the rest. The server keeps the result for a while
  (`EVALUATION_CACHE_MINUTES`), so reopening the charts shows it at once. Without load
  definitions the charts say there is no sweep instead of waiting.

The time left is estimated from the time taken so far and the share done, smoothed, and is
shown only once it is 2 seconds or more. Steps are weighted by their usual share of the run
time, so the percentage is close to, but not exactly, the share of time spent.

## Benchmarks

Capacities come from the library shipped with the package; the
[benchmark sources page](../benchmarks/SOURCES.md) lists every entry and where its figure
comes from. `--benchmarks DIR` loads every `*.yaml` file under `DIR` instead, in the same
format; check such a directory first with `stackweight benchmarks validate --dir DIR`.

See the [command-line reference](../reference/cli.md#stackweight-evaluate) for every option
and exit code.
