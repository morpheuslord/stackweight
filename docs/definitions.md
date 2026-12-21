# Load definitions

A definition set tells Stackweight how business activity turns into work for your
infrastructure. It has three parts:

- **Drivers**: the business inputs, such as the number of users or messages per user.
- **Actions**: things the business does at a rate, each causing a list of operations
  (one API request, two database writes, 2 KiB stored).
- **Relations**: which resources in the scanned stack handle each operation.

The load engine multiplies the action rates out, walks each operation along its relations,
and compares the demand on each resource with the capacity in the benchmark library. Every
figure keeps its derivation, which the web app shows in the inspector's "why" panel.

A project can hold several definition sets. Each save stores a new version, and an
evaluation uses the version the scenario names, then the project's default set, then the
most recently changed set. Without a definition set an evaluation prices cost only, and
usage-based cost components stay unpriced.

## An example

This set describes a small dating app on AWS. It runs against the `aws_dating_app` test
stack in `packages/core/tests/fixtures`.

```yaml
version: 1
drivers:
  users: {kind: count, value: 1000}
  messages_per_user: {kind: rate, value: 1, per: users, every: second}
  images_per_user: {kind: rate, value: 1, per: users, every: second}
  peak_factor: {kind: count, value: 3}

actions:
  send_message:
    rate: "drivers.messages_per_user * drivers.users"
    ops: {api_request: 1, db_write: 2, bytes_in: 2KiB, bytes_stored: 2KiB, push_notification: 1}
    latency_ms: 40ms
  upload_image:
    rate: "drivers.images_per_user * drivers.users * 0.5"
    ops: {api_request: 1, object_put: 1, bytes_in: 500KiB, db_write: 1, cpu_ms: 40}

relations:
  - op: api_request
    to: "aws_lb.api"
    then: {to: "aws_instance.api[*]", split: even}
  - op: db_write
    to: "aws_db_instance.main"
    replicate_to: "aws_db_instance.main#standby"
  - op: object_put
    to: "aws_s3_bucket.media"
  - op: push_notification
    via: "aws_nat_gateway.a"
    bytes_each: 4KiB
```

## Drivers

| Field | Meaning |
|---|---|
| `kind` | `count` (a number of things) or `rate` (events over time) |
| `value` | A number of zero or more |
| `per` | For a rate: the count driver it is per entity of, such as `users` |
| `every` | For a rate: `second`, `minute`, `hour`, `day` or `month` (required) |
| `unit`, `description` | Free text shown in the web app |

A rate with `per` is per entity: `20 per users per day` with 1,000 users is 20/86,400 events
per second for each user. Rates are converted to per second before actions read them.

A count driver named `peak_factor` sets how much higher peak load is than average. It is
never scaled. Without it the peak factor is 1, unless the scenario sets one.

The drivers panel in the workspace overrides driver values per scenario. Load sweeps scale
every count driver except `peak_factor`.

## Actions

| Field | Meaning |
|---|---|
| `rate` | A CEL expression giving events per second; it reads drivers as `drivers.<name>` |
| `ops` | Operation name to amount per event |
| `latency_ms` | How long one event holds resources; needed for `memory_mb` and `db_connection` |
| `description` | Free text |

Names of drivers and actions are lower case letters, digits and underscores, starting with a
letter. Expressions follow the same limits as the catalog: no I/O, and limits on length,
nesting and evaluation cost.

### Operations

| Operation | Amount | Demand dimension |
|---|---|---|
| `api_request`, `db_read`, `db_write`, `cache_read`, `cache_write`, `object_put`, `object_get`, `queue_message`, `function_invocation`, `push_notification` | count | `<operation>_per_s` |
| `function_ms` | duration | `function_ms_per_s` |
| `log_bytes` | size | `log_bytes_per_s` |
| `bytes_in`, `bytes_out` | size | `network_bps` (bytes per second) |
| `cpu_ms` | duration | `cpu_ms_per_s` |
| `memory_mb` | count (MB held per event) | `memory_mb`, as concurrency |
| `db_connection` | count | `connections`, as concurrency |
| `bytes_stored` | size | `storage_bytes`, as growth per month |
| `custom:<name>` | count | `custom:<name>_per_s` |

Sizes are written as `2KiB`, `500KB` or a plain number of bytes; `KB`, `MB` and `GB` are
powers of 1000 and `KiB`, `MiB` and `GiB` powers of 1024. Durations are written as `40ms`,
`2s` or a plain number of milliseconds. A size on a count operation is an error.

