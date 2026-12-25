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
Total: 338.10 USD per month
Range: 326.43 to 357.56 USD per month
Coverage: 97% of resources (7 priced, 3 with assumptions, 26 free, 1 not priced, 0 excluded)
Could save 8.00 USD per month: CloudFront Pro flat-rate plan for aws_cloudfront_distribution.media (15.00 instead of 23.00; not in the total)

Bottlenecks (10 of 11, by peak use):
RANK  RESOURCE                           DIMENSION         PEAK USE  SATURATION SCALE
   1  aws_instance.api[0]                cpu_ms_per_s       1000.0%              0.1x
   2  aws_instance.api[1]                cpu_ms_per_s       1000.0%              0.1x
   3  aws_instance.api[2]                cpu_ms_per_s       1000.0%              0.1x
   4  aws_s3_bucket.media                object_put_per_s     42.9%             2.33x
   5  aws_instance.api[0]                network_bps          41.3%             2.42x
   6  aws_instance.api[1]                network_bps          41.3%             2.42x
   7  aws_instance.api[2]                network_bps          41.3%             2.42x
   8  aws_cloudfront_distribution.media  network_bps           4.1%             24.4x
   9  aws_s3_bucket.media                object_get_per_s      0.7%              147x
  10  aws_cloudfront_distribution.media  object_get_per_s      0.6%              167x
Saturation scale: the multiple of today's drivers at which peak use reaches 100%.

Unserved demand: none
Not assessable: 9 resource dimensions
  3  no benchmark for aws_instance on api_request_per_s
  2  no benchmark for aws_db_instance on db_write_per_s
  1  no benchmark for aws_lb on api_request_per_s
  1  no benchmark for aws_lb on network_bps
  1  no benchmark for aws_s3_bucket on network_bps
  1  storage growth per month is not compared with a capacity

Steps the stack's own rules do not allow:
  aws_instance.api[0] -> aws_db_instance.main: aws_security_group.api allows nothing out
  aws_instance.api[0] -> aws_s3_bucket.media: it has no role that allows anything on aws_s3_bucket.media
  aws_instance.api[1] -> aws_db_instance.main: aws_security_group.api allows nothing out
  aws_instance.api[1] -> aws_s3_bucket.media: it has no role that allows anything on aws_s3_bucket.media
  aws_instance.api[2] -> aws_db_instance.main: aws_security_group.api allows nothing out
  aws_instance.api[2] -> aws_s3_bucket.media: it has no role that allows anything on aws_s3_bucket.media
  aws_lb.api -> aws_instance.api[0]: aws_security_group.alb allows nothing out
  aws_lb.api -> aws_instance.api[1]: aws_security_group.alb allows nothing out
  aws_lb.api -> aws_instance.api[2]: aws_security_group.alb allows nothing out

Prices: aws aws-20261225T090210Z-f31ed8416e6f
```

## Reading the result

- **Bottlenecks** are the resource dimensions that have a capacity, ranked by peak use.
  Peak use above 100% means the resource cannot carry the peak load. `unbounded` means
  the demand is too large to hold as a number. `--top N` sets how many rows the table
  lists; the JSON has all of them.
- `pods` and `nodes` are for Kubernetes: what the load makes an autoscaler start, against the
  most it may start. See [Load on pods](kubernetes.md#load-on-pods).
- **Saturation scale** is the multiple of every count driver at which peak use reaches
  100%. `2.33x` means the bucket's write rate runs out at 2.33 times today's users, and `0.1x`
  that the servers' CPU is full at a tenth of them. `-` means it stays under 100% up to the
  largest scale searched.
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

## Load over time

An average and a peak don't say what a busy hour does. `stackweight load` shows how long each
action takes, how far each limit goes, and plays a load profile through the stack step by step:
instances are added, queues fill and drain, credits run out, requests fail and are tried again.
It says what breaks first, when and why, what would hold, and what that time costs.

### Describe how the application works

Three things are added to the definition file. The steps of a [request](../definitions.md#requests)
say what an action does and how long it takes. `runtime` says what the code of the stack doesn't:
how many requests one server works on at once and how many database connections it opens.
`load_profile` is the shape of the load, in multiples of its average. This is from the fixture
`packages/core/tests/fixtures/definitions/aws_autoscaled.yaml`, a shop with an Auto Scaling
group, a queue with a worker, and a database:

```yaml
actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      path: [aws_lb.web]
      at: aws_autoscaling_group.api
      body: 1KB
      reply: 30KB
      steps:
        - {do: compute, time: 18ms, label: Render the page}
        - {do: compute, to: aws_db_instance.main, time: 4ms, label: Queries}

runtime:
  - target: aws_autoscaling_group.api
    concurrency: 32
    connections: [{to: aws_db_instance.main, per_instance: 16}]

clients: {timeout: 10s, retries: 1}
goals: {p95: 500ms, errors: 1%, queue_age: 5m}

