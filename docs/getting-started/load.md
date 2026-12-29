# Evaluate load and bottlenecks

This page shows how to find out how much your stack carries, what is full first, what a busy day or a
spike does to it, and what would help. You write down what your users do, once, in a load definition.
Three commands then work with it:

| Command | Use it for |
| --- | --- |
| `stackweight load` | Response times, every limit in the order in which it is full, and the load over time with fixes |
| `stackweight evaluate` | The monthly cost under that load, bottlenecks, demand that nothing serves, and steps your own rules block |
| `stackweight compare` | What a change costs and how many users the system then holds: see [Compare two versions](compare.md) |

They read the code and the price files on your machine. Nothing is sent anywhere, and the same files
give the same result.

- [Your own stack](#your-own-stack) goes from Terraform code to a first answer.
- [Where the times come from](#where-the-times-come-from) says how to measure the figures you put in.
- [Load over time](#load-over-time) plays a day, a spike or your real traffic.
- [Autoscaling and load distribution](scaling.md) has a page of its own.
- [In a pipeline](#in-a-pipeline) has complete GitHub Actions and GitLab CI files.
- [Scenarios](#scenarios), [Sweep](#sweep) and [Your own measurements](#your-own-measurements) go further.
- [When something looks wrong](#when-something-looks-wrong) explains the messages.

## Your own stack

The example is a small web application: a load balancer, two API servers and a PostgreSQL database.
Take your own folder instead, in [any format](install.md#use-it-on-your-own-stack) Stackweight reads,
and change the names. This one is `infra/main.tf`:

```hcl
provider "aws" {
  region = "eu-west-1"
}

resource "aws_lb" "web" {
  load_balancer_type = "application"
}

resource "aws_instance" "api" {
  count         = 2
  ami           = "ami-0123456789abcdef0"
  instance_type = "m6i.large"
}

resource "aws_db_instance" "main" {
  engine            = "postgres"
  instance_class    = "db.t4g.medium"
  allocated_storage = 50
}
```

### 1. Fetch the prices

```sh
stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz \
  --service AmazonEC2 --service AmazonRDS --service AWSELB \
  --service AmazonVPC --service AWSDataTransfer
```

This downloads the published prices, which takes a minute or two. The file is needed for the load as
well as for the cost: on AWS it also says how many CPUs and how much memory a machine has. Name the
region of your stack. [Fetch public list prices](estimate.md#fetch-public-list-prices) covers the other
providers and services.

### 2. List the names in your stack

The load definition names your resources. `parse` lists them:

```sh
stackweight parse infra --out stack.json
jq -r '.resources[].address' stack.json
```

```text
wrote stack.json: 4 resources, 0 unknowns, 0 warnings
aws_db_instance.main
aws_instance.api[0]
aws_instance.api[1]
aws_lb.web
```

### 3. Write down what the users do

Twenty thousand users open 60 pages a day each. A page passes the load balancer, takes 18 ms of CPU on
one of the servers and 4 ms of CPU in the database, and sends back 30 KB. Save this as `load.yaml`:

```yaml
version: 1

drivers:
  users: {kind: count, value: 20000}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
  peak_factor: {kind: count, value: 3}

actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      path: [aws_lb.web]
      at: "aws_instance.api[*]"
      reply: 30KB
      steps:
        - {do: compute, time: 18ms, label: Render the page}
        - {do: compute, to: aws_db_instance.main, time: 4ms, label: Queries}
```

- **`drivers`** are the numbers that describe the business. `peak_factor` is special: the busiest
  moment has three times the average load.
- **`actions`** are what users do. `rate` turns the drivers into so many a second.
- **`request`** follows one of them: what it passes (`path`), where it is handled (`at`), what is sent
  back, and the `steps` in between. `[*]` means every server.

Start with one action, the one that happens most. [Load definitions](../definitions.md) has everything
else a file can say: caches, queues, storage, other services, functions that work in the background.

### 4. Ask what is full first

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml
```

```text
Scenario: baseline

Response time in ms, steady load:
ACTION     LOAD     PER S  IDLE  MEAN   P50   P95   P99
view_page  average  13.89  22.0  22.1  16.7  59.6  89.7
view_page  peak     41.67  22.0  22.7  17.1  61.3  92.7

Limits (3 of 3, the first to be full on top):
RESOURCE              LIMIT      AVERAGE   PEAK  HOLDS UNTIL
aws_instance.api      CPU           6.2%  18.8%          16x
aws_db_instance.main  CPU           2.8%   8.3%          36x
aws_instance.api      bandwidth     0.2%   0.6%         469x
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.

No load profile: give --profile, --csv or a load_profile to simulate one.
```

The servers' CPU is full first, at 16 times the average load. The peak is three times the average, so
the stack holds 16 / 3 = 5.3 times today's users, about 107,000. The database has room for more than
twice that.

How to read the tables:

- `IDLE` is the time with nothing else running. `MEAN` and the percentiles include waiting. 95% of the
  requests are answered within `P95`. The percentiles are above `IDLE` even on an empty system, because
  some pages are heavier than others.
- A response time is `no limit` when a limit is over 100%. Then there is no steady state, only a
  growing queue.
- `PEAK` and `HOLDS UNTIL` count the instances that autoscaling adds, but not the time this takes. That is what
  [a profile](#load-over-time) shows.
- Servers that the code declares one by one, are alike and share one action's work are one row, such as
  `aws_instance.a and 2 like it`.
- `--top N` sets how many limits are listed (10 when left out).

### 5. Try a spike

Twenty times the average load, reached in five minutes and held for half an hour:

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml \
  --profile spike:to=20,rise=5m,hold=30m
```

```text
...
Profile: spike, 1.7 h in steps of 4 s, peak 20x the average at 00:35
Requests: 637,500, 105,650 failed (16.6%)
Breaks first: aws_instance.api: CPU is over capacity from 00:34 for 32 min, needing 125% at the worst. Nothing adds instances.
...
What happens:
  00:34  BREAKS  aws_instance.api: CPU is over capacity from 00:34 for 32 min, needing 125% at the worst. Nothing adds instances.
                 try: aws_instance.api: run 4 instances instead of 2, 157.63 USD more per month: holds
  00:35  BREAKS  view_page: up to 36% of requests fail from 00:35 for 33 min.

What holds together, 157.63 USD more per month:
  1. aws_instance.api: run 4 instances instead of 2, 157.63 USD more per month
...
```

Two servers are not enough for that, and four are. [Load over time](#load-over-time) explains the rest
of the output.

### 6. See what it costs

```sh
stackweight evaluate infra --prices aws.jsonl.gz --definitions load.yaml
```

```text
Scenario: baseline
Total: 315.53 USD per month
Range: 287.99 to 361.42 USD per month
Coverage: 93% of resources (1 priced, 3 with assumptions, 3 free, 0 not priced, 0 excluded)
Not in the total: 2 charges have no price, on resources that are priced otherwise
Not priced:
  aws_lb.web (aws.lb_capacity_units): unknown_input: usage figure active_connections is not set for aws_lb.web
  aws_lb.web (aws.public_ipv4): unknown_input: the code does not say its subnets

Bottlenecks (5 of 5, the first to be full on top):
RANK  RESOURCE              DIMENSION     PEAK USE  SATURATION SCALE
   1  aws_instance.api[0]   cpu_ms_per_s     18.8%             5.33x
   2  aws_instance.api[1]   cpu_ms_per_s     18.8%             5.33x
   3  aws_db_instance.main  cpu_ms_per_s      8.3%               12x
...
```

Your prices may be newer, so your total can differ. The 30 KB of each page are in it, as 83 USD of data
out: an [estimate](estimate.md) without a load has 232.74 USD for the same stack.

Two parts are not in it, and `Not priced:` names them. AWS charges for the load balancer's public
addresses, one for each subnet, and this short example has no subnets. It also charges for the connections
the load balancer holds open, which nothing in the file says. Add those, and the total is 323.68 USD:

```yaml
usage:
  - target: aws_lb.web
    figures: {active_connections: 500, rule_evaluations_per_s: 0}
```

The name of the figure to give is in the line under `Not priced:`.

`SATURATION SCALE` is a multiple of today's users, with the peak in it: 5.33 is the 16 of
`HOLDS UNTIL` divided by the peak factor of 3.

What remains is to replace the example's figures with your own.

## Where the times come from

The CPU times decide the result more than anything else you write. If a page takes 36 ms instead of
18, the stack holds half as many users. So measure them. `time` in a `compute` step is **CPU time**:
how long one CPU works for one request. It is not the response time, which also has the waiting in it.

### CPU time on a server

Take one hour with steady traffic from your monitoring. You need the requests a second that all servers
of the group answered, and their average CPU use:

```text
CPU time in ms = CPU use x servers x CPUs of one server x 1000 / requests a second
```

Two `m6i.large` servers have 2 CPUs each. With 55 requests a second they were 25% busy:

```text
0.25 x 2 x 2 x 1000 / 55 = 18 ms
```

Take off the CPU use the servers have without any traffic first, if it is more than a percent or two.

This is the average of all kinds of requests. When one kind is much heavier than the others, give it an
action of its own and measure it alone: send only that request in a load test, and use the same
formula. A single request in an idle container works too. The container's `cpu.stat` file counts the
microseconds of CPU it has used:

```sh
docker exec api cat /sys/fs/cgroup/cpu.stat    # usage_usec, before
# send 1,000 requests of one kind
docker exec api cat /sys/fs/cgroup/cpu.stat    # usage_usec, after
```

The difference divided by 1,000 requests, and by 1,000 again, is the CPU time of one request in ms.
Measure at a load near the real one: caches and batching make a request cheaper or dearer than it is
alone.

### CPU time in a database

The same formula works for the database server. In PostgreSQL, the `pg_stat_statements` extension also
shows each query:

```sql
SELECT calls, mean_exec_time, query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;
```

`mean_exec_time` is in milliseconds. Add up the queries that one action runs. It is the time the query
took, with waits for the disk and for locks in it, so it is the most the CPU time can be.

Write it as a `compute` step with `to:` the database, as in the example. A `db_read` or `db_write` step
counts the queries and the waiting, but says nothing about the database's CPU. Without a `compute` step
the database's CPU is not among the limits.

### Waits, sizes and requests at once

| In the file | What it is | Where to find it |
| --- | --- | --- |
| `wait` on a step | How long the request waits for one answer | The average duration of that call in your traces, or a timer around it |
| `reply`, `body`, `send`, `receive` | Bytes | The size column of the load balancer's access log, or the browser's network tab |
| `peak_factor` | The busiest hour over the average hour | The request count of the last weeks |
| `runtime.concurrency` | Requests one server works on at once | The configuration of your application server: worker processes times threads |
| `runtime.connections` | Connections one server opens to the database | The pool size in your settings, times the worker processes |

What you leave out is assumed and said to be assumed: `--assumptions` lists every figure that was used,
with its source.

### Check it against reality

Set the drivers to the traffic of a day you have figures for, run `stackweight load`, and compare the
`AVERAGE` column with the CPU use your monitoring shows for that day. They should be close. If the real
servers are busier, a time is too low or an action is missing.

If you can't measure yet, put in your best guess, then double it and run again. When the same limit
stays on top both times, the guess is good enough to know where to look first.

## Load over time

An average and a peak don't say what a busy hour does. With a load profile, `stackweight load` plays
the load through the stack step by step: instances are added, queues fill and drain, credits run out,
requests fail and are tried again. It says what breaks first, when and why, what would hold, and what
that time costs.

The example is a shop from the repository, with an Auto Scaling group, a queue with a worker, and a
database. The commands run from [a clone](install.md#from-a-clone), with made-up prices:

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_realistic.rows.jsonl \
  --out shop-prices.jsonl.gz --source "fixture: made-up prices"
```

### Describe how the application works

Four things are added to the definition file. `runtime` says what the code of the stack doesn't: how
many requests one server works on at once and how many database connections it opens. `clients` and
`goals` say how long callers wait and what counts as good enough. `load_profile` is the shape of the
load, in multiples of its average. This is from the shop's file,
`packages/core/tests/fixtures/definitions/aws_autoscaled.yaml`:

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

Scaling policies, instance counts and machine sizes are read from the stack. Every setting is explained
under [load profile](../definitions.md#load-profile),
[how resources work](../definitions.md#how-resources-work) and
[clients and goals](../definitions.md#clients-and-goals).

### A usual day

Without `--profile`, the profile of the file is played, here a day:

```sh
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_autoscaled.yaml
```

```text
warning: definitions services.mail.price: no price is given, so its cost shows as unknown
Scenario: baseline

Response time in ms, steady load:
ACTION        LOAD     PER S  IDLE  MEAN   P50   P95   P99
place_order   average  2.778  48.0  50.4  41.4   119   174
send_receipt  average  2.778   331   333   309   619   792
view_page     average  55.56  22.0  23.4  17.5  63.5  96.5
place_order   peak     5.556  48.0  52.9  43.1   127   186
send_receipt  peak     5.556   331   345   320   644   826
view_page     peak     111.1  22.0  24.7  18.3  67.9   104

Limits (7 of 7, the first to be full on top):
RESOURCE                   LIMIT                                    AVERAGE   PEAK  SCALED TO    AT START  HOLDS UNTIL
aws_instance.worker[0]     requests at once                           23.1%  46.2%                               4.33x
aws_db_instance.main       CPU                                        12.8%  25.6%                               7.83x
aws_autoscaling_group.api  CPU                                        27.1%  36.1%  3 instances     54.2%        11.1x
aws_instance.worker[0]     CPU                                         3.5%   6.9%                               28.8x
aws_autoscaling_group.api  requests at once                            2.2%   3.2%  3 instances      4.8%         142x
aws_autoscaling_group.api  bandwidth                                   0.9%   1.2%  3 instances      1.8%         338x
aws_autoscaling_group.api  connection pool to aws_db_instance.main     0.8%   1.1%  3 instances      1.7%         376x
Peak: with the instances that scaling has by then. At start: the same load with those
it starts with.
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.

What scales:
RESOURCE                   NOW  BOUNDS            CHANGES WITH
aws_autoscaling_group.api    2  2 to 6 instances  CPU over 50%

Profile: day, 24.0 h in steps of 60 s, peak 2x the average at 19:59
Requests: 5,040,000, 0 failed (0.0%)
Breaks first: nothing breaks
...
Cost of this time: 36.92 USD, 1122.92 USD per month if it repeats
Without a profile: 1111.66 USD per month
  aws_autoscaling_group.api: 2.15 on average
...
```

At the peak the servers would be 54% busy, over the 50% at which their policy adds one. So `PEAK` and the
response times are those of the three servers there are by then (`SCALED TO`). `AT START` is what the two that
the code starts with would have. The two columns are there when scaling adds something. A group that is still
full at its most instances shows more than 100% under `PEAK`.

### When one figure is not enough

Close to a limit a response time depends on chance: two measurements of the same system can differ
by half. Where something is more than 85% busy, the table therefore gets one more column. With
100,000 users in `evening.yaml` instead of 60,000, and a group that may not grow, the servers are 90% busy at
peak:

```yaml
name: a good evening
overrides:
  aws_autoscaling_group.api: {instance_type: m6i.large, max_size: 2}
load_inputs:
  driver_values: {users: 100000}
```

```text
Response time in ms, steady load:
ACTION        LOAD     PER S  IDLE  MEAN   P50   P95    P99   P95 RANGE
place_order   average   4.63  48.0  55.9  44.4   138    207
send_receipt  average   4.63   331   339   314   630    807
view_page     average  92.59  22.0  26.6  19.1  75.6    119
place_order   peak     9.259  48.0   174  94.2   599  1,128  535 to 663
send_receipt  peak     9.259   331   451   399   923  1,273
view_page     peak     185.2  22.0  98.5  48.2   359    685  321 to 398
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
  --profile spike:to=5,rise=2m,hold=40m
```

After the same two tables comes this:

```text
Profile: spike, 1.8 h in steps of 4 s, peak 5x the average at 00:32
Requests: 983,500, 21,146 failed (2.2%)
Breaks first: aws_autoscaling_group.api: CPU is over capacity from 00:31 for 5.6 min, needing 204% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 3.5 min later and a new instance needs another 2 min to serve.

Over time (averages of requests, the worst of the rest):
TIME   PER S  SERVED  FAILED  P95 MS  FULLEST LIMIT                     USE  aws_instance.worker[0] WAIT  aws_autoscaling_group.api INSTANCES
00:00  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:09  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:17  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
00:26  152.1   132.9   25.9%  10,000  aws_autoscaling_group.api CPU  204.3%                          4 s                                    2
00:34  305.6   278.3   25.9%  10,000  aws_autoscaling_group.api CPU  204.3%                         45 s                                    4
00:43  305.6   303.7    0.0%     221  aws_autoscaling_group.api CPU   67.7%                      1.9 min                                    6
00:51  305.6   303.7    0.0%     151  aws_db_instance.main CPU        63.9%                        3 min                                    6
01:00  305.6   303.7    0.0%     151  aws_db_instance.main CPU        63.9%                      4.2 min                                    6
01:08  236.7     238    0.0%     151  aws_db_instance.main CPU        63.9%                      5.1 min                                    6
01:17  61.14   66.69    0.0%     118  aws_autoscaling_group.api CPU   27.1%                      3.9 min                                    6
01:25  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
01:34  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2
01:43  61.11   61.11    0.0%     118  aws_autoscaling_group.api CPU   27.1%                          1 s                                    2

What scales, and when:
TIME   RESOURCE                   COUNT                       WHY                USD PER HOUR
00:35  aws_autoscaling_group.api  2 to 3 instances            CPU 59% over 50%          +0.10
00:40  aws_autoscaling_group.api  3 to 4 instances            CPU 100% over 50%         +0.10
00:45  aws_autoscaling_group.api  4 to 6 instances, the most  CPU 87% over 50%          +0.20
01:25  aws_autoscaling_group.api  6 to 2 instances            CPU 9% under 50%          -0.40

What happens:
  00:31  SLOWS   place_order: 95% of requests take up to 10,000 ms from 00:31 for 11 min, over the goal of 500 ms (1 other action too).
  00:31  BREAKS  aws_autoscaling_group.api: CPU is over capacity from 00:31 for 5.6 min, needing 204% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 3.5 min later and a new instance needs another 2 min to serve.
                 try: aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month: holds
  00:32  SLOWS   aws_instance.worker[0]: every worker is taken from 00:32 for 36 min; the work needs 115% of them.
                 try: aws_instance.worker[0]: run 2 instances instead of 1, 62.78 USD more per month: holds
  00:32  BREAKS  place_order: up to 26% of requests fail from 00:32 for 4.9 min (1 other action too).
  01:15  SLOWS   aws_instance.worker[0]: work waits up to 5.1 min in the queue from 01:15, over the goal of 5 min.
                 try: aws_instance.worker[0]: run 2 instances instead of 1, 62.78 USD more per month: holds

What holds together, 283.96 USD more per month:
  1. aws_instance.worker[0]: run 2 instances instead of 1, 62.78 USD more per month
  2. aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month

Cost of this time: 4.93 USD, 2.21 USD more than at the usual load
Without a profile: 1111.66 USD per month
  aws_autoscaling_group.api: 3.64 on average

Assumed (change them in the definitions):
  ...

Not known, so not part of the simulation:
  service.mail service_call_per_s: no benchmark for outside_service on service_call_per_s
```

How to read it:

- Six servers can carry five times the load, so the steady limits look fine. The spike still
  breaks the group, because the metric that adds servers is read every five minutes and a new one
  needs two more. In between a quarter of the requests fail.
- `What scales, and when` has every change of a group: when it was decided, by which rule, and what it
  costs an hour. [Autoscaling and load distribution](scaling.md) explains it with an example of its own.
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

### Other profiles

`--profile` takes a kind, then settings after a colon, separated by commas:

| Profile | What it plays |
| --- | --- |
| `day:peak=3` | A day that repeats, three times the average at 20:00 |
| `day:peak=3,peak_hour=9,trough=0.1` | The same with the peak at 09:00 and very quiet nights |
| `week` | Seven such days |
| `spike:to=5,rise=2m,hold=40m` | Up to five times the average, 40 minutes there, and back |
| `ramp:to=4,rise=1h` | From the average to four times it, and it stays |
| `launch:to=10,half_life=2h` | A jump to ten times, half of it gone after two hours |
| `steady:duration=2h` | The average for two hours |

Durations are written `90s`, `10m` or `2h`. All settings are in the
[definition reference](../definitions.md#load-profile).

Lists go in the definition file or in [a scenario](#scenarios): a week with quiet weekends, your own
points, and things that go wrong. In this scenario the mail provider takes ten times as long to answer
for ten minutes, at the busiest time of the day. Save it as `slow-mail.yaml`:

```yaml
name: the mail provider is slow
load_inputs:
  load_profile:
    kind: day
    peak: 2
    events:
      - {target: service.mail, at: 20h, lasts: 10m, slower: 10, label: Slow mail}
```

```sh
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_autoscaled.yaml \
  --scenario slow-mail.yaml
```

```text
...
What happens:
  20:00  SLOWS   aws_instance.worker[0]: every worker is taken from 20:00 for 10 min; the work needs 421% of them.
                 try: aws_instance.worker[0]: run 7 instances instead of 1, 376.92 USD more per month: holds
  20:07  SLOWS   aws_instance.worker[0]: work waits up to 7 min in the queue from 20:07, over the goal of 5 min.
                 try: aws_instance.worker[0]: run 7 instances instead of 1, 376.92 USD more per month: holds
...
```

Nothing breaks, because the mails wait in a queue and not in front of a user. `slower` makes a resource
answer later. `capacity: 0.5` leaves it half of what it can do, as when one zone of two is gone.
Of a group, half of the servers are then gone and the others share the work at their usual speed. A
single server works at half its speed. `capacity: 0` takes the resource away: whatever needs it fails,
and work from a queue waits. An event that targets some servers of a group hits only those.

### Replay a real day

`--csv` takes the requests per minute from your monitoring, a time and a figure on each line. Save this
as `requests.csv`:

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
  --csv requests.csv
```

```text
...
Profile: points, 2.0 h in steps of 5 s, peak 0.543x the average at 02:00
Requests: 204,000, 0 failed (0.0%)
Breaks first: nothing breaks
...
```

- The figures count all requests from outside. They replace the average of the drivers, and are shared
  among the actions as the drivers share them.
- They are requests **per minute**. When your monitoring gives a sum for every five minutes, divide it
  by five. Straight lines join the points.
- Times are dates such as `2026-12-01T18:00:00Z`, Unix seconds, or minutes from 0. A header is
  optional. With one, the columns are found by name: `time`, `timestamp`, `date` or `minute`, and
  `requests`, `rpm`, `value`, `count`, `sum` or `hits`. Without one, the first two columns are used.
- Up to 20,000 lines are read, which is two weeks of minutes.
- `--csv` and `--profile` can't be used together.

### Use the simulation with `evaluate`

`stackweight evaluate --profile ...`, and `--csv`, add the simulation to a normal evaluation. How the
simulation works is in [the load model](../reference/load-model.md).

## In a pipeline

Two commands fit a pipeline:

- `stackweight load --check` ends with exit code 3 when something breaks or a goal is missed, so a
  change that would not survive the load stops the build.
- `stackweight compare --format markdown` writes what a change costs and what the system then holds.

The files below run both on every pull request that touches `infra/` or `load.yaml`. They need no
secret and no cloud account. The comparison is written to a file, which the pipeline shows with its own
means. Try the check on your machine first:

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml \
  --profile spike:to=20,rise=5m,hold=30m --check > load.txt
echo "exit code $?"
```

```text
check: aws_instance.api: CPU is over capacity from 00:34 for 32 min, needing 125% at the worst. Nothing adds instances.
check: view_page: up to 36% of requests fail from 00:35 for 33 min.
exit code 3
```

### GitHub Actions

`.github/workflows/load.yml`:

```yaml
name: Load and cost

on:
  pull_request:
    paths: ["infra/**", "load.yaml"]

permissions:
  contents: read

jobs:
  load:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          path: after
          persist-credentials: false
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          path: before
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - run: python -m pip install "stackweight>=1.0.2"
      - name: Fetch the prices
        run: |
          stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz \
            --service AmazonEC2 --service AmazonRDS --service AWSELB \
            --service AmazonVPC --service AWSDataTransfer
      - name: What the change costs, and what the system then holds
        run: |
          stackweight compare before/infra after/infra --prices aws.jsonl.gz \
            --load after/load.yaml --format markdown --out compare.md
          cat compare.md >> "$GITHUB_STEP_SUMMARY"
      - name: Does it hold a spike
        run: |
          stackweight load after/infra --prices aws.jsonl.gz --definitions after/load.yaml \
            --profile spike:to=20,rise=5m,hold=30m --check
```

The comparison is on the summary page of the run, and the last step fails when the spike breaks
something. The names of the services and the region are those of the example: use your own.

### GitLab CI

`.gitlab-ci.yml`:

```yaml
load-and-cost:
  image: python:3.13
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
      changes: ["infra/**/*", "load.yaml"]
  script:
    - python -m pip install "stackweight>=1.0.2"
    - git fetch origin "$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    - git worktree add --force --detach before FETCH_HEAD
    - >-
      stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz
      --service AmazonEC2 --service AmazonRDS --service AWSELB
      --service AmazonVPC --service AWSDataTransfer
    - >-
      stackweight compare before/infra infra --prices aws.jsonl.gz
      --load load.yaml --format markdown --out compare.md
    - >-
      stackweight load infra --prices aws.jsonl.gz --definitions load.yaml
      --profile spike:to=20,rise=5m,hold=30m --check
  artifacts:
    when: always
    paths: [compare.md]
```

`compare.md` is among the job's artifacts, also when the check fails.

### What to know

- `--check` looks at the profile. Without one, from `--profile`, `--csv` or the file, it looks at the
  peak load.
- It fails for what `BREAKS` and for every goal that is missed: `goals.p95`, `goals.errors` and
  `goals.queue_age`. Each reason is a line on standard error that begins with `check:`.
- A name in the definition that matches nothing in the stack is a warning, not an error, so that the
  file keeps working when the stack changes. After you rename a resource, look for `Load warning:` in
  the output.
- Prices change. A total can move although nobody changed the code. `compare` uses the same prices for
  both sides, so its difference is only the change.
- `--format json` has `latency`, `limits` and `timeline`. The fields are listed under
  [the result](../reference/load-model.md#the-result), and the exit codes in the
  [command-line reference](../reference/cli.md#stackweight-load).

To keep every result with its history, on your machine or on a server, use
[`stackweight push`](agent.md) instead.

## Bottlenecks, unserved demand and blocked steps

`stackweight evaluate` prices the stack for the load in the same run, and shows what `load` does not:
demand that reaches nothing, and steps that the stack's own rules would block. This example is a
dating app from the repository. Its definition uses the other way to describe an action: `ops` counts
what one event does, and `relations` say which resources receive each operation. This is part of
`packages/core/tests/fixtures/definitions/dating_app.yaml`:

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

A `request` is easier to write and gives response times, so prefer it for new files.
[Operations and relations](../definitions.md#operations) are for what steps can't say.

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
warning: the aws price file has no prices of AWSDataTransfer, so 7 charges are not in the total; add --service AWSDataTransfer to stackweight prices fetch aws
warning: the aws price file has no prices of AWSSecretsManager, so 1 charge is not in the total; add --service AWSSecretsManager to stackweight prices fetch aws
Scenario: baseline
Total: 338.10 USD per month
Range: 326.43 to 357.56 USD per month
Coverage: 93% of resources (6 priced, 4 with assumptions, 26 free, 1 not priced, 0 excluded)
Not in the total: 11 charges have no price, on resources that are priced otherwise
Could save 8.00 USD per month: CloudFront Pro flat-rate plan for aws_cloudfront_distribution.media (15.00 instead of 23.00; not in the total)
Not priced:
  ...

Bottlenecks (10 of 11, the first to be full on top):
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
...
```

- **Bottlenecks** are the resource dimensions that have a capacity. The one that is full first when the load
  grows is on top, counting the instances its scaling may still add.
  Peak use above 100% means the resource cannot carry the peak load. `unbounded` means
  the demand is too large to hold as a number. `--top N` sets how many rows the table
  lists; the JSON has all of them. `load` knows more limits than this table, such as requests at once
  and connection pools, so use its table to decide what is full first.
- `pods` and `nodes` are for Kubernetes: what the load makes an autoscaler start, against the
  most it may start. See [Load on pods](kubernetes.md#load-on-pods).
- **Saturation scale** is the multiple of every count driver at which peak use reaches
  100%. `2.33x` means the bucket's write rate runs out at 2.33 times today's users, and `0.1x`
  that the servers' CPU is full at a tenth of them. `-` means it stays under 100% up to the
  largest scale searched.
- **Unserved demand** is demand that reaches no resource: its target is switched off in
  the scenario (`target excluded`) or matches nothing in the stack (`no match`).
- **Not assessable** counts the resource dimensions that carry demand but have no
  capacity to compare it with, grouped by reason. [Your own measurements](#your-own-measurements)
  can fill them.
- **Steps the stack's own rules do not allow** are calls that a security group or a role would refuse.
  `stackweight access` shows [who can reach what](../reference/cli.md#stackweight-access).

### In JSON

`--format json` gives the full evaluation: the estimate with every line item, the load
result with demand, utilisation, the working behind each figure (`trace`), the division of
operations by action and resource, the hops traffic takes (`routing.hops`), and the sweep
when asked for. The wall time is left out, so the same inputs give the same file, byte for byte.

Each hop is one step along the relations: `source` and `target` (an address, or `internet`
where traffic enters the stack or leaves it through a `via` gateway), the `operation`, its
`unit` (`ops/s` for counted operations such as requests and writes, `B/s` for bytes,
`ms/s` for compute time, `MB` or `connections` for concurrency), `per_s_avg` at average load
and `by_action`, each action's part. A `via` resource is a hop of its own. The web
workspace's Load flow view draws the counted hops.

### Usage figures and the load

The load engine produces monthly usage for the cost models (object requests, bytes
processed, data out), so `evaluate` needs no usage file for those. A figure in `--usage`
replaces the load's figure for the same address and key, and fills keys the load does not
produce, such as stored bytes. The same figures can be in the definition file, under
[`usage`](../definitions.md#usage-figures).

In the example above the usage file sets every usage figure the cost depends on, so the
total matches `stackweight estimate` with the same file. Leave `--usage` out to price what
the load produces instead.

## Scenarios

A scenario file changes the stack or the load for one run, without editing the infrastructure code or
the definition. Give it to `load`, `evaluate` or `compare` with `--scenario`. For
[your own stack](#your-own-stack), this asks whether bigger servers hold twice the users. Save it as
`plan.yaml`:

```yaml
name: twice the users, bigger servers
load_inputs:
  driver_values: {users: 40000}
overrides:
  aws_instance.api: {instance_type: m6i.xlarge}
```

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml --scenario plan.yaml
```

```text
Scenario: twice the users, bigger servers
...
Limits (3 of 3, the first to be full on top):
RESOURCE              LIMIT      AVERAGE   PEAK  HOLDS UNTIL
aws_instance.api      CPU           6.2%  18.8%          16x
aws_db_instance.main  CPU           5.6%  16.7%          18x
aws_instance.api      bandwidth     0.2%   0.6%         469x
...
```

`stackweight evaluate` with the same file says that it costs 563.53 USD a month instead of 315.53.

A scenario can have these fields. All are optional:

| Field | What it changes |
| --- | --- |
| `name` | The name shown |
| `overrides` | Attributes of resources, by address. `count` on a group resizes it, `placement.region` and `placement.zone` move a resource |
| `toggles` | `false` switches a resource or a whole group off |
| `added_resources` | New resources, in the form they have in [a parsed stack](../reference/parsed-stack.md). Their addresses get `added.` in front |
| `attribute_fills` | Values for attributes the code leaves unknown, by address |
| `variable_fills` | Values for variables, used wherever an attribute, or the region of a provider, is exactly that variable |
| `usage` | Monthly usage figures by address and usage key. They win over the load's and over worked-out ones |
| `load_inputs` | `driver_values`, `peak_factor`, `scale` (multiplies every count driver), `time_profile`, `load_profile`, `viewers` and `month` |
| `pricing` | Discounts, commitments and the rest of the [adjustments](estimate.md#adjustments). `--adjustments FILE` replaces it |

For example, on the dating app:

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

An address that matches nothing in the stack stops the command with exit code 1:

```text
error: no resource group at aws_instance.nope
```

## Sweep

`--sweep` evaluates the load and the cost at 20 driver scales from 0.1x to 5x and adds a
table of the monthly total and the highest peak use at each scale, with the resource
dimension it belongs to. Use it to see how cost and headroom move together as activity
grows:

```sh
stackweight evaluate infra --prices aws.jsonl.gz --definitions load.yaml --sweep
```

```text
...
Sweep:
 SCALE  MONTHLY USD  HIGHEST PEAK USE  AT
  0.1x       232.92              1.9%  aws_instance.api[1] cpu_ms_per_s
...
0.963x       312.13             18.1%  aws_instance.api[1] cpu_ms_per_s
 1.18x       332.33             22.2%  aws_instance.api[1] cpu_ms_per_s
...
 4.07x       597.26             76.3%  aws_instance.api[1] cpu_ms_per_s
    5x       682.65             93.8%  aws_instance.api[1] cpu_ms_per_s
...
```

Five times the users still fit on the two servers, and cost 683 USD, because only the data out grows.
When a scenario or the [time profile](../definitions.md#time-profile) changes, run it again.

Routing is linear in the action rates, so the sweep routes each action once, at one event
per second, and adds the actions up at each point's rates; this holds for any rate
expression, including actions whose rate does not follow the count drivers. Between points
only the resources whose usage changed are priced again. How long it takes is on the
[performance page](../reference/performance.md#the-command-line-and-the-engine). On a terminal
`stackweight evaluate` shows how far it has got on one line of
standard error, such as `Load sweep: point 7 of 20, 35%, about 10 s left`; `--quiet` hides
it (see the [progress line](../reference/cli.md#progress-line)).

## Your own measurements

Capacities come from the machine sizes in the price file and from the library shipped with the package.
The [benchmark sources page](../benchmarks/SOURCES.md) lists every entry of the library and where its
figure comes from. Some things have no published figure, such as how many writes a second your
database takes. If you have run a load test, its result can fill that gap.

Results of four tools can be read:

| Tool | Output to use | What it gives |
| --- | --- | --- |
| pgbench | Standard output of a built-in script | `db_write_per_s` and `db_read_per_s` (TPC-B, simple update), or `db_read_per_s` (select only). One transaction counts as one of each |
| sysbench | Standard output of an OLTP run | `db_read_per_s`, `db_write_per_s` |
| k6 | Summary as JSON (`--summary-export` or `handleSummary`) | `api_request_per_s` |
| JMeter | Results as CSV (`.jtl`), or a saved Summary or Aggregate Report | `api_request_per_s` |

There are three ways to import them.

**In the web app**, open the project's Benchmarks screen, choose the tool, say what was tested and paste
the output: see [Benchmarks](web.md#benchmarks). The figures are used by the project's next
evaluations.

**Over HTTP**, send the file to `POST /projects/{project_id}/benchmarks/import`: see the
[HTTP API](../reference/api.md#benchmarks).

**On the command line**, add them to a file in a folder of your own:

```sh
stackweight benchmarks import pgbench pgbench.txt --out capacities/measured.yaml \
  --match provider=aws --match type=aws_db_instance --match instance_class=db.t4g.medium
```

`--match` says what the figure is for: the provider, the resource type, and any attributes that must be
the same, here the size. `--date` gives the day of the run when it wasn't today. Run it again for another
tool or another size; the same run imported twice replaces itself.

Give the folder with `--benchmarks`. What you measured goes before the shipped library, as in a project on
a server, and everything else still comes from the library. Entries that are not measurements replace the
whole library.

A capacity is only used when the load has that operation. `load.yaml` has none yet, so add a write to the
steps of the page:

```yaml
        - {do: db_write, to: aws_db_instance.main}
```

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml --benchmarks capacities
```

```text
...
Limits (4 of 4, the first to be full on top):
RESOURCE              LIMIT           AVERAGE   PEAK  HOLDS UNTIL
aws_instance.api      CPU                6.2%  18.8%          16x
aws_db_instance.main  CPU                2.8%   8.3%          36x
aws_db_instance.main  query capacity     0.9%   2.7%         111x
aws_instance.api      bandwidth          0.2%   0.6%         469x
...
```

A file in the folder that can't be read stops the command, which names the file, the entry and the field.
`stackweight benchmarks validate --dir capacities` checks the folder without a stack.

A figure measured in a load test says what the whole machine takes for that mix of requests. The
[CPU time of a request](#where-the-times-come-from) says more: it also gives response times, and it
stays right when you change the machine's size.

## When something looks wrong

| What you see | What it means and what to do |
| --- | --- |
| `Limits: none is known for what this load uses` | There is no price file, or not for this provider. AWS machine sizes are read from it. Give `--prices` |
| `Load warning: actions.view_page.request.at: aws_instance.web[*] matches no resource in this scan` | A name in the definition is not in the stack. List the names with `stackweight parse` |
| `error: definitions actions.view_page.rate: no driver named 'user'` | A mistake in the definition. The path says where. Exit code 1 |
| `error: definitions actions.view_page.request.steps[0].tme: unknown field` | A key that doesn't exist: see [Load definitions](../definitions.md) |
| `no limit` as a response time | A limit is over 100% at that load. The limits table says which |
| The database is not among the limits | Give its CPU time as a `compute` step with `to:`, or [a measurement](#your-own-measurements) |
| `warning: definitions services.mail.price: no price is given, so its cost shows as unknown` | A service without a price. Nothing is wrong, but the total leaves it out: see [Services](../definitions.md#services) |
| `Not known, so not part of the simulation` | No capacity is known for this. Give a `limits` figure for a service, or a measurement |
| Kubernetes workloads have no price or no nodes | The stack declares no cluster. Give it with `--cluster`: see [Say what the pods run on](kubernetes.md#say-what-the-pods-run-on) |
| The total looks too low | `Not priced:` in the output lists the charges that are left out, and which price or figure is missing |

Every option and exit code is in the command-line reference: [`load`](../reference/cli.md#stackweight-load),
[`evaluate`](../reference/cli.md#stackweight-evaluate).

## In the web app

The web app does the same with sliders and charts: see [Over time](web.md#over-time) and
[Charts](web.md#charts), and [Load over time](history.md#load-over-time) for how to use them. While it calculates it shows the same steps as the command line:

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

## Next

- [Autoscaling and load distribution](scaling.md): how many instances run when, and which of them gets a request
- [Load definitions](../definitions.md): everything a definition file can say
- [Compare two versions](compare.md) before you merge a change
- [Follow a request](request-flow.md) through queues, functions and clouds
- [Several deployments, one system](deployments.md)
