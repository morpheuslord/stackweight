# Load definitions

A definition set tells Stackweight how business activity turns into work for your
infrastructure. It has three main parts:

- **Drivers**: the business inputs, such as the number of users or messages per user.
- **Actions**: things the business does at a rate, each causing a list of operations
  (one API request, two database writes, 2 KiB stored).
- **Relations**: which resources in the scanned stack handle each operation.

An action can also spell out its [request](#requests) step by step (work on the CPU, data
pulled, calls to other services, the reply), and Stackweight then derives the operations and
relations itself.

Optional parts complete it: [**services**](#services) the app uses outside the scanned
stack, a **time profile** (how the day's load spreads over the hours), **usage** figures for
costs the load cannot measure, such as bytes stored, and four that a simulation over time uses:
the [**load profile**](#load-profile), the [**runtime**](#how-resources-work) (requests at once,
scaling, connection pools), and the [**clients** and **goals**](#clients-and-goals).

The load engine multiplies the action rates out, walks each operation along its relations,
and compares the demand on each resource with the capacity in the benchmark library. Every
figure keeps its derivation, which the web app shows in the inspector's "why" panel.

A project can hold several definition sets. Each save stores a new version, and an
evaluation uses the version the scenario names, then the project's default set, then the
most recently changed set. Without a definition set an evaluation prices cost only, and
usage-based cost components stay unpriced.

## An example

This set describes a small dating app on AWS. It runs against the `aws_dating_app` test
stack in `packages/core/tests/fixtures`. For a full traffic route (CDN, load balancer, API,
cache, database replica, queue workers and NAT egress) that fits the Terraform, Ansible,
CloudFormation and CDK versions of the same stack, see [the realistic example](getting-started/realistic-example.md).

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
| `rate` | A CEL expression giving events per second; it reads drivers as `drivers.<name>`. Leave it out for an action that others hand work to, or that the code starts |
| `ops` | Operation name to amount per event |
| `latency_ms` | How long one event holds resources; needed for `memory_mb` and `db_connection` |
| `runs_on` | For work done inside the stack (a queue consumer, a scheduled job): the resources the action runs on. Every operation of the action starts there, divided evenly |
| `then` | Actions it sets off, such as the workers of a queue: see [Hand work on](getting-started/request-flow.md#hand-work-on-then) |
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
| `disk_io` | count (reads and writes of a machine's or database's volume) | `disk_io_per_s` |
| `disk_bytes` | size (bytes it reads and writes) | `disk_bytes_per_s` |
| `custom:<name>` | count | `custom:<name>_per_s` |

Kubernetes clusters add two dimensions that no operation names, `pods` and `nodes`: what the load
makes an autoscaler start, against the most it may start.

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
| `via` | Gateways the traffic passes through, such as a NAT gateway (targets, as for `to`) |
| `bytes_each` | Bytes each unit of a counted operation moves, request and answer together |
| `consistency` | For `db_read` and `db_write` on a store billed by request units (DynamoDB): `eventual` (default), `strong` or `transactional` |
| `actions` | Only these actions' units take this relation (see below) |

A relation needs `to`, `via` or both. `then`, `replicate_to` and `miss_to` need `to`.

Counted operations carry bytes on their first hop, so cross-zone transfer and NAT processing
are priced. `bytes_each` sets the size; without it, database, cache and queue calls use an
assumed size and their lines are marked as assumed:

| Operation | Assumed bytes each |
|---|---|
| `db_read` | 2 KiB (a small query and a row or two back) |
| `db_write`, `cache_read`, `cache_write`, `queue_message` | 1 KiB |

Set `bytes_each` when the application moves more, such as large result sets or cached pages.
Replication to a standby or replica (`replicate_to`) is the store's own traffic and makes no
flow. A relation with `via` and `to` (S3 through a NAT gateway) also pays the leg from the
source to the gateway when they are in different zones.

DynamoDB counts request units from the same size: an eventually consistent read is half a
unit per 4 KB of item, a strong read one, a write one per 1 KB, and a transaction doubles
either. A 9 KiB item read eventually consistently is 1.5 read units.

Serverless time follows the load: a function's duration is each action's `latency_ms`
(rounded up to whole milliseconds) per invocation, or the `function_ms` routed to it, and a
Cloud Run service bills its requests' time shared by the requests an instance serves at once
(assumed a quarter of `max_instance_request_concurrency`). Give `avg_duration_ms` or
`instance_seconds_per_month` under `usage` when you know them.

`miss_to` is a target, or a hop with its own `split` and `then`, for misses that travel on:

```yaml
- op: object_get
  to: {type: aws_cloudfront_distribution}
  miss_ratio: 0.03
  miss_to:
    to: {type: aws_lb}
    then: {to: {type: aws_instance, tags: {role: api}}}
```

### Relations for some actions

By default every relation for an operation takes every action's units of it. A relation with
`actions` takes only the units of the actions it lists, and an action that some relation
names uses only the relations that name it for that operation; the others keep using the
relations without `actions`. So reads that must see the latest write can go to the primary
while every other read goes to the replica:

```yaml
- op: db_read
  to: {type: aws_db_instance, tags: {role: replica}}
- op: db_read
  actions: [login, place_order]
  to: {type: aws_db_instance, tags: {role: primary}}
```

An action whose operation no relation takes gets a warning.

Targets can be written as:

- an exact address: `aws_db_instance.main`, or a derived node such as
  `aws_db_instance.main#standby`;
- an address without an index, `aws_instance.api`, which matches every instance that `count`
  or `for_each` made;
- a pattern: `[*]` matches any one index and `*` matches any run of characters within one
  address segment;
- a selector `{type: aws_instance, tags: {role: api}}`, matching every resource of that type
  the stack declares whose tags hold each listed value. Selectors never match the nodes
  Stackweight derives (a Multi-AZ standby, a load balancer's zone nodes); add `derived` to
  match those instead: `{type: aws_db_instance, tags: {role: primary}, derived: standby}`.

A Kubernetes Ingress, Gateway or Service can be named too. It stands for what answers for it: the
load balancer the cloud makes for it, or else the workloads the Service selects. See
[Load on pods](getting-started/kubernetes.md#load-on-pods).

Selectors do not depend on how the stack names its resources, so one definition file fits every
version of the same stack, whether it is written for Terraform, Ansible, CloudFormation, CDK,
ARM or Bicep, whose addresses differ.

In a system of several deployments an address starts with its deployment
(`photos:aws_lambda_function.resize`). Without that part it means the resource in the first live
deployment that has it; see [Several deployments](getting-started/deployments.md).

Splits: `even` divides each share equally; `all` gives every target the full share;
`weighted` divides by `weights`; `by_zone` keeps each share in the source's zone and divides
it among every target only when none is in that zone.

Where traffic starts: an action with `runs_on` starts every operation on those resources.
Otherwise API requests, and actions without API requests, start outside the stack, and an
action's other operations start at the resources that handle its own API requests. Work
stays where it is: a unit that starts at a resource the relation targets stays on it, so
`cpu_ms` to the API servers lands on each server without moving between them.
Byte operations make data flows along each hop; the estimate prices them as NAT
processing, cross-zone transfer or internet egress. A `via` relation also adds a flow from
the source to the gateway when the two are not known to share a zone.

### Excluded and missing targets

When a scenario switches a target off, a split over several targets moves its share to the
ones still on. When every target is off, the demand is reported as not served with the
reason `target_excluded`, and the bottlenecks list it, so it does not vanish. A relation
whose target matches nothing in the scan is reported with the reason `no_match`. When `runs_on`
matches nothing, nobody does that work, so all of it is reported that way and it puts no load on
anything else. Replicas
and `all` splits do not move shares: a switched-off replica's share is not served.

## Requests

A request is worked on somewhere, pulls and stores data over the network, waits for the
answers and is sent back. Each of those costs money and takes capacity. Give an action a
`request` to say what happens, in order:

```yaml
actions:
  browse:
    rate: "drivers.views * drivers.users"
    request:
      path: [cloudflare_zone.shop, {type: aws_lb}]
      at: "aws_instance.api[*]"
      body: 1KB
      reply: 20KB
      memory: 64MiB
      steps:
        - {do: cache_read, to: upstash_redis_database.sessions, send: 200, receive: 2KB}
        - {do: db_read, to: mongodbatlas_advanced_cluster.catalogue, receive: 15KB, wait: 6ms}
        - {do: compute, time: 12ms}
```

| Key | Meaning |
| --- | --- |
| `path` | What the request passes through first, from the client inwards: a CDN, a load balancer. |
| `at` | Where it is handled. An action with `runs_on` (a queue worker, a scheduled job) is handled there and has no `at`, `path`, `body` or `reply`. |
| `body`, `reply` | Bytes from the client, and bytes sent back. |
| `memory` | Memory the handler holds for one request while it runs. |
| `steps` | What the handler does, in order. |

Each step has a `do`:

| `do` | What it is | Assumed wait | Assumed size, sent and received |
| --- | --- | --- | --- |
| `compute` | Work on the CPU, with `time` | - | - |
| `cache_read`, `cache_write` | A cache | 1 ms | 100 B, 1 KiB / 1 KiB, 0 |
| `db_read`, `db_write` | A database | 5 ms | 256 B, 2 KiB / 1 KiB, 0 |
| `object_get`, `object_put` | Object storage | 30 ms / 50 ms | none; give `receive` or `send` |
| `queue_message` | A queue or a stream | 10 ms | 1 KiB, 0 |
| `function` | Another function | 100 ms | 1 KiB, 1 KiB |
| `call` | Any other service | its `latency`, else 200 ms | 1 KiB, 3 KiB |
| `scan` | A query billed by the data it reads, with `scan` | 2 s | 1 KiB, 2 KiB |
| `push_notification` | A push service | 100 ms | 1 KiB, 0 |

and these settings:

- `to`: what it uses, written like a relation's target or `service.<name>`. Compute runs at
  `at` unless it says otherwise.
- `send`, `receive`: bytes per call. `wait`: how long the request waits for one answer.
- `times`: calls per request. `share`: the part of requests that run the step, such as 0.2
  for a cache that misses one time in five.
- `alongside: true`: it runs at the same time as the step before, so only the longer of the
  two counts towards the time.
- `via`: a gateway its traffic goes through. A NAT gateway is found from the subnet's route
  table when the step leaves the cloud, so this is rarely needed.
- `on_miss: true`: the step only runs when a cache misses, so `share` is the usual miss ratio.
  A [simulation](#load-profile) with an empty cache runs it for every request.
- `then`: actions the step sets off, such as the workers of the queue it writes to; see
  [Hand work on](getting-started/request-flow.md#hand-work-on-then).
- `label`: the name shown.

A step that uses something in another region or cloud also takes the way there and back, unless
you give its `wait`: a measured wait has it in it. See
[Several clouds](getting-started/deployments.md#several-clouds).

From the steps Stackweight works out:

- **the time**: CPU work plus the waits. It becomes the action's `latency_ms` unless you give
  one. A function is billed for all of it, so a slow outside API costs money even though the
  function only waits. When `at` is a function, each request also invokes it.
- **the data moved**: every step makes a flow each way, priced by where the two ends run:
  inside a zone, across zones or regions, through a NAT gateway, or out to the internet.
- **the load**: every step counts on the resource it uses, and is compared with its capacity.
- **the cost of one request**: each resource's monthly cost is divided among the actions that
  use it, so the evaluation gives a cost per month and per million requests for the path, the
  handler and each step.

Sizes and waits that are assumed are marked in the result. An operation can be in `ops` or
in the request, not both; use `ops` for anything the steps do not cover, such as `log_bytes`.

The evaluation also checks each step against the stack's own rules: a call that no security
group lets through, or a queue no role may write to, is listed as a step that would fail.

## Services

Most apps use services their infrastructure code does not declare: a payment API, a mail
service, a database made by hand. Stackweight finds the ones whose address is in the app's
settings (environment variables of functions, containers and projects, app settings, start
scripts) and shows them as unknown. It keeps the host name only, never the path, user or
password. Name them under `services` to say what they cost and what they can take:

```yaml
services:
  mail:
    kind: api
    host: api.resend.com
    label: Resend
    latency: 150ms
    price: {per_month: 20, per_call: "0.0009", included: {calls: 50000}}
    limits: {service_call_per_s: 10}
  reports_db:
    type: supabase_project
    region: ap-south-1
    attributes: {instance_size: small}
  warehouse:
    resource: snowflake_warehouse.reports
    price: {per_credit: 3}
```

A service is one of three things:

- `kind` (`api`, `database`, `cache`, `queue`, `storage`, `warehouse` or `other`): any
  service. With `host` it takes the place of the service found in the settings.
- `type`, with `attributes` and `region`: a resource the catalog knows, priced from the
  provider's published prices like one in the code.
- `resource`: an address in the stack that has no published price, to give it one.

Use it as `service.<name>` in a request step or a relation (for `resource`, use the address
itself). `cloud` and `region` say where it runs, which decides what traffic to it costs.
`latency` is how long a call takes. `limits` are the most it takes, by capacity dimension,
and show up next to the bottlenecks.

Prices are in US dollars, from the service's contract or pricing page: `per_month`,
`per_hour`, `per_credit`, `per_call`, `per_gb_out`, `per_gb_in`, `per_gb_month` and
`per_tb_scanned` (GB and TB of 10^9 and 10^12 bytes). `included` is what the plan already
covers each month: `calls`, `bytes_out`, `bytes_in`, `bytes_stored` and `bytes_scanned`. A
service without a price is shown as unknown and is never counted as free.

## Time profile

`time_profile` gives 24 hourly multipliers of average load, hour 0 to 23, that average 1.0.
The load engine uses it for the time-of-day chart when the scenario sets no profile of its
own. The profile shapes the day; `peak_factor` still sets the peak used for utilisation, so
set it at or above the profile's highest hour.

```yaml
time_profile: [0.60, 0.35, 0.22, 0.15, 0.12, 0.15, 0.30, 0.55, 0.86, 1.05, 1.10, 1.15,
               1.25, 1.25, 1.10, 1.05, 1.10, 1.25, 1.50, 1.85, 2.10, 2.15, 1.70, 1.10]
```

## Load profile

`load_profile` says how the load changes over time. With one, an evaluation also plays the load
through the stack step by step: instances are added and removed, queues fill and drain, credits
run out, requests fail and come back. The result says what breaks first, when, why, what would
hold and what the time costs. A scenario can set its own under `load_inputs`, and
`stackweight load --profile` one for a single run. How it works is in
[the load model](reference/load-model.md).

Every level is a multiple of the average load that the drivers give.

| `kind` | Shape | Settings |
|---|---|---|
| `steady` | The same all the time | `duration` |
| `day` | A smooth day that repeats and averages 1 | `peak` (the peak factor, else 2), `trough` (0.3), `peak_hour` (20), or `hours`: 24 multipliers averaging 1. Without any of them the `time_profile` is used when there is one |
| `week` | Seven of those days | The same, and `days`: seven multipliers, Monday first, averaging 1 |
| `spike` | Up, stays, comes back | `to`, `begin` (1), `at` (30m), `rise` (1m), `hold` (30m), `fall` (5m) |
| `ramp` | From one level to another | `to`, `begin`, `at`, `rise` |
| `launch` | A jump that fades | `to`, `begin`, `at`, `rise`, `half_life` (2h) |
| `points` | Your own figures, joined by straight lines | `points`: `[time, figure]` pairs; `unit`: `multiplier`, `requests_per_second` or `requests_per_minute` (these replace the drivers' average) |

Further settings:

- `duration` and `step`: how long to simulate, up to 31 days, and the length of a step. Both are
  chosen to fit when left out: 60 seconds for a day, a few seconds for a spike.
- `on_day: true`: multiply a spike, ramp or launch with the day's curve; `at` then counts from
  midnight.
- `repeats`: whether it starts again when it ends. Days and weeks do. It decides the state it
  starts from and whether the cost is given per month.
- `per_action`: a shape of its own for an action, such as a job that runs at night.
- `cold_cache: {at: 1h, warms_in: 15m}`: a cache that is emptied. Relations with a `miss_ratio`
  and steps with `on_miss` then go to the database every time until it is warm again. Most of the
  hits are back soon and the last ones take until `warms_in`.
- `events`: things that go wrong. `capacity` is the share that is left, `slower` how many times
  longer it takes to answer.

```yaml
load_profile:
  kind: spike
  to: 5
  rise: 2m
  hold: 40m
  per_action:
    nightly_report: {kind: points, points: [[0, 0], [1h, 0], [61m, 10], [2h, 10]]}
  events:
    - {target: aws_db_instance.main, at: 40m, lasts: 5m, slower: 4, label: Slow failover}
    - {target: aws_autoscaling_group.api, at: 50m, capacity: 0.5, label: One zone lost}
```

Durations are written as `90s`, `10m`, `36h` or a plain number of seconds.

## How resources work

`runtime` says what the stack's code does not: how a group of resources does its work. Sizes,
scaling policies, burst credits and volumes are read from the code, so most entries only need a
line or two. A later entry wins over an earlier one for the same resource.

```yaml
runtime:
  - target: aws_autoscaling_group.api
    concurrency: 32            # 8 workers with 4 threads each
    ready_after: 90s
    connections: [{to: aws_db_instance.main, per_instance: 16}]
  - target: kubernetes_deployment.web
    scaling: {min: 3, max: 30, metric: cpu, target: 70}
    hosts: {per_host: 8, count: 3, max: 10, group: aws_eks_node_group.main}
  - target: aws_db_instance.main
    lock: {share: 5%, held: 4ms}
```

| Setting | Meaning |
|---|---|
| `target` | The resources, written like a relation's target |
| `concurrency` | Requests one instance works on at once: worker processes times threads. No limit when left out |
| `instances`, `vcpus`, `memory` | The number and size of the instances, when the code does not say or the size is not known. `vcpus: 0.5` is half a CPU |
| `variability` | Spread of the CPU work: the standard deviation over the average. 1 by default, 0 when every request costs the same |
| `order` | `shared` (the default for CPU work) or `in_order`, for a program that does one thing at a time, such as Node.js. For a program with one event loop give it one CPU (`vcpus`) |
| `scaling` | `min`, `max`, `metric` (`cpu`, `memory`, `requests`, `concurrency`, `queue`), `target`, or `steps` with `above` and `add` or `add_percent` and a `scale_in` with `under` and `remove`; and the timing: `period`, `delay`, `points_out`, `points_in`, `cooldown_out`, `cooldown_in`, `warm_up`. What you leave out comes from the code, then from the platform's defaults |
| `ready_after` | Time from the launch of an instance to its first request |
| `cold_start` | Wait of the first request of a new function environment |
| `hosts` | The machines its containers run on: `per_host`, `count`, `max`, `ready_after`, and `group`, the node group whose cost follows |
| `connections` | Its connection pools: `to` and `per_instance` |
| `queue_limit` | Requests that may wait at one instance before new ones are refused |
| `lock` | The busiest row of a database: the `share` of the writes that lock it and how long each `held` it. Nothing in the code shows this, so it is your assumption |
| `hot_key` | Share of a table's traffic that goes to its busiest partition key |
| `reuse_connections` | `false` when every call to another service opens a new connection, which uses up the ports of a NAT gateway or an App Service plan |
| `unlimited_credits` | Whether a burstable size goes on for a charge without credits |

The database's CPU is only a limit when the definition says what a query costs. Add a step such
as `{do: compute, to: aws_db_instance.main, time: 4ms}` with the average CPU time of the
request's queries (`pg_stat_statements` shows it).

## Clients and goals

```yaml
clients: {timeout: 10s, retries: 2}
goals: {p95: 400ms, errors: 1%, queue_age: 5m}
```

| Setting | Meaning |
|---|---|
| `clients.timeout` | How long callers wait before they give up; 60 seconds when left out |
| `clients.retries` | How often they try again after a failure; 0 when left out |
| `clients.abandoned_work` | `true` when the application goes on working for callers that have gone |
| `clients.arrivals`, `clients.waits` | Spread of the gaps between requests (1) and of the waits for other services (0.5) |
| `goals.p95` | The response time 95% of the requests of every action stay within |
| `goals.errors` | The largest share of requests that may fail; 1% when left out |
| `goals.queue_age` | The longest a message may wait; 15 minutes when left out |

## Where the users are

`viewers` gives the share of users per place, adding up to 1. A CDN prices data out,
requests and data sent to the origin by the edge location that serves each viewer, so
CloudFront gets one line per place. Places: `united_states`, `canada`, `europe`, `india`,
`japan`, `australia`, `asia_pacific` (the rest of Asia Pacific), `middle_east`,
`south_africa` (Africa) and `south_america`. Without `viewers`, every viewer is near the
stack's region. A scenario (`load_inputs.viewers`) or the project settings can say
otherwise.

```yaml
viewers: {india: 0.8, united_states: 0.12, europe: 0.08}
```

Viewers outside the region's own place need prices downloaded by 1.0.0 or later,
which keeps every place's CloudFront prices in each region.

## Stored data over time

`bytes_stored` operations grow what a bucket, table or file system keeps. The estimate prices
month 1 of the stack unless a scenario (`load_inputs.month`, `stackweight evaluate --month`)
or the project settings say another: stored data is the starting `stored_bytes` figure
under `usage` plus that many months of growth. Two stores are worked out when no figure is
given:

- **CloudWatch log groups** keep what they ingest each month for `retention_in_days` (for
  ever when 0), up to the priced month, compressed to an assumed 15% of the ingested size.
- **RDS and Aurora backups** keep a full copy plus each day's written data for
  `backup_retention_period` days. AWS gives free backup storage up to the database storage
  provisioned in the region; only what the region's backups need beyond that is charged.

## Usage figures

Some costs depend on figures that requests and bytes do not give: what a bucket holds when
the estimate starts, a load balancer's open connections. `usage` gives them for the resources a target matches:

```yaml
usage:
  - target: {type: aws_s3_bucket}
    figures: {stored_bytes: 900GiB}
  - target: {type: aws_lb}
    figures: {active_connections: 600, new_connections_per_s: 12, rule_evaluations_per_s: 0}
```

Keys are the usage keys of the cost models (see the catalog reference); sizes such as
`900GiB` are bytes, and keys that end in `_per_s` are per second. A figure here replaces the
load's figure for the same resource and key, and stays the same at every scale of a load
sweep and every hour of the time profile. Figures given by hand (`stackweight evaluate
--usage`) replace both. A load balancer's capacity units are worked out hour by hour: each
hour takes its largest dimension, with load figures following the time profile and these
figures staying as given. Without `new_connections_per_s`, the load balancer's requests
open one new connection per ten requests (assumed).

## Checking a definition set

The server checks a set before it stores it and refuses one with errors (422 with
`diagnostics`). Each diagnostic has a level, a path such as `actions.send_message.rate` and a
message. Checks include unknown fields, unknown drivers in expressions, units that do not
fit the operation, relation cycles, `actions` that name no action, usage figures that are
not numbers or sizes, a time profile that does not average 1.0, expressions over the limits
and, against a scan, targets, `runs_on` and usage targets that match no resource (a
warning).

- In the web app, the definitions screen checks the set with the server and previews each
  action's trace: its rate, each operation and where the relations send it, and each step of
  its request. The form beside it edits drivers, rates, the steps' times and sizes, and the
  prices of outside services; an empty box means the assumed value. The script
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

The evaluation also lists every limit it knows (`limits`), which adds disk, connection pools,
ports, requests at once and account quotas, and says at what multiple of the average load each
is full with the instances its scaling may add. It gives each action's response time at average
and peak load too. See [the load model](reference/load-model.md).