load_profile: {kind: day, peak: 2, trough: 0.3, peak_hour: 20}
```

Scaling policies, instance counts and machine sizes are read from the stack. The more of the
`time` figures are measured, the closer the result: take CPU time per request from your profiler
or monitoring, not response time. Every setting is explained under
[load profile](../definitions.md#load-profile), [how resources work](../definitions.md#how-resources-work)
and [clients and goals](../definitions.md#clients-and-goals).

### Response times and limits

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_realistic.rows.jsonl \
  --out shop-prices.jsonl.gz --source "fixture: made-up prices"

uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_autoscaled.yaml \
  --scenario shop.yaml
```

`shop.yaml` says how big the group's machines are, which is the way to try another size too:

```yaml
name: the shop
overrides:
  aws_autoscaling_group.api: {instance_type: m6i.large}
```

The output starts with the steady state:

```text
Scenario: the shop

Response time in ms, steady load:
ACTION        LOAD     PER S  IDLE  MEAN   P50   P95   P99
place_order   average  2.778  48.0  50.4  41.4   119   174
send_receipt  average  2.778   331   333   309   619   792
view_page     average  55.56  22.0  23.4  17.5  63.5  96.5
place_order   peak     5.556  48.0  60.9  46.8   157   241
send_receipt  peak     5.556   331   345   320   644   828
view_page     peak     111.1  22.0  29.5  20.3  87.0   141

Limits (7 of 7, the first to be full on top):
RESOURCE                   LIMIT                                    AVERAGE   PEAK  HOLDS UNTIL
aws_instance.worker[0]     requests at once                           23.1%  46.2%        4.33x
aws_db_instance.main       CPU                                        12.8%  25.6%        7.83x
aws_autoscaling_group.api  CPU                                        27.1%  54.2%        11.1x
aws_instance.worker[0]     CPU                                         3.5%   6.9%        28.8x
aws_autoscaling_group.api  requests at once                            2.2%   5.6%         142x
aws_autoscaling_group.api  bandwidth                                   0.9%   1.8%         338x
aws_autoscaling_group.api  connection pool to aws_db_instance.main     0.8%   1.7%         376x
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.
```

`IDLE` is the time with nothing else running, `MEAN` and the percentiles include waiting. A
response time is `no limit` when a limit is over 100%: then there is no steady state, only a growing
queue. `HOLDS UNTIL` counts the instances that scaling may add, but not the time this takes. That
is what the profile shows.

### When one figure is not enough

Close to a limit a response time depends on chance: two measurements of the same system can differ
by half. Where something is more than 85% busy, the table therefore gets one more column. With
100,000 users in `evening.yaml` instead of 60,000, the servers are 90% busy at peak:

```yaml
name: a good evening
overrides:
  aws_autoscaling_group.api: {instance_type: m6i.large}
load_inputs:
  driver_values: {users: 100000}
```

```text
Response time in ms, steady load:
ACTION        LOAD     PER S  IDLE  MEAN   P50   P95    P99   P95 RANGE
place_order   average   4.63  48.0  55.9  44.4   138    207
send_receipt  average   4.63   331   339   314   630    807
view_page     average  92.59  22.0  26.6  19.1  75.6    119
place_order   peak     9.259  48.0   174  94.2   599  1,128  522 to 688
send_receipt  peak     9.259   331   453   400   930  1,286
view_page     peak     185.2  22.0  98.5  48.2   359    685  312 to 413
Range: over 85% busy, chance decides. 8 of 10 measurements of ten minutes
should be in it.

Limits (7 of 7, the first to be full on top):
```

