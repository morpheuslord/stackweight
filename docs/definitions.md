# Load definitions

A load definition says what your users do and what that asks of your infrastructure. It is one YAML file.
Stackweight needs it to say how much a stack carries, how long requests take, what a day or a spike does,
and what the traffic costs. This page explains everything the file can say.

New here? [Evaluate load and bottlenecks](getting-started/load.md#your-own-stack) builds a first file step
by step. This is the shortest useful one:

```yaml
version: 1
drivers:
  users: {kind: count, value: 20000}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      at: "aws_instance.api[*]"
      steps:
        - {do: compute, time: 18ms}
```

```sh
stackweight load ./infra --prices aws.jsonl.gz --definitions load.yaml
```

## The parts of a file

Only `version: 1` is required. A file is useful once it has `drivers` and `actions`.

| Key | What it holds |
| --- | --- |
| `version` | The format, always `1` |
| [`drivers`](#drivers) | The numbers that describe the business, such as users or orders a day |
| [`actions`](#actions) | What users or the system do, how often, and what each one does: its [`request`](#requests) or its [`ops`](#operations) |
| [`relations`](#relations) | Which resources receive each operation in `ops`. Not needed for a `request`, which names them itself |
| [`services`](#services) | What the app uses outside the scanned stack, with its price and limits |
| [`time_profile`](#time-profile) | How the day's load spreads over the hours, for the monthly cost |
| [`load_profile`](#load-profile) | The load over time that a simulation plays |
| [`runtime`](#how-resources-work) | How resources work: requests at once, scaling, connection pools |
| [`clients`, `goals`](#clients-and-goals) | How callers wait and try again, and what counts as good enough |
| [`viewers`](#where-the-users-are) | Where the users are, for the price of a CDN |
| [`usage`](#usage-figures) | Figures the load cannot measure, such as bytes stored |

There are two ways to say what an action does. A **request** lists its steps in order and names what each
one uses. It gives response times, and it is the one to start with. **Operations** count what one event
does, and `relations` say where each count goes. An action can have both, for different things.

The load engine multiplies the action rates out, follows each operation to the resources that handle it,
and compares the demand on each resource with its capacity. Every figure keeps its derivation, which the
web app shows in the inspector's "why" panel.

In the web app a project can hold several definition sets. Each save stores a new version, and an
evaluation uses the version the scenario names, then the project's default set, then the
most recently changed set. Without a definition set an evaluation prices cost only, and
usage-based cost components stay unpriced.

A key given twice in one place is a mistake that YAML readers pass over: only the last one counts.
Stackweight warns about it with the key and its line.

### How values are written

| Value | Written as |
| --- | --- |
| Size | `2KiB`, `500KB` or a plain number of bytes. `KB`, `MB`, `GB` and `TB` are powers of 1000; `KiB`, `MiB`, `GiB` and `TiB` powers of 1024 |
| Time of one piece of work: `time`, `wait`, `latency`, `latency_ms`, `p95`, `held`, `cold_start`, `cpu_ms` | `250us`, `40ms`, `2s`, or a plain number of **milliseconds** |
| Time in a load over time: `at`, `rise`, `hold`, `timeout`, `queue_age`, `ready_after` and every other setting there | `90s`, `10m`, `36h`, or a plain number of **seconds** |
| Share: `errors`, `capacity`, `lock.share`, `hot_key` | `1%` or `0.01` |
| Names of drivers, actions and services | Lower case letters, digits and underscores, starting with a letter |

## An example with operations

This set describes a small dating app on AWS. It runs against the `aws_dating_app` test
stack in `packages/core/tests/fixtures`:
[Bottlenecks, unserved demand and blocked steps](getting-started/load.md#bottlenecks-unserved-demand-and-blocked-steps)
shows the command and its result. For a full traffic route (CDN, load balancer, API,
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

```yaml
drivers:
  users: {kind: count, value: 20000, unit: users, description: People who open the app on one day}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
  nightly_jobs: {kind: rate, value: 24, every: day}
  peak_factor: {kind: count, value: 3}
```

| Field | Meaning |
| --- | --- |
| `kind` | `count` (a number of things) or `rate` (events over time) |
| `value` | A number of zero or more |
| `per` | For a rate: the count driver it is per entity of, such as `users` |
| `every` | For a rate, required: `second`, `minute`, `hour`, `day` or `month` |
| `unit`, `description` | Free text shown in the web app |

A rate with `per` is per entity: `20 per users per day` with 1,000 users is 20/86,400 events
per second for each user, so an action multiplies it by the users: `drivers.pages_per_user * drivers.users`.
A rate without `per` is a total. Rates are converted to per second before actions read them.

A count driver named `peak_factor` sets how much higher peak load is than average. It is
never scaled. Without it the peak factor is 1, unless the scenario sets one.

A count driver named for people (`users`, or a name that ends in `users`, `customers`, `visitors`,
`players`, `members` or `people`) is the one behind sentences such as "holds up to 106,666 users". When no
name says so and there is only one count driver, it is that one.

The drivers panel in the workspace overrides driver values per scenario, and so does `driver_values` in a
[scenario file](getting-started/load.md#scenarios). Load sweeps scale every count driver except
`peak_factor`.

## Actions

```yaml
actions:
  view_page:
    description: The page is rendered from the database
    rate: drivers.users * drivers.pages_per_user
    request:
      path: [aws_lb.web]
      at: "aws_instance.api[*]"
      reply: 30KB
      steps:
        - {do: compute, time: 18ms}
    ops: {log_bytes: 1KB}

  build_report:
    rate: drivers.nightly_jobs
    runs_on: "aws_instance.worker[*]"
    ops: {cpu_ms: 30s, memory_mb: 512, db_read: 400}
    latency_ms: 45s
```

| Field | Meaning |
| --- | --- |
| `rate` | A CEL expression giving events per second; it reads drivers as `drivers.<name>`. Leave it out for an action that others hand work to, or that the code starts |
| `request` | What one event does, step by step: see [Requests](#requests) |
| `ops` | What one event does, counted: operation name to amount. An action needs `request`, `ops` or both |
| `latency_ms` | How long one event holds resources; needed for `memory_mb` and `db_connection`. Worked out from the steps when there is a `request` |
| `runs_on` | For work done inside the stack (a queue consumer, a scheduled job): the resources the action runs on. Every operation of the action starts there, divided evenly |
| `then` | Actions it sets off, such as the workers of a queue, each with `action`, `times`, `share`, `batch`, `through`, `message` and `wait`: see [Hand work on](getting-started/request-flow.md#hand-work-on-then) |
| `description` | Free text |

Expressions follow the same limits as the catalog: no I/O, and limits on length,
nesting and evaluation cost.

### Work that is always there

Containers that run all day, syncs and sweeps take their part whether ten people use the system or a thousand.
Say so in two places:

- Give the action a rate that has no count driver in it, such as a rate driver without `per`. It then stays as it
  is when the users grow.
- Give it a `steady` shape under `per_action` of the [load profile](#load-profile). It then stays as it is at the
  peak too. Without that it is as many times busier at the peak as everything else.

```yaml
version: 1
drivers:
  users: {kind: count, value: 10}
  views: {kind: rate, value: 360, per: users, every: hour}
  containers: {kind: rate, value: 1, every: minute}
  peak_factor: {kind: count, value: 3}
actions:
  view:
    rate: drivers.users * drivers.views
    ops: {cpu_ms: 1, memory_mb: 500}
    latency_ms: 200ms
  containers:
    description: Containers that run all day and hold 600 MB
    rate: drivers.containers
    ops: {memory_mb: 600}
    latency_ms: 60s
relations:
  - {op: cpu_ms, to: aws_instance.app}
  - {op: memory_mb, to: aws_instance.app}
runtime:
  - {target: aws_instance.app, vcpus: 2, memory: 4GiB}
load_profile:
  kind: day
  peak: 3
  per_action:
    containers: {kind: steady}
```

One event a minute that lasts a minute is one that is always there. On this server the containers take 600 of 4,096 MB,
and at the peak ten users take 300 MB. The other 3,496 MB are for users, so it holds 116 of them. Without the last three
lines the containers count three times at the peak and it holds 76. With a rate such as `drivers.users / 600`, the
containers would grow with the users and it would hold 19.

What scales follows the same rule: pods, nodes and instances are added at the peak for the work that is busier then.
Say that pods are kept at a quarter of a CPU each, views take half a CPU on average and three times that at the peak,
and syncs always take one CPU. An autoscaler then runs 10 pods at the peak when the syncs are `steady`, and 18 when
they are not.

A number works as well as a driver, but write `1.0 / 60`: `1 / 60` divides whole numbers, which gives 0.

## Operations

`ops` lists what one event does. Each operation puts demand on one dimension, which is what a capacity is
given for:

| Operation | Amount | Demand dimension |
| --- | --- | --- |
| `api_request`, `db_read`, `db_write`, `cache_read`, `cache_write`, `object_put`, `object_get`, `queue_message`, `function_invocation`, `push_notification` | count | `<operation>_per_s` |
| `service_call` | count (requests to another service) | `service_call_per_s` |
| `function_ms` | duration | `function_ms_per_s` |
| `log_bytes` | size | `log_bytes_per_s` |
| `scan_bytes` | size (data that a query billed by the terabyte reads) | `scan_bytes_per_s` |
| `bytes_in`, `bytes_out` | size | `network_bps` (bytes per second) |
| `cpu_ms` | duration | `cpu_ms_per_s` |
| `memory_mb` | count (MB held per event) | `memory_mb`, as concurrency |
| `db_connection` | count (a connection that stays open: to a database, or of a client to SignalR or Web PubSub) | `connections`, as concurrency |
| `bytes_stored` | size | `storage_bytes`, as growth per month |
| `disk_io` | count (reads and writes of a machine's or database's volume) | `disk_io_per_s` |
| `disk_bytes` | size (bytes it reads and writes) | `disk_bytes_per_s` |
| `custom:<name>` | count | `custom:<name>_per_s` |

Kubernetes clusters add two dimensions that no operation names, `pods` and `nodes`: what the load
makes an autoscaler start, against the most it may start.

A size on a count operation is an error. An operation that no relation takes puts load on nothing, and gets
a warning.

Concurrency uses Little's law: rate times `latency_ms`. An action without `latency_ms` puts
no demand on `memory_mb` or `connections`, and the set gets a warning.

## Relations

Each relation routes one operation of the actions' `ops`. Every relation for an operation receives the
operation's full rate.

```yaml
relations:
  # through the load balancer to the servers, evenly
  - op: api_request
    to: aws_lb.web
    then: {to: "aws_instance.api[*]", split: even}
  # the first server takes three parts of five
  - op: cpu_ms
    to: "aws_instance.api[*]"
    split: weighted
    weights: {"aws_instance.api[0]": 3, "aws_instance.api[1]": 1, "aws_instance.api[2]": 1}
  # each server reads from the cache in its own zone; 5% of the reads miss and go to the database
  - op: cache_read
    to: "aws_elasticache_cluster.pages[*]"
    split: by_zone
    miss_ratio: 0.05
    miss_to: aws_db_instance.replica
    bytes_each: 12KiB
  # every write also reaches the standby
  - op: db_write
    to: aws_db_instance.main
    replicate_to: "aws_db_instance.main#standby"
  # a table billed by request units, read with strong consistency
  - op: db_read
    actions: [checkout]
    to: aws_dynamodb_table.orders
    consistency: strong
  # a service on the internet, reached through the NAT gateway
  - op: push_notification
    via: aws_nat_gateway.a
    bytes_each: 4KiB
```

| Field | Meaning |
| --- | --- |
| `op` | The operation |
| `to` | The first resource or resources that handle it: see [Targets](#targets) |
| `split` | How a share divides among several targets: `even` (default), `weighted`, `by_zone` or `all` |
| `weights` | Target to weight, with `split: weighted` |
| `then` | The next hop: `{to, split, weights, then}` |
| `replicate_to` | Targets that receive a copy of every unit, such as a database standby |
| `miss_ratio`, `miss_to` | The fraction that misses a cache or CDN and where it goes (set both) |
| `via` | Gateways the traffic passes through (targets, as for `to`). A NAT gateway is found from the route table: see [The way out](#the-way-out-of-a-private-network) |
| `bytes_each` | Bytes each unit of a counted operation moves, request and answer together |
| `consistency` | For `db_read` and `db_write` on a store billed by request units (DynamoDB): `eventual` (default), `strong` or `transactional` |
| `actions` | Only these actions' units take this relation (see below) |

A relation needs `to`, `via` or both. `then`, `replicate_to` and `miss_to` need `to`.

Counted operations carry bytes on their first hop, so cross-zone transfer and NAT processing
are priced. `bytes_each` sets the size; without it, database, cache and queue calls use an
assumed size and their lines are marked as assumed:

| Operation | Assumed bytes each |
| --- | --- |
| `db_read` | 2 KiB (a small query and a row or two back) |
| `db_write`, `cache_read`, `cache_write`, `queue_message` | 1 KiB |
| `service_call` | 4 KiB |

Set `bytes_each` when the application moves more, such as large result sets or cached pages.
Replication to a standby or replica (`replicate_to`) is the store's own traffic and makes no
flow.

DynamoDB counts request units from the same size: an eventually consistent read is half a
unit per 4 KB of item, a strong read one, a write one per 1 KB, and a transaction doubles
either. A 9 KiB item read eventually consistently is 1.5 read units.

Serverless time follows the load: a function's duration is each action's `latency_ms`
(rounded up to whole milliseconds) per invocation, or the `function_ms` routed to it, and a
Cloud Run service bills its requests' time shared by the requests an instance serves at once
(assumed a quarter of `max_instance_request_concurrency`). Give `avg_duration_ms` or
`instance_seconds_per_month` under `usage` when you know them. A load that is played over time
needs no such guess: an instance is billed from its first request until it has none left, rounded
up to 100 ms, those kept as the minimum cost the idle price the rest of the time, and with
`cpu_idle = false` an instance costs for as long as it exists.

`miss_to` is a target, or a hop with its own `split` and `then`, for misses that travel on:

```yaml
- op: object_get
  to: {type: aws_cloudfront_distribution}
  miss_ratio: 0.03
  miss_to:
    to: {type: aws_lb}
    then: {to: {type: aws_instance, tags: {role: api}}}
```

#### The way out of a private network

What a server in a private subnet sends to and gets from a service outside its network, such as
S3, DynamoDB, SQS, another region or another provider, takes the way that the code of the
network gives:

| In the code | What is charged |
| --- | --- |
| A route to a NAT gateway (AWS), or a NAT gateway on the subnet (Azure) | Each GB, both ways. On AWS also the way to a gateway in another zone, both ways |
| A gateway endpoint for S3 or DynamoDB in the route table, or a service endpoint on the Azure subnet | Nothing |
| An interface endpoint with private DNS, or an Azure private endpoint | The endpoint's own price for each GB |
| A route to an internet gateway | No gateway charge |

Where the code does not give the way, such as a subnet that another stack makes, the result has
a warning that says so. Name the gateway with `via` there: it wins over what the code gives.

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

### Targets

Wherever the file names a resource (`to`, `at`, `via`, `runs_on`, `target` and so on), a target can be
written as:

- an exact address: `aws_db_instance.main`, or a derived node such as
  `aws_db_instance.main#standby`;
- an address without an index, `aws_instance.api`, which matches every instance that `count`
  or `for_each` made;
- a pattern: `[*]` matches any one index and `*` matches any run of characters within one
  address segment;
- a selector `{type: aws_instance, tags: {role: api}}`, matching every resource of that type
  the stack declares whose tags hold each listed value. Google Cloud's labels, the `tag` blocks
  of an Auto Scaling group, and `default_tags` or `default_labels` of a Terraform provider count
  too. Selectors never match the nodes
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

### How traffic divides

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
whose target matches nothing in the scan is reported with the reason `no_match`. When `runs_on`,
or the `at` of a request, matches nothing, nobody does that work, so all of it is reported that way
and it puts no load and no traffic on anything else. Replicas and `all` splits do not move shares: a
switched-off replica's share is not served.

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
| `path` | A list of what the request passes through first, from the client inwards: a CDN, a load balancer. Leave it out when clients reach the handler directly. |
| `url` | What is asked for, such as `GET /api/cart` or `https://shop.example.com/checkout`, in place of `at`: the rules in the code say who handles it. See [Requests by url](#requests-by-url). |
| `headers` | With `url`: header values that a rule may look at, such as `{x-beta: "yes"}`. |
| `at` | Where it is handled. An action with `runs_on` (a queue worker, a scheduled job) is handled there and has no `at`, `path`, `body` or `reply`. |
| `body`, `reply` | Bytes from the client, and bytes sent back. |
| `memory` | Memory the handler holds for one request while it runs. |
| `steps` | What the handler does, in order. At least one. |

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

| Setting | Meaning | If left out |
| --- | --- | --- |
| `to` | What it uses, written like [a relation's target](#targets) or `service.<name>` | required, but `compute` then runs at `at` |
| `time` | CPU time, for `compute` only: see [how to measure it](getting-started/load.md#where-the-times-come-from) | required for `compute` |
| `scan` | Bytes the query reads, for `scan` only | required for `scan` |
| `send`, `receive` | Bytes per call | assumed, see the table above |
| `wait` | How long the request waits for one answer | assumed, see the table above |
| `times` | Calls per request | 1 |
| `share` | The part of requests that run the step, such as 0.2 for a cache that misses one time in five | 1 |
| `alongside` | `true`: it runs at the same time as the step before, so only the longer of the two counts towards the time | `false` |
| `via` | A gateway its traffic goes through | Found from the code of the network: see [The way out](#the-way-out-of-a-private-network). Only needed where a warning says that the way cannot be read |
| `on_miss` | `true`: the step only runs when a cache misses, so `share` is the usual miss ratio. A [simulation](#load-profile) with an empty cache runs it for every request. Take the ratio from a busy hour: where entries expire, more requests keep more of them alive, so the ratio of a quiet hour is too high for the peak and the stack looks full too early | `false` |
| `then` | Actions the step sets off, such as the workers of the queue it writes to: see [Hand work on](getting-started/request-flow.md#hand-work-on-then) | nothing |
| `label` | The name shown | made from what the step does |

This action uses most of them. A profile page reads a cache, goes to the database for the one visitor in
ten that is not in it, asks two services at the same time, and puts a message on a queue:

```yaml
actions:
  view_profile:
    rate: drivers.users * drivers.views
    request:
      at: "aws_instance.api[*]"
      body: 1KB
      reply: 25KB
      memory: 8MiB
      steps:
        - {do: cache_read, to: aws_elasticache_cluster.pages, receive: 4KB}
        - {do: db_read, to: aws_db_instance.main, share: 0.1, on_miss: true, times: 3, wait: 4ms}
        - {do: call, to: service.search, send: 1KB, receive: 6KB, label: Similar people}
        - {do: call, to: service.ads, alongside: true, wait: 120ms}
        - {do: compute, time: 9ms, label: Render}
        - {do: compute, to: aws_db_instance.main, time: 3ms, share: 0.1, on_miss: true, label: Queries}
        - {do: queue_message, to: aws_sqs_queue.visits, send: 500, then: [{action: count_visit}]}

  count_visit:
    runs_on: "aws_instance.worker[*]"
    request:
      steps:
        - {do: compute, time: 2ms}
```

A `db_read` or `db_write` step counts the queries, the data and the waiting. The CPU that the queries take
on the database is a `compute` step with `to:` the database, as above.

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
  use it. Traffic goes by the bytes each one moves, requests and work time by what each one
  causes, and what is there anyway (an instance, a disk) by their calls. The evaluation gives a
  cost per month and per million requests for the path, the handler and each step.

Sizes and waits that are assumed are marked in the result. An operation can be in `ops` or
in the request, not both; use `ops` for anything the steps do not cover, such as `log_bytes`.

The evaluation also checks each step against the stack's own rules: a call that no security
group lets through, or a queue no role may write to, is listed as a step that would fail.

### Requests by url

The code often says itself which servers answer a request: the listeners and rules of a load balancer,
the routes of an API, the behaviours of a CDN, an Ingress or an HTTPRoute. Give the request a `url` and
leave out `path` and `at`, and those rules are followed. This stack has a load balancer that sends 90% of
the requests to three servers and 10% to one with the next version:

```yaml
version: 1
drivers:
  users: {kind: count, value: 50000}
  views: {kind: rate, value: 400, per: users, every: day}
actions:
  browse:
    rate: drivers.users * drivers.views
    request:
      url: GET /products
      reply: 20KB
      steps:
        - {do: compute, time: 20ms}
runtime:
  - {target: {type: aws_instance}, vcpus: 2}
```

`stackweight load ./infra --definitions load.yaml` prints:

```text
Response time in ms, steady load:
ACTION  LOAD     PER S  IDLE  MEAN   P50  P95  P99
browse  average  231.5  20.0  36.9  20.2  129  231
browse  peak     231.5  20.0  36.9  20.2  129  231

Which group answers, by the rules in the code:
ACTION  LOAD     HANDLED BY             SHARE  MEAN   P95  RULE
browse  average  aws_instance.blue      90.0%  38.6   135  aws_lb_listener.https, default action
browse  average  aws_instance.green[0]  10.0%  21.1  64.5  aws_lb_listener.https, default action
browse  peak     aws_instance.blue      90.0%  38.6   135  aws_lb_listener.https, default action
browse  peak     aws_instance.green[0]  10.0%  21.1  64.5  aws_lb_listener.https, default action
```

Each group has its own share, queues, scaling and cost. The response time is that of all requests
together. It is not an average of the groups' percentiles: when 10% of the requests go to a slow group,
the 95th percentile is the time of a request there.

A `url` is a method, a host and a path. The method is `GET` when you leave it out, and the host can be
left out when only one balancer could be meant. When several could, nothing is guessed: the evaluation
names them, and you add the host, or the balancer as `path`:

```yaml
    request:
      path: [aws_lb.main]
      url: GET /products
```

What is read:

| Platform | From |
| --- | --- |
| AWS | Application, Network and Classic Load Balancers, API Gateway routes, CloudFront behaviours and origin groups, weighted and failover records of Route 53, Global Accelerator |
| Google Cloud | URL maps with path rules, route rules and weights, and backend services, whose shares follow balancing mode, capacity and the number of instances |
| Azure | Application Gateway, Front Door, Load Balancer, Traffic Manager |
| Kubernetes | Services, Ingress with canaries of ingress-nginx and weights of the AWS controller, Gateway API routes, Istio virtual services, TrafficSplit, the steps of Argo Rollouts and Flagger |

A few things to know:

- A rule that redirects or answers by itself loads no server. The evaluation says so.
- A share that goes to a group nothing in the code is registered with is reported as not served.
- Copies that a rule sends to a second group (a mirror) load that group. Nobody waits for them.
- A rule that looks at a client's network, a cookie or a regular expression is passed over, with a note.
- Records that answer by region or latency divide evenly, with a note, because the code does not say
  where the callers are.
- A cache in front (a CDN) does not take part of these requests away. Give the rate of the requests that
  reach the balancer, or count the hits in an action of their own.

The shares count without `url` too. When `at` names several groups and `path` ends with the balancer that
divides requests among just those, its weights are used. The same goes for a relation's `then` with no
`split`. A `split` that you write wins. `stackweight define` puts the urls it finds in the rules next to
the actions it writes.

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
  search:
    kind: database
    label: Search cluster
    cloud: aws
    region: ap-south-1
    latency: 8ms
    price:
      per_hour: "0.35"
      per_gb_month: "0.12"
      per_gb_in: "0.01"
      per_gb_out: "0.05"
      included: {bytes_out: 100GB}
      reference: https://example.com/pricing
    limits: {service_call_per_s: 500, connections: 200}
  reports_db:
    type: supabase_project
    region: ap-south-1
    attributes: {instance_size: small}
  warehouse:
    resource: snowflake_warehouse.reports
    price: {per_credit: 3}
  lake:
    kind: warehouse
    price: {per_tb_scanned: 5, included: {bytes_scanned: 1TB}}
```

A step uses the lake like this, and reads 10 GB each time:

```yaml
actions:
  build_report:
    rate: drivers.nightly_jobs
    request:
      at: aws_instance.reports
      steps:
        - {do: scan, to: service.lake, scan: 10GB, receive: 200KB, wait: 4s}
```

A service is one of three things:

- `kind` (`api`, `database`, `cache`, `queue`, `storage`, `warehouse` or `other`): any
  service. With `host` it takes the place of the service found in the settings.
- `type`, with `attributes` and `region`: a resource the catalog knows, priced from the
  provider's published prices like one in the code.
- `resource`: an address in the stack that has no published price, to give it one.

Use it as `service.<name>` in a request step or a relation (for `resource`, use the address
itself).

| Key | Meaning |
| --- | --- |
| `kind`, `type`, `resource` | Which of the three it is. Exactly one |
| `host` | The host name the app calls, without `https://` or a path |
| `label`, `description` | The name shown, and free text |
| `cloud` | `aws`, `azure` or `gcp`, when it runs in one of them |
| `region` | The region it runs in. With `cloud` it decides what traffic to it costs and how long the way takes |
| `attributes` | The settings of the resource, for `type` |
| `latency` | How long the app waits for one call: the `wait` of steps that don't give one |
| `price` | What it costs: see below. Not with `type`, which has published prices |
| `limits` | The most it takes, by [capacity dimension](#operations): `service_call_per_s: 100` for steps with `call`, `connections: 60`. They show up next to the bottlenecks |

With `resource`, only `price`, `limits`, `latency` and `description` can be set.

A service that adds units by itself, such as an autoscaled Spanner or Bigtable instance, API Management or
a Service Bus Premium namespace, needs to know what a unit does, which depends on your queries and messages.
Give it as `limits` of the resource at the size it has in the code (for one that scales, at its fewest units).
Every unit that is added then brings the same share:

```yaml
services:
  orders:
    resource: google_spanner_instance.main   # scales between 2 and 20 nodes
    limits: {db_read_per_s: 20000, db_write_per_s: 4000}   # what 2 nodes take
```

Without them the number of units stays, and the result names the limit that is missing.

Prices are in US dollars, from the service's contract or pricing page. Put small amounts in quotes to keep
every digit:

| Price | Charged for |
| --- | --- |
| `per_month` | A fixed fee |
| `per_hour` | Every hour of the month, or `running_hours_per_month` in [`usage`](#usage-figures) |
| `per_credit` | Each credit; the number comes from `credits_per_month` in `usage` |
| `per_call` | Each call the steps make |
| `per_gb_out`, `per_gb_in` | Each GB the service sends back, or gets sent |
| `per_gb_month` | Each GB kept for a month, from `stored_bytes` in `usage` |
| `per_tb_scanned` | Each TB that `scan` steps read |
| `included` | What the plan already covers each month: `calls`, `bytes_out`, `bytes_in`, `bytes_stored` and `bytes_scanned` |
| `reference` | The `https` address of the page or contract the figures come from, for whoever reads the file |

GB and TB are 10^9 and 10^12 bytes. A service without a price is shown as unknown and is never counted as
free. [Map everything outside the stack](getting-started/outside-services.md) follows a whole example.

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

Every level is a multiple of the average load that the drivers give. This is a day with twice the average at
eight in the evening and a third of it at night:

```yaml
load_profile: {kind: day, peak: 2, trough: 0.3, peak_hour: 20}
```

| `kind` | Shape | Settings, with what they are when left out |
| --- | --- | --- |
| `steady` | The same all the time | `duration` (1h) |
| `day` | A smooth day that repeats and averages 1 | `peak` (the peak factor, else 2), `trough` (0.3), `peak_hour` (20), or `hours`: 24 multipliers averaging 1. Without any of them the `time_profile` is used when there is one |
| `week` | Seven of those days | The same, and `days`: seven multipliers, Monday first, averaging 1 |
| `spike` | Up, stays, comes back | `to` (required): the level reached; `begin` (1): the level before; `at` (30m): when it starts; `rise` (1m): how long it takes to get there; `hold` (30m): how long it stays; `fall` (5m): how long it takes to come back |
| `ramp` | From one level to another, where it stays | `to`, `begin`, `at`, `rise` as for a spike |
| `launch` | A jump that fades | The same, and `half_life` (2h): how long until half of the jump is gone |
| `points` | Your own figures, joined by straight lines | `points`: `[time, figure]` pairs; `unit`: `multiplier`, `requests_per_second` or `requests_per_minute` (these replace the drivers' average) |

Further settings:

- `duration` and `step`: how long to simulate, up to 31 days, and the length of a step. Both are
  chosen to fit when left out: 60 seconds for a day, a few seconds for a spike.
- `on_day: true`: multiply a spike, ramp or launch with the day's curve; `at` then counts from
  midnight.
- `repeats`: whether it starts again when it ends. Days and weeks do. It decides the state it
  starts from and whether the cost is given per month.
- `starts`: the moment it starts, such as `friday`, `friday 06:00`, `06:00` or `2026-11-27T06:00`.
  Monday at 00:00 when left out. The curve of a day or a week and everything that
  [scales by the clock](#scaling-by-the-clock) follow it. A plan for one date needs a date here.
- `timezone`: the zone of that time and of the curve, such as `Europe/Berlin`. UTC when left out.
- `per_action`: a shape of its own for an action, such as a job that runs at night.
- `cold_cache: {at: 1h, warms_in: 15m}`: a cache that is emptied at `at` (the start when left out) and has
  95% of its hits back after `warms_in` (15m) on a quiet day. Most of the hits are back soon and the
  last ones take until `warms_in`; a database that can't keep up makes it longer, and that is worked
  out. `popularity` says how unevenly the keys are asked for, as the exponent of Zipf's law: 0 is all
  alike, and 0.8 (when left out) fits web pages, products and profiles. Relations with a
  `miss_ratio` and steps with `on_miss` then go to the database every time until it is warm again.
- `events`: things that go wrong. `target` is what it happens to, `at` when it starts and `lasts` for how
  long (10m when left out). `capacity` is the share that is left, and `slower` how many times longer it
  takes to answer; both are 1 when left out. `interrupt` is the share of a group's spot instances that
  the provider takes away at that moment; the group starts others. `label` is the name shown. With `zone` in place of `capacity`
  the instances in that zone are gone (`eu-west-1a`, or just `a`), of the `target` or of every group that
  has some there. Until [a health check notices](reference/load-model.md#how-requests-are-handed-out), their
  requests fail.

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
    - {target: aws_autoscaling_group.api, at: 50m, capacity: 0.5, label: Half of the servers lost}
    - {zone: a, at: 70m, lasts: 10m, label: Zone a lost}
```

A week with quiet weekends, on a day of your own shape, with a cache that is emptied on Monday morning:

```yaml
load_profile:
  kind: week
  hours: [0.4, 0.3, 0.2, 0.2, 0.2, 0.3, 0.5, 0.8, 1.2, 1.5, 1.6, 1.6,
          1.5, 1.6, 1.6, 1.5, 1.4, 1.3, 1.2, 1.2, 1.2, 1.1, 0.9, 0.7]
  days: [1.2, 1.2, 1.2, 1.2, 1.2, 0.5, 0.5]
  cold_cache: {at: 9h, warms_in: 20m}
```

Your own figures, in requests a minute, as the option `--csv` reads them from a file:

```yaml
load_profile:
  kind: points
  unit: requests_per_minute
  points: [[0, 1500], [1h, 1700], [90m, 5200], [3h, 1900]]
```

A launch in the evening of a normal day, played for two days:

```yaml
load_profile: {kind: launch, to: 8, at: 19h, rise: 5m, half_life: 3h, on_day: true, duration: 48h}
```

A spike that comes back every two hours, from half the average, in steps of ten seconds:

```yaml
load_profile:
  {kind: spike, begin: 0.5, to: 3, at: 30m, rise: 30s, hold: 10m, fall: 2m, duration: 2h, step: 10s, repeats: true}
```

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
| --- | --- |
| `target` | The resources, written like [a relation's target](#targets) |
| `concurrency` | Requests one instance works on at once: worker processes times threads. No limit when left out |
| `batch` | Messages that one worker takes from a queue at once and works on one after the other: see [Messages in batches](#messages-in-batches) |
| `instances`, `vcpus`, `memory` | The number and size of the instances, when the code does not say or the size is not known. `vcpus: 0.5` is half a CPU |
| `variability` | Spread of the CPU work: the standard deviation over the average. 1 by default, 0 when every request costs the same |
| `order` | `shared` (the default for CPU work) or `in_order`, for a program that does one thing at a time, such as Node.js. For a program with one event loop give it one CPU (`vcpus`) |
| `scaling` | How the number of instances changes: see [Scaling](#scaling) |
| `ready_after` | Time from the launch of an instance to its first request. For a node group or node pool of a cluster: until the node takes pods |
| `cold_start` | Wait of the first request of a new function environment |
| `hosts` | The machines its containers run on, when they can run out of room: see [Machines behind containers](#machines-behind-containers) |
| `balancing` | How requests are handed out to its instances: see [Balancing](#balancing) |
| `connections` | Its connection pools, a list: `to`, what it connects to, and `per_instance`, the most connections one instance opens |
| `queue_limit` | Requests that may wait at one instance before new ones are refused |
| `lock` | The busiest row of a database: the `share` of the writes that lock it and how long each `held` it. Nothing in the code shows this, so it is your assumption |
| `hot_key` | Share of a table's traffic that goes to its busiest partition key |
| `reuse_connections` | `false` when every call to another service opens a new connection, which uses up the ports of a NAT gateway or an App Service plan |
| `unlimited_credits` | Whether a burstable size goes on for a charge without credits |

The database's CPU is only a limit when the definition says what a query costs. Add a step such
as `{do: compute, to: aws_db_instance.main, time: 4ms}` with the average CPU time of the
request's queries: see [CPU time in a database](getting-started/load.md#cpu-time-in-a-database).

One more example, for the settings the first one doesn't use: a worker written as one event loop, on
machines whose size the code doesn't tell, a function, a table with a popular key, and a burstable server
that may go on for a charge:

```yaml
runtime:
  - target: aws_instance.worker
    instances: 4
    vcpus: 2
    memory: 8GiB
    order: in_order
    variability: 0.3
    queue_limit: 100
    reuse_connections: false
  - {target: aws_lambda_function.resize, cold_start: 900ms}
  - {target: aws_dynamodb_table.orders, hot_key: 20%}
  - {target: aws_instance.batch, unlimited_credits: true}
```

### Messages in batches

A worker that reads a queue often gets several messages in one answer: up to 10 from SQS, more from
other queues. It works through them alone, so the last ones wait even when another worker is idle.
Say how many it takes with `batch`, and how many workers an instance has with `concurrency` (one when
left out):

```yaml
runtime:
  - {target: aws_instance.worker, concurrency: 8, batch: 10}
  - {target: aws_ecs_service.mailer, concurrency: 4, batch: {size: 10, done: together}}
```

| Setting | Meaning |
| --- | --- |
| `size` | The most messages one worker takes at once; `batch: 10` is short for `batch: {size: 10}` |
| `done` | `each` (the default): a message is finished when its own work is. `together`: when the whole batch is, as when a worker deletes all messages at the end |

The steps of the action describe the work on one message. A worker that works on its messages side by
side needs no `batch`: count them in `concurrency`. For a Lambda function the `batch_size` of its event
source mapping is read from the code, and its messages are always done together. With a batching window
the action describes a whole run: see `batch` under [Hand work on](getting-started/request-flow.md#hand-work-on-then).

### Scaling

What you leave out comes from the code, then from the
[platform's defaults](reference/load-model.md#autoscaling), so give only what is missing there. A worked example is in
[Autoscaling and load distribution](getting-started/scaling.md).

| Setting | Meaning |
| --- | --- |
| `min`, `max` | Fewest and most instances |
| `metric` | What it follows: see [the metrics](#metrics-to-scale-on) |
| `target` | The figure it keeps the metric at |
| `steps` | Rules instead of a `target`, as a list: `above` this figure, `add` so many instances or `add_percent` |
| `scale_in` | With `steps`: `under` this figure, `remove` so many (1 when left out) |
| `period` | How often the metric is read |
| `delay` | How old the metric is when it is read |
| `points_out`, `points_in` | Readings over the target before instances are added, and under it before they are removed |
| `cooldown_out`, `cooldown_in` | Wait after adding before adding again, and after a change before removing |
| `warm_up` | How long a new instance is left out of the metric |
| `rules` | More rules of the same group: see [Several rules](#several-rules) |
| `schedule` | Bounds that change by the clock: see [Scaling by the clock](#scaling-by-the-clock) |
| `warm_pool` | Instances kept ready: see [Warm pools and spot instances](#warm-pools-and-spot-instances) |
| `behavior` | How fast it may change: see [How fast a group may change](#how-fast-a-group-may-change) |
| `spot` | The share of its instances that the provider may take away, such as `60%` |

```yaml
runtime:
  - target: aws_autoscaling_group.api
    ready_after: 45s
    scaling:
      min: 2
      max: 12
      metric: cpu
      steps: [{above: 60, add: 1}, {above: 80, add_percent: 50}]
      scale_in: {under: 30, remove: 1}
      period: 1m
      delay: 30s
      points_out: 2
      points_in: 10
      cooldown_out: 1m
      cooldown_in: 5m
      warm_up: 2m
```

#### Metrics to scale on

| `metric` | Unit |
| --- | --- |
| `cpu`, `memory` | Percent of an instance, for a pod of what it asks for |
| `requests` | Requests a second per instance |
| `concurrency` | Requests in progress per instance |
| `places` | Percent of the requests an instance can take at once (`concurrency` of the `runtime`) |
| `waiting` | Requests waiting for a place, per instance |
| `queue` | Messages waiting in the queue, per instance |
| `backlog` | The same with those being worked on |
| `queue_age` | Seconds the oldest message has waited |
| `response_time`, `response_time_p95`, `response_time_p99` | Milliseconds: the average, or what 95% or 99% stay under |
| `connections` | Connections to a database, per instance of it |
| `network_in`, `network_out` | Bytes a second per instance. The load model has one figure for both directions, so each sees their sum |
| `disk_io`, `disk_bytes` | Reads and writes a second, and their bytes, per instance |
| `use` | Percent of the fullest limit of one unit, for services bought in units: nodes of Spanner or Bigtable, units of API Management, messaging units of Service Bus |

A metric that has no figure here, such as `memory` when no request says how much it uses, is named in the
result. Its rule then adds nothing, and nothing is removed while nobody knows better.

#### Several rules

The figures of `scaling` are the first rule. `rules` adds others, in place of those in the code. The group
follows the rule that asks for most, and removes instances only when none of them needs those. Each takes `metric`
with `target` or `steps` and `scale_in`, and `period`, `delay`, `points_out` and `points_in` where they differ.

```yaml
runtime:
  - target: aws_autoscaling_group.api
    scaling:
      metric: cpu
      target: 60
      rules:
        - {metric: requests, target: 80}
        - {metric: response_time_p95, target: 400, points_out: 3}
```

#### Scaling by the clock

`schedule` lists plans, in place of those in the code. Each has `cron` (minute, hour, day of the month, month,
day of the week) or `at` for one date, a `timezone` (UTC when left out), and `min`, `max` or `count`.

- With `until` (a cron line) or `lasts` it holds for that time, and then the group's own bounds are back.
- Without an end it holds until the next plan, as a scheduled action on AWS does.
- Of several that hold at once, one with a `max` takes the place of the group's bounds. Those with only a `min`
  never lower the group's own, and the largest counts.

```yaml
load_profile: {kind: week, peak: 3, starts: monday, timezone: Europe/Berlin}

runtime:
  - target: aws_autoscaling_group.api
    scaling:
      min: 2
      max: 20
      schedule:
        - {cron: "30 7 * * 1-5", timezone: Europe/Berlin, min: 6}
        - {cron: "0 20 * * 1-5", timezone: Europe/Berlin, min: 2}
        - {cron: "0 12 * * *", lasts: 2h, min: 10}
```

Use a `week` when plans differ between days: a `day` plays only the day it starts on.

#### Warm pools and spot instances

A `warm_pool` has a `size`, the time until one of its instances serves (`ready_after`), the share of an
instance's price that one costs while it waits (`paid`, 0 when stopped, 1 when running), and `reuse`, whether
instances go back there when the group shrinks.

```yaml
load_profile:
  kind: steady
  duration: 3h
  events:
    - {target: aws_autoscaling_group.api, at: 1h, interrupt: 30%, label: Spot instances taken}

runtime:
  - target: aws_autoscaling_group.api
    scaling:
      spot: 70%
      warm_pool: {size: 4, ready_after: 30s, paid: 0}
```

#### How fast a group may change

`behavior` has a part for growing (`out`) and one for shrinking (`in`), as a HorizontalPodAutoscaler does:

| Setting | Meaning |
| --- | --- |
| `instances`, `percent` | The most that may be added or removed per `every`: a number, a share of those there, or both |
| `every` | The time both are for; `1m` when left out |
| `choose` | With both: the larger change (`most`, when left out) or the smaller (`least`). `off` never changes in that direction |
| `window` | Only the calmest count wanted in this time is followed |
| `tolerance` | Difference from the target that is ignored |

```yaml
runtime:
  - target: aws_autoscaling_group.api
    scaling:
      behavior:
        out: {instances: 4, percent: 100, every: 15s}
        in: {percent: 10, every: 1m, window: 5m}
```
### Balancing

How a load balancer, a Service or an ingress hands out requests is
[read from the code](reference/load-model.md#how-requests-are-handed-out). `balancing` is for what the
code doesn't show: a balancer of your own, how long clients stay, or the zones of the pods.

```yaml
runtime:
  - target: aws_instance.web
    balancing:
      algorithm: least_requests
      balancers: 2
      sticky: 15m
      clients: 400
      zones: {eu-west-1a: 3, eu-west-1b: 1}
      cross_zone: false
      slow_start: 30s
      drain: 60s
      health: {every: 10s, fails_after: 3, joins_after: 2, timeout: 2s}
```

| Setting | Meaning |
| --- | --- |
| `algorithm` | `random`, `round_robin`, `least_requests`, `two_choices` (the better of two picked at random: Linkerd, NGINX, ewma of ingress-nginx), `two_draws` (the same, but both can be the same instance: Envoy, Istio, HAProxy's `random(2)`) or `hash` (the same client always gets the same instance) |
| `balancers` | How many nodes hand out requests, each knowing only its own |
| `sticky` | How long a client stays with its instance, on average. 10 minutes when the code makes clients stay and doesn't say for how long |
| `clients` | How many clients there are at once. With few that stay, some instances get more work than others |
| `slow_start` | Time in which the share of a new instance grows to that of the others |
| `zones` | Instances by zone, or their proportions |
| `cross_zone` | `false` when each zone keeps its share to its own instances |
| `weights` | Shares of single instances against each other, by a name of your choice: `{big: 3, small: 1}` |
| `drain` | How long an instance that leaves keeps the requests it has |
| `health` | The checks: `every` so often, out after `fails_after` failed ones, back after `joins_after` good ones, each waiting `timeout` for its answer |

### Machines behind containers

| Setting | Meaning |
| --- | --- |
| `per_host` | Instances (pods, tasks) that fit on one machine |
| `count` | Machines at the start |
| `max` | The most machines the node group or the cluster autoscaler may reach. `count` when left out |
| `ready_after` | Time a new machine takes to accept work |
| `group` | The node group, whose cost then follows the number of machines |

For Kubernetes workloads whose node pools are in the stack this is read from the code: see
[Load on pods](getting-started/kubernetes.md#load-on-pods).

## Clients and goals

```yaml
clients: {timeout: 10s, retries: 2, abandoned_work: true, arrivals: 1, waits: 0.5}
goals: {p95: 400ms, errors: 1%, queue_age: 5m}
```

| Setting | Meaning | If left out |
| --- | --- | --- |
| `clients.timeout` | How long callers wait before they give up | 60 seconds |
| `clients.retries` | How often they try again after a failure, up to 20 | 0 |
| `clients.backoff` | How long they wait before a retry, on average. A longer wait spreads the retries of a short outage and lets the system recover; it doesn't lower the load while the failures go on | `1s` |
| `clients.abandoned_work` | `true` when the application goes on working for callers that have gone. An overload then [doesn't end by itself](reference/load-model.md#retries-timeouts-and-what-a-full-queue-does) | `false` |
| `clients.arrivals` | Spread of the gaps between requests: the standard deviation over the average. 1 is random, 0 a metronome | 1 |
| `clients.waits` | The same for the waits for other services | 0.5 |
| `goals.p95` | The response time 95% of the requests of every action stay within | no goal |
| `goals.errors` | The largest share of requests that may fail | 1% |
| `goals.queue_age` | The longest a message may wait | 15 minutes |

A missed `p95` or `queue_age` is reported as `SLOWS`. With
[`load --check`](getting-started/load.md#what-to-know), every missed goal ends the command with exit
code 3.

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
under [`usage`](#usage-figures), the growth of the months before and half of this month's, because
providers bill storage on its average over the month. Two stores are worked out when no figure is given:

- **CloudWatch log groups** keep what they ingest each month for `retention_in_days` (for
  ever when 0), on average over the priced month, compressed to an assumed 15% of the ingested size.
  A Lambda function or a flow log and the group it writes to need `log_bytes_ingested_per_month`
  once, on either of them. It is charged there. When only what writes there has it, that nothing
  else writes to the group is an assumption.
- **RDS and Aurora backups** keep a full copy plus each day's written data for
  `backup_retention_period` days. AWS gives free backup storage up to the database storage
  provisioned in the region, a disk that grew by itself with its new size; only what the region's backups
  need beyond that is charged.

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

Keys are the usage keys of the cost models. `stackweight estimate` names the ones a stack is missing under
"Not priced", and the [catalog reference](reference/catalog.md#usage) explains them; sizes such as
`900GiB` are bytes, and keys that end in `_per_s` are per second. A figure here replaces the
load's figure for the same resource and key, and stays the same at every scale of a load
sweep and every hour of the time profile. Figures given by hand (`stackweight evaluate
--usage`) replace both. A load balancer's capacity units are worked out hour by hour: each
hour takes its largest dimension, with load figures following the time profile and these
figures staying as given. Without `new_connections_per_s`, the load balancer's requests
open one new connection per ten requests (assumed).

## Checking a definition file

`stackweight load` and `stackweight evaluate` check the file before anything else and list what is wrong,
each with its place in the file. With an error they stop with exit code 1:

```sh
stackweight load ./infra --definitions load.yaml
```

```text
error: definitions actions.view_page.rate: no driver named 'user'
error: definitions load.yaml have errors
```

Errors are unknown fields, unknown drivers in expressions, units that do not
fit the operation, relation cycles, `actions` that name no action, usage figures that are
not numbers or sizes, a time profile that does not average 1.0, and expressions over the limits.
A target that matches nothing in the stack is only a warning, so that a file keeps working when the stack
changes:

```text
Load warning: actions.view_page.request.at: aws_instance.web[*] matches no resource in this scan
```

**In your editor.** `stackweight schema export-definitions` writes the JSON Schema of a definition file.
Editors with YAML schema support (for example the YAML extension for VS Code) then complete the keys and
underline mistakes as you type:

```sh
stackweight schema export-definitions load.schema.json
```

Put this comment at the top of the definition file:

```yaml
# yaml-language-server: $schema=load.schema.json
version: 1
```

The schema checks field names, types and value ranges only.

**In the web app**, the server checks a set before it stores it and refuses one with errors. The
definitions screen shows them while you type, and previews each
action's trace: its rate, each operation and where the relations send it, and each step of
its request. The form beside it edits drivers, rates, the steps' times and sizes, and the
prices of outside services; an empty box means the assumed value. The script
view is a code editor that underlines the lines with a problem. See
[the script editor](getting-started/web.md#the-definitions-script-editor).

**Over HTTP**, `POST /api/v1/definition-sets/validate` with `{source_yaml, scan_id}` returns
the diagnostics without saving. See the [HTTP API reference](reference/api.md).

**From Python**, `stackweight.load.definitions.compile_definitions(text)` raises
`DefinitionError` with every diagnostic, and `validate_against_graph(defs, graph)` checks
targets against a stack graph.

## Capacity and bottlenecks

Utilisation is demand divided by the capacity a [benchmark entry](benchmarks/SOURCES.md)
gives for that resource and dimension. A resource with no matching entry is shown as not
assessable, never as idle. Bands are under 60 percent, 60 to 90 percent and over 90
percent. A group that scales is measured with the instances its scaling has at the peak. The
bottleneck that is full first when the load grows is on top. Each also gets its
saturation scale: the multiple of today's count drivers at which its peak utilisation
reaches 100 percent, with every instance its scaling may add. [Work that is always
there](#work-that-is-always-there) stays as it is meanwhile, and so it does in how many users
a system holds.

You can add your own measured capacities, from pgbench, sysbench, k6 or JMeter: see
[Your own measurements](getting-started/load.md#your-own-measurements). In a project of the web app they win
over a library entry for the same resource.

The evaluation also lists every limit it knows (`limits`), which adds disk, connection pools,
ports, requests at once and account quotas, and says at what multiple of the average load each
is full with the instances its scaling may add. It gives each action's response time at average
and peak load too. See [the load model](reference/load-model.md).