Concurrency uses Little's law: rate times `latency_ms`. An action without `latency_ms` puts
no demand on `memory_mb` or `connections`, and the set gets a warning.

## Relations

Each relation routes one operation. Every relation for an operation receives the
operation's full rate.

| Field | Meaning |
|---|---|
| `op` | The operation |
| `to` | The first resource or resources that handle it |
| `split` | How a share divides among several targets: `even` (default), `weighted`, `by_zone` or `all` |
| `weights` | Target to weight, with `split: weighted` |
| `then` | The next hop: `{to, split, weights, then}` |
| `replicate_to` | Targets that receive a copy of every unit, such as a database standby |
| `miss_ratio`, `miss_to` | The fraction that misses a cache or CDN and where it goes (set both) |
| `via` | Gateways the traffic passes through, such as a NAT gateway |
| `bytes_each` | Bytes each unit carries through `via` |

A relation needs `to`, `via` or both. `then`, `replicate_to` and `miss_to` need `to`.

Targets can be written as:

- an exact address: `aws_db_instance.main`, or a derived node such as
  `aws_db_instance.main#standby`;
- an address without an index, `aws_instance.api`, which matches every instance that `count`
  or `for_each` made;
- a pattern: `[*]` matches any one index and `*` matches any run of characters within one
  address segment;
- a selector `{type: aws_instance, tags: {role: api}}`, matching every resource of that type
  whose tags hold each listed value.

Splits: `even` divides each share equally; `all` gives every target the full share;
`weighted` divides by `weights`; `by_zone` keeps each share in the source's zone and divides
it among every target only when none is in that zone.

Where traffic starts: API requests, and actions without API requests, start outside the
stack. An action's other operations start at the resources that handle its API requests.
Byte operations make data flows along each hop; the estimate prices them as NAT
processing, cross-zone transfer or internet egress. A `via` relation also adds a flow from
the source to the gateway when the two are not known to share a zone.

### Excluded and missing targets

When a scenario switches a target off, a split over several targets moves its share to the
ones still on. When every target is off, the demand is reported as not served with the
reason `target_excluded`, and the bottlenecks list it, so it does not vanish. A relation
whose target matches nothing in the scan is reported with the reason `no_match`. Replicas
and `all` splits do not move shares: a switched-off replica's share is not served.

## Checking a definition set

The server checks a set before it stores it and refuses one with errors (422 with
`diagnostics`). Each diagnostic has a level, a path such as `actions.send_message.rate` and a
message. Checks include unknown fields, unknown drivers in expressions, units that do not
fit the operation, relation cycles, expressions over the limits and, against a scan,
targets that match no resource (a warning).

- In the web app, the definitions screen checks the set with the server and previews each
  action's trace: its rate, each operation and where the relations send it. The script
  view is a code editor (Monaco) that checks the YAML's shape as you type against
  `apps/web/lib/definitions/schema.json`, and underlines the lines the server's diagnostics
  point at. See [the script editor](getting-started/web.md#the-definitions-script-editor).
- The JSON Schema of a definition file comes from the core models:
  `stackweight schema export-definitions PATH` writes it. It checks field names, types and
  value ranges only; the cross-field checks above come from the server. Editors with YAML
  schema support (for example the YAML extension for VS Code) can use a copy of it through
  a `# yaml-language-server: $schema=PATH` comment at the top of the file.
- Over HTTP, `POST /api/v1/definition-sets/validate` with `{source_yaml, scan_id}` returns
  the diagnostics without saving. See the [HTTP API reference](reference/api.md).
- From Python, `stackweight.load.definitions.compile_definitions(text)` raises
  `DefinitionError` with every diagnostic, and `validate_against_graph(defs, graph)` checks
  targets against a stack graph.

## Capacity and bottlenecks

Utilisation is demand divided by the capacity a [benchmark entry](benchmarks/SOURCES.md)
gives for that resource and dimension. A resource with no matching entry is shown as not
assessable, never as idle. Bands are under 60 percent, 60 to 90 percent and over 90
percent, and bottlenecks are ranked by utilisation at peak. Each bottleneck also gets its
saturation scale: the multiple of today's count drivers at which its peak utilisation
reaches 100 percent.

Projects can add their own measured capacities by importing pgbench, sysbench, k6 or JMeter
output on the benchmarks screen; a project entry wins over a library entry for the same
resource.