`P95` is still the best single figure. If you measure for ten minutes at that load, eight of ten
measurements should be in the range. In JSON the fields are `certain`, `mean_low_ms`,
`mean_high_ms`, `p95_low_ms` and `p95_high_ms`. The Over time page of the web app shows the range
under the figure, and for the moment you point at in the chart. Use such a figure as a sign that you
are close to the limit, not as a promise. How the range is worked out is in
[the load model](../reference/load-model.md#a-range-near-the-limit).

### Containers with a CPU limit

Pods with a CPU limit and ECS tasks run at full speed until they have used up their share of each
100 ms, and stand still until the next. Stackweight does the same. It takes for granted that a
container works on several requests in parallel. A program with one event loop, such as Node.js or
one uvicorn process, does not. Say so:

```yaml
runtime:
  - target: kubernetes_deployment.web
    order: in_order
```

Two results to look at: a small limit with long requests makes even a quiet service stand still,
and four pods with half a CPU answer slower than two with one.

### What a spike does

`--profile` replaces the profile of the file for one run. Five times the load, reached in two
minutes and held for 40:

```sh
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_autoscaled.yaml \
  --scenario shop.yaml --profile spike:to=5,rise=2m,hold=40m
```

```text
Profile: spike, 1.8 h in steps of 4 s, peak 5x the average at 00:32
Requests: 983,500, 25,827 failed (2.6%)
Breaks first: aws_autoscaling_group.api: CPU is over capacity from 00:31 for 7 min, needing 204% at the worst. Scaling reacts 5 min later and a new instance needs another 2 min to serve.

Over time (averages of requests, the worst of the rest):
TIME   PER S  SERVED  FAILED  P95 MS  FULLEST LIMIT                     USE  aws_instance.worker[0] WAIT  aws_autoscaling_group.api INSTANCES
00:00  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:09  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:17  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:26  152.1     133   25.9%  10,000  aws_autoscaling_group.api CPU  204.3%                          4 s                                    2
00:34  305.6   268.5   25.9%  10,000  aws_autoscaling_group.api CPU  204.3%                         36 s                                    6
00:43  305.6   303.7    0.0%     629  aws_autoscaling_group.api CPU   90.3%                        2 min                                    6
00:51  305.6   303.7    0.0%     151  aws_db_instance.main CPU        63.9%                        3 min                                    6
01:00  305.6   303.7    0.0%     151  aws_db_instance.main CPU        63.9%                        4 min                                    6
01:08  236.7     238    0.0%     151  aws_db_instance.main CPU        63.9%                        5 min                                    6
01:17  61.14   66.54    0.0%     111  aws_db_instance.main CPU        13.4%                        4 min                                    6
01:25  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    6
01:34  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
01:43  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2

What happens:
  00:31  SLOWS   place_order: 95% of requests take up to 10,000 ms from 00:31 for 12 min, over the goal of 500 ms (1 other action too).
  00:31  BREAKS  aws_autoscaling_group.api: CPU is over capacity from 00:31 for 7 min, needing 204% at the worst. Scaling reacts 5 min later and a new instance needs another 2 min to serve.
                 try: aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month: holds
  00:32  SLOWS   aws_instance.worker[0]: every worker is taken from 00:32 for 35 min; the work needs 115% of them.
                 try: aws_instance.worker[0]: run 2 instances instead of 1, 77.74 USD more per month: holds
  00:32  BREAKS  place_order: up to 26% of requests fail from 00:32 for 6 min (1 other action too).

What holds together, 298.92 USD more per month:
  1. aws_instance.worker[0]: run 2 instances instead of 1, 77.74 USD more per month
  2. aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month

Cost of this time: 4.97 USD, 2.25 USD more than at the usual load
Without a profile: 1111.66 USD per month
  aws_autoscaling_group.api: 3.75 on average

Assumed (change them in the definitions):
  ...

Not known, so not part of the simulation:
  service.mail service_call_per_s: no benchmark for outside_service on service_call_per_s
```

How to read it:

- Six servers can carry five times the load, so the steady limits look fine. The spike still
  breaks the group, because the metric that adds servers is read every five minutes and a new one
  needs two more. In between a quarter of the requests fail.
- `BREAKS` is refused or failed work, `SLOWS` a missed goal or a growing queue, `COSTS` a charge
  such as extra CPU credits, and `RISK` something close to a limit.
- Every `try` was played through the whole profile again. `holds` means the problem is gone. When
  something else breaks instead, the line says what.
- `What holds together` is the shortest list found with which nothing breaks.
- The cost is that of the simulated time: the instances that ran, the requests that were served.
  A fix is priced for a month, since servers kept ready before a rise are paid every day.
- `Assumed` lists what the stack and the definition don't say. `--assumptions` lists every
  figure with its source.
- `Not known` lists what has no known capacity. It is left out, never taken as unlimited without
  saying so.

Other profiles are `day:peak=3`, `week`, `ramp:to=4,rise=1h` and `launch:to=10,half_life=2h`. All
settings are in the [definition reference](../definitions.md#load-profile), and events such as a
failover or an emptied cache too.

### Replay a real day

`--csv` takes the requests per minute from your monitoring, a time and a figure on each line:

```text
time,requests
2026-12-01T00:00:00Z,1500
2026-12-01T01:00:00Z,1700
2026-12-01T02:00:00Z,1900
```

```sh
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_autoscaled.yaml \
  --scenario shop.yaml --csv requests.csv
```

The figures count all requests from outside. They are shared among the actions as the drivers
share them.

### In a pipeline

`--check` ends with exit code 3 when something breaks, so a pipeline can stop a change that
would not survive the profile. `--format json` writes `latency`, `limits` and `timeline`; the
fields are listed under [the result](../reference/load-model.md#the-result).

`stackweight evaluate --profile ...` adds the simulation to a normal evaluation. A profile can also
be part of a scenario, as `load_inputs.load_profile`.

How it works is in [the load model](../reference/load-model.md), and how close it comes to a
request simulator and to a real system on the [accuracy page](../reference/accuracy.md#load).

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
Bottlenecks (3 of 11, by peak use):
RANK  RESOURCE             DIMENSION     PEAK USE  SATURATION SCALE
   1  aws_instance.api[0]  cpu_ms_per_s   2000.0%             0.05x
   2  aws_instance.api[1]  cpu_ms_per_s   2000.0%             0.05x
   3  aws_instance.api[2]  cpu_ms_per_s   2000.0%             0.05x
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
