# The load model

This page says how Stackweight works out response times, limits and what a load over time does
to a stack: every formula, every figure it assumes, and the shape of the result. To use it,
start with [Evaluate load over time](../getting-started/load.md#load-over-time).

## From a stack to queues

The router says how much of each operation every action puts on every resource. The model
reduces that to three things:

- a **pool** per group of equal instances (an Auto Scaling group, the members of a counted
  resource, servers written one by one that are alike and share one selector's work, a database, a
  table);
- a **limit** per thing a pool can run out of: CPU, memory, bandwidth, disk operations and
  throughput, connections, requests a second, provisioned units, ports, a quota of the account;
- per action, the **parts** its response time is made of.

A limit behaves in one of three ways:

| Kind | Examples | When it is full |
|---|---|---|
| Work that takes turns | CPU, disk, bandwidth, a connection pool, a locked row | It waits; the queue grows |
| A rate per second | API Gateway, KMS, S3 prefixes, DynamoDB units | The rest is refused |
| Something held while a request runs | Memory, database connections, NAT ports | The rest is refused, and a full one lets in as many as end |

`evaluate`, `load`, `compare` and the sweep use the same capacities: those of the model. Where there
are burst credits, the use of a limit is measured against what lasts without them.

Capacities come, in this order, from the definition's `runtime`, the
[benchmark library](../benchmarks/SOURCES.md), the published size of the machine type, and the
documented quotas listed [below](#every-figure-used). A limit whose capacity is not known is
never guessed. It is listed under `gaps` with the reason.

## Waiting for one resource

With arrivals at random moments, requests wait long before a server is full. For `c` servers
(the CPUs of a machine) at utilisation `p`:

```text
chance of waiting   C = Erlang's C formula for c servers at p
average wait        W = C * S / (c * (1 - p)) * (Ca² + Cs²) / 2
```

`S` is the time one piece of work takes, `Ca` the spread (standard deviation over average) of
the gaps between arrivals and `Cs` that of the work. With `Ca = Cs = 1` this is the M/M/c queue;
the last factor is Allen and Cunneen's approximation, exact for one server with random
arrivals. `Ca` is `clients.arrivals`, `Cs` is `variability`, both 1 unless you say otherwise.
Requests that wait do so for a time whose own spread follows Whitt's formula (1993):
`2p - 1 + 4 (1 - p) (1 + 2 Cs²) / (3 (1 + Cs²))`.

CPU time is shared: the operating system gives every running request a turn. A request is then
slowed in proportion to its own work, and the average is that of M/M/c whatever the spread. How
much its time varies depends on its size. A short request sees the crowd it arrives in and
nothing else; a long one sees the crowd change and pays close to the average. So the requests
are split into six sizes, and each gets the average and the variance of its delay: the result of
Coffman, Muntz and Trotter (1970) for one CPU, carried over to several and to other spreads.
`order: in_order` changes a group to first come, first served, which fits a program with one
event loop.

Served in order, work of very different sizes waits less on several CPUs than the formula above says.
While a heavy request runs on one of four CPUs, the quick ones still have three. Everybody waits only
when several heavy requests run at the same moment. So the work is split into quick and heavy requests,
and the chances of every number of waiting requests are worked out together with the number of CPUs
that heavy ones hold (the M/H2/c queue, solved with Neuts' matrix-geometric method, 1981). The average,
the square and the cube of the wait come from it. For work that varies less than an exponential time
the result is made shorter: with a short line by the time until the first of the CPUs is free, with
a long one by `(1 + Cs²) / 2`. With one CPU the whole distribution is that of Pollaczek and Khinchine.
Beyond 12 CPUs the gain is taken to be that of 12.

### A CPU limit

A container with a limit of half a CPU is not half as fast. Linux lets it run at full speed, on as
many CPUs as it has threads, until it has used 50 ms of CPU time within
[100 ms](https://docs.kernel.org/6.16/scheduler/sched-bwc.html), and stops it until the next 100 ms
begin. At a low load a request is not slowed at all; a burst stops dead. This applies to pods with
a CPU limit and to ECS tasks with a CPU size. What one period cannot do is carried to the next
(Lindley's recursion); Spitzer's identity (1956) gives the chance and the average of what is
carried. One period is then followed from its start: when its CPU time is used up, how long nothing
runs after that, and how much work stands still. Requests that all start again when a period begins
share the CPUs of the machine, which are taken to be four (`container.machine_vcpus`) or twice the
limit.

A request is held up in three ways. It may arrive while nothing runs and wait for the next period. It may
be longer than the CPU time of a period, and then it is stopped also when nobody else is there: 120 ms of
work take three periods with half a CPU. And others may use the CPU time with it, so that it is stopped
more often, the longer it is and the more there are. So most requests are not held up by others at all,
and a few stand still for many periods; the percentiles come from the three together. Work that runs
through many periods is never delayed more than by a CPU as slow as the limit, which is the upper bound.

A crowd that an overload has left is another matter. The threads in the container share the CPU time, so work that
needs three times as much of it is there three times as long beside the same others. Only a program that does one
thing at a time lets everybody wait the same.

A balancer that goes round or looks for the fewest requests saves containers more than it saves
ordinary servers. A container with CPU time left is ahead of a CPU as slow as the limit, by all the
CPU time of a period when it begins and by none at its end. Only a longer line stands still, and of
short lines hardly any is. What a request stops for by itself, because it needs more than the CPU
time of a period, no balancer can save.

That is for requests that run in parallel, on threads or processes. A program with one event loop,
such as Node.js or one uvicorn process, answers one after the other. Set `order: in_order` for it. The
loop runs at full speed as well until its container has used up the CPU time of a period, so with a
limit of 0.3 CPUs a request of 10 ms takes 10 ms when nobody is before it, not 33. What waits is the
queue of one server without a limit (Pollaczek and Khinchine) and, on top of it, the work that the
limit holds back from one period to the next, less what one loop could not have done anyway. Those who
find more work before them than the period has CPU time left wait until it ends, and then for as many
periods as the queue needs. Nobody waits longer than at a loop that is as slow as the limit. With one
CPU or more, one loop never uses up its CPU time and the limit does nothing.

### One queue after another

Requests don't leave a busy queue at random moments. Behind steady work they come out evenly,
behind uneven work in bunches, and the next queue feels it. How much depends on how far back that
queue remembers: the busier it is, the more the arrivals of the first queue count again. The two
are mixed as in Whitt and You's
[limit for the departures of a queue](https://pubsonline.informs.org/doi/pdf/10.1287/stsy.2018.0011)
(2018), with the time that counts fitted to simulated queues in a row. Streams that meet, and a
stream that is split over several machines, follow Whitt's Queueing Network Analyzer (1983).

## Requests at once

`concurrency` limits the requests one instance works on at once. A request holds its place
while it uses the CPU and while it waits for other services, so the limit depends on both.
Inside, that is a closed queueing network (CPU, busy databases behind it, and plain waiting),
solved with Buzen's convolution, which gives the rate at which `k` requests inside finish for
every `k`. The queue outside is a birth and death process with those rates. When a database
behind the pool is busy, its queue is part of the same network, because it can never hold more
requests than the pool lets through.

Four things are added to the textbook network:

- **Uneven work in order.** With few requests inside, a run of short pieces empties the queue at
  the CPU, and it idles while everybody waits elsewhere. The CPU's time is replaced by phases with
  the same moments (Tijms, 1994; Whitt, 1982) and the chain is solved exactly.
- **The other instances.** They have requests at the same database, but never more than they let
  in. Their average number is worked out for the whole group and takes its part of the database.
- **Work of others.** What other groups ask of the same CPU or database slows it by the exact
  factor for a shared station with several kinds of requests (Baskett, Chandy, Muntz and Palacios,
  1975).
- **Requests that need the slow part and requests that don't.** Say 7 of 10 find their answer in a
  cache and 3 wait for a busy database. Once every place is held for the database, nobody gets in
  until it has finished one; then a few quick requests pass one after the other. As many pass in the
  end, but in bursts, so the queue outside is longer. How much more their number varies follows from
  the chain of the requests at the slow part (Neuts, 1979): behind one busy server that a share `p`
  of the requests need, and with the rest done at once, it is `(2 - p) / p`. The wait outside
  goes with half of one plus that.

Instances that take their work from a queue serve one line together, because whoever is free takes
the next message. Requests that a balancer hands out wait at the instance they were given to: see
[how requests are handed out](#how-requests-are-handed-out).

## How requests are handed out

A load balancer, a Kubernetes Service, an ingress or a mesh decides which instance gets a request.
That changes how long requests wait, which instance is full first, and what happens while instances
join, leave or fail. It is read from the code, and [`balancing`](../definitions.md#balancing) says what
the code can't. The result names it for every group (`balancing`, and `stackweight load` under
"Requests go to").

| What stands before the group | Read | Without a setting |
| --- | --- | --- |
| Application load balancer | Algorithm, stickiness, slow start, deregistration delay, health check, cross-zone per target group | Each instance in turn, all zones; checks every 30 s, out after 2 failed ones |
| Network load balancer | Cross-zone, stickiness by address, health check, delay | Any instance of its own zone, by a hash of the connection |
| Classic load balancer | Protocol, cross-zone, draining, stickiness policies, health check | The instance with the fewest requests for HTTP, in turn for connections |
| Google backend service | Locality policy, session affinity, health check, draining | Each instance in turn; a network load balancer picks by a hash of the connection |
| Azure Load Balancer | Distribution mode, probe | A hash of the connection |
| Azure Application Gateway | Cookie affinity, draining, probe, capacity | Each server in turn |
| Kubernetes Service | Session affinity, readiness probe, grace period, gRPC ports | Any pod at random |
| ingress-nginx | `load-balance`, `upstream-hash-by`, `affinity` and `service-upstream` annotations | Each pod in turn; another pod is tried when one doesn't answer |
| Ingress of an application load balancer | Target type, target group attributes | With target type `instance` any pod, with `ip` each in turn |
| Istio and Linkerd, switched on for the pods | Labels and annotations of the pods, a DestinationRule's `loadBalancer` | The better of two pods: two different ones for Linkerd, two draws that may give the same pod for Istio |
| Gateway API | The Gateway's class | Each pod in turn with Traefik, HAProxy, Contour and GKE, any pod with others |

What can't be followed is named in the result, with the reason: `externalTrafficPolicy: Local`,
`trafficDistribution`, an ingress or gateway controller that isn't in the table.

**The queue at an instance.** Compared with requests handed out at random:

- *In turn* gives each of `n` instances every `n`-th request, so the gaps are more even: `1/n` as uneven
  with one node that hands out, more with several. For one server and exponential work the wait then
  is exact (the root of Kendall's equation for GI/M/1); other work is scaled as Krämer and
  Langenbach-Belz (1976) do.
- *The instance with the fewest requests* makes one line of all of them when they are busy. A request
  that waits does so for `1 / (c * (1 - use^n))` pieces of work with `c` CPUs per instance, because a
  line as wide as `n` instances grows by one request each with the chance `use^n` (Gupta,
  Harchol-Balter, Sigman and Whitt, 2007). It is never shorter than one line for all CPUs.
- *The better of two* leaves `use^(2^k - 1)` of the instances with `k` or more requests when there are
  many (Vvedenskaya and others, 1996; Mitzenmacher, 1996), and the common line on top when there
  are few.
- *The better of two draws* is what Envoy does, and with it Istio and `LEAST_REQUEST` of Google's
  balancers: each of the two is drawn from all instances, so in one of `n` cases both are the same one
  and there is no choice. With two instances that is every other request, and response times are about
  a tenth longer than with two different ones.
- Several nodes that hand out requests know only their own, which takes some of the gain away.

How often a request waits, and what several nodes lose, was fitted to queues in which every request
was played.

**Instances that get unequal shares** are followed apart: each kind has queues, burst credits and a
limit of its own. The response times are those of all requests together, and the group is full when its
busiest instance is. That is so

- without cross-zone balancing, when zones have different numbers of instances. With three in one zone
  and one in the other, that one gets half of everything, so the group carries half of what it could;
- when clients stay with an instance and there are few of them (`clients`): the share of an instance
  then varies by chance. The one with most of them changes as clients come and go, so it is over its
  capacity for about as long as a client stays, and not for good. The queue that such a load leaves behind
  is that of a fluid whose inflow wanders (an Ornstein-Uhlenbeck process) and whose outflow is fixed;
- while new instances get less.

**Joining.** A new instance gets requests when it is ready and has passed its first checks. With slow
start its share grows evenly. When clients stay, it only gets those that come from then on: with
clients that stay ten minutes, it has 63% of its share after ten minutes. One gRPC connection per caller
through a Service is the same: new pods stay idle until callers connect again.

**Leaving.** An instance keeps its requests until the drain time is over, and it is paid for meanwhile.
Requests that take longer fail.

**Failing.** An event that takes instances away is noticed after `fails_after` checks, half a period
earlier on average, and each of several by checks of its own. Until then their share of the requests
fails, and so does what they were working on, unless the balancer tries another instance. Then the
others take over. When the instances are back, they get requests after `joins_after` good checks.

### Messages taken in batches

A worker that takes ten messages at once (`runtime.batch`) works on them one after the other. Those at
the end of its batch wait although another worker may have nothing to do, so with the same number of
messages there fewer workers are busy. The messages still come and go one by one, so the queue stays a
birth and death process; what changes is how many workers are busy with `n` messages there. That comes
from a chain over the messages there, the busy workers and the messages in line, with the sizes of the
batches that come out of it. What each worker has left is not followed one by one: it is taken from
those sizes, so that the wait by Little's law and the wait from what is ahead of a message agree. Up to
8 workers and batches of 16 are followed. For more workers the figures go with the square root of
their number (Halfin and Whitt, 1981); larger batches behave almost the same below 95% load.

With 4 workers and batches of 10 at 85% load a message takes about 16% longer on average than with one
message at a time. At low load most batches hold one message and nothing changes. The most the workers
carry stays the same. When a batch is finished only as a whole (`done: together`, and always for a
Lambda function), each message also waits for those after it.

A limit on requests at once is the first to be full when its places run out with the queues there
are, more than 3% before anything the requests wait for is full itself. Otherwise that thing is
what fills the places, and it is named.

A connection pool (`connections`) works the same way in one step: a request holds a connection
for the query and for the queueing inside the database. There is one queue, not two: when all
instances together have fewer connections than the database could work on at once, requests wait for
a connection and hardly any wait inside the database; when they have more, it is the other way
round. Behind a limit on requests at once, the pool's queue is part of the same network: it is never
longer than the requests the instance has let in. When several instances fill one database, each
gets its share of what the database can do.

## Response times

An action's response time is the sum of its parts: the way to the handler, the wait for a place,
CPU work, each call with its wait, and the queueing at each busy limit. Steps with `alongside`
take the slowest of the group. A part with a `share` counts for that part of the requests. Steps with
`on_miss` go together: a request that misses takes all of them, one that finds its answer none.

Percentiles do not add up, so the whole distribution is combined: each part has a known Laplace
transform, their product is inverted numerically (Abate and Whitt's Euler method), and the
median, 95th and 99th percentile are read from the result. In a simulation, where this would be
done at every step, a gamma distribution with the same average and variance is used instead, moved
a third of the way to a lognormal one where times vary more than an exponential one does. Where a cache
answers some requests, hits and misses each get a curve of their own.

`LoadResult.latency` holds these figures at average and at peak load. A limit over 100% has no
steady state: the times are `null` and `limited_by` names the limit.

Each level of load has the instances that scaling makes of it. Every rule of a group is asked, as in a
simulation, how many instances it wants at what it sees, until none wants more or the group is at its most:
with a target of 50% CPU, work for 3 CPUs gives 6 instances of one. Tables with autoscaling, serverless
databases and platforms that run containers on demand are treated alike. A group never gets fewer
here than it starts with. Pods are counted by the cluster's own fit. How long the new instances take, and
what fails until then, only a load profile shows.

### A range near the limit

Close to full, a queue lives from chance. Two measurements of the same system at 95% can differ by
half. Where something on an action's way is more than 85% busy, the result therefore says
`certain: false` and gives a low and a high end as well. Eight of ten measurements of ten minutes
should fall between them. Six things make a measurement differ from the figure:

- chance over a long time: a relative standard deviation of `2 sqrt((Ca² + Cs²) / 2) / ((1 - p) sqrt(n))`
  for `n` requests at one instance (Whitt, 1989, "Planning queueing simulations"), which grows with
  requests of very different sizes;
- chance over a short time: requests that share a queue are not independent. When ten minutes hold few
  requests, they all meet about the same queue, and the measurement varies as much as
  [the part of the queue that is chance](#a-queue-that-is-nearly-full). In between, the variation
  falls as the queue is replaced by others. Several instances with a queue each even it out;
- the model's own error against simulated systems this busy: 8%, or 20% while a backlog grows or old instances work
  one off;
- counting: the 95th percentile of `n` requests has a relative standard deviation of `sqrt(19 / n) / 3`
  and their average one of `1 / sqrt(n)`;
- the draw of the clients: where `clients` is known and they are given to an instance by a key, or keep
  their connection, chance decides once which instance has most of them. The ends then also hold what
  one of ten draws stays under and what one of ten is above. A draw that takes the fullest instance
  over its limit makes a queue that grows for all of the ten minutes, so the high end can be many
  times the figure. The range is given from the load on at which such a draw is more than 85% busy;
- the moment at which scaling notices: a load doesn't rise when a platform looks at its metrics. While a
  load waits for new instances, every second more makes the queue longer, so the same load is played once
  more, with readings that come as late as one of ten times. When they come as early as one of ten, there is
  as much in line as there usually is later, and it is as much shorter as it is longer when they are late. An alarm reads its
  metric once a period, which makes 0.4 periods before or after the middle. A control loop as the
  HorizontalPodAutoscaler looks by a clock of its own at what another one has read, which makes 0.55. The ends
  hold the shorter and the longer queue, also after the new instances are there. Before the load rises, chance may
  have given the group [another count](#autoscaling) already. Where that is so in one of ten times, both plays are made, the early
  one from the higher count and the late one from the lower. In a spike eight of ten
  measurements fall between them on average, and fewer once the new instances serve: the
  [benchmarks](../benchmarks/index.md#answers-during-a-sudden-spike) have the figures.

The time spent queueing is taken to vary like a gamma time with these together, so a range of few
requests is not even: most measurements are shorter than the figure, a few much longer. The 95th
percentile of all moments contains the longest queues, which most measurements of ten minutes never
meet. For those it is a third of it in a line served in order, and three quarters on a shared CPU. A
point of a chart that stands for several steps has the lowest and the highest end of them.

It was checked on 60 random systems at 85% to 96% busy: 86% of the averages and 83% of the 95th
percentiles of single runs were inside. The range does not cover what the definition gets wrong:
work that takes 5% longer than you said moves the figure more than chance does.

## Work handed over

An action can set off others, with [`then`](../getting-started/request-flow.md#hand-work-on-then) or
because the code shows what starts it. Its rate is its own `rate` plus, for each action before it,
that action's rate times `times` x `share` / `batch`. Actions are worked out in the order the work
moves, so a chain of any length adds up; a circle is refused.

What carries the work counts the messages: one for each piece of work the sender hands over, and for
the worker one for each message it takes, or two a run on Amazon SQS, where it asks for messages and
then deletes them. Topics and
event buses that deliver by themselves count only what is sent to them. Without `wait: true` the
sender's response time has none of it. With it, the time of the work is added: `times` / `batch` runs one
after the other, for the `share` of events that hand any over.

Work that somebody waits for is a call, however many deployments and clouds are between the two. So:

- its time is the one it takes now, with every queue it meets, and not the one it takes at rest;
- what the sender refuses never asks for it, and what the sender tries again asks again;
- when it fails, the sender's request fails, and a full queue refuses instead of waiting for ever;
- with a limit on requests at once at the sender, never more than those are at the services behind it.

It gives the same figures as the same work written as steps of one request.

Work that one event hands over comes all at once. Ten jobs from one upload wait for each other even when
the workers are idle most of the time. With `n` jobs at a time the number `j` in the system has the
chance `p(j) * rate(j) = moments * (p(j - 1) + ... + p(j - n))`, which is exact for exponential times;
the average and the spread of the wait follow from it. `n` is `times` / `batch`, on average over all
events the action gets.

`LoadResult.handoffs` lists each one with its rate, and `written: false` for those read from the code.

## The way to another region or cloud

A step that uses something in another region takes the round trip on top of its wait, for each call.
Two Azure regions take the median that
[Microsoft publishes](https://learn.microsoft.com/en-us/azure/networking/azure-network-latency). Two
regions of other clouds in the same two cities take that figure as an assumption. For the rest the
figure comes from the distance between the cities: over the published pairs a round trip takes 3.4 ms
per 100 km up to 250 km, falling to 1.6 ms per 100 km at 13,000 km. A region Stackweight does not know
adds nothing and is said to be unknown.

The round trip is added only when the step's wait is assumed. A `wait` you give is taken as measured,
with the way in it. `StepTrace.distance_ms` holds the part that is distance.

## Which group answers

A request with a [`url`](../definitions.md#requests-by-url) is taken through the balancers in the code, from
the record or balancer with its host name to the group that handles it. Each platform's own order counts:

| Balancer | The rule that is used |
| --- | --- |
| Application Load Balancer | The lowest priority number that fits, then the default action |
| API Gateway | The full path before one with variables, the longest before `{proxy+}`, then `$default` |
| CloudFront | The first behaviour in the order they are listed, then the default one |
| URL map | An exact path before the longest prefix; route rules by priority |
| Application Gateway | The first path rule that fits in the order they are listed, in any capitals |
| Front Door | The most specific host and path |
| Ingress | The longest path, then `Exact` before `Prefix` |
| HTTPRoute | Exact path, longest prefix, method, most headers, most query parameters |
| Istio | The first rule that fits |

An action whose requests go to several groups is followed as one flow for each group, with the action's
rate times the group's share. Every group has its own queues, scaling, credits and cost. The action's
figures are put together again at the end:

- The average is that of all requests. The percentiles are those of the mix: the share of requests
  within a time is the sum of `share * share within that time` over the groups, and the 95th percentile
  is the time at which this reaches 95%.
- A try that fails goes to any of the groups again, by their shares.
- A mirror's copies load their group. They are in no response time and no error rate.

Compared with requests played one by one through two servers at 5% to 85% use, the median, the 95th and
the 99th percentile of the mix are within 5%.

**When a group is gone.** What happens to its share is what each platform documents:

- Weighted target groups of an Application Load Balancer and weighted backend services of a URL map keep
  their shares, so those requests fail. The same goes for `backendRefs` of an HTTPRoute.
- Backends in one Google backend service, a Load Balancer's pool or a Service give theirs to the others.
- An origin group of CloudFront tries the second origin at once, for `GET`, `HEAD` and `OPTIONS` only.
- Front Door, Traffic Manager, Global Accelerator and Route 53 records with health checks move the share
  to the places that work, by priority and then by weight. When none works, all are used.

A name or an accelerator moves only when its checks have failed often enough: the time between checks
times the failures it takes, less half a check, and half of the record's TTL, since callers ask again
at different moments. Without figures in the code these are 30 seconds and 3 failures.

**While groups scale.** A balancer that holds the instances of several groups in one list gives each
instance the same share, so a group that grows gets more of the requests. Google's backends share by
their capacity: `max_rate_per_instance` or `max_utilization` times the instances there are, and
`capacity_scaler`. Weights in a rule do not change with the size of a group.

Revisions of one Cloud Run service or container app, the versions of a Lambda alias and the steps of a
canary release run the same service, of which the code describes one version. They count as one group,
and the evaluation says so.

## Load over time

A [profile](../definitions.md#load-profile) is a series of multipliers of the average load, one
per step. Each step:

1. The load is the profile's figure times each action's average rate, plus the retries that come
   back in this step.
2. Instances that finished starting join. Quotas and credits are refilled and spent.
3. Work passes the pools in order, callers before what they call. What a full limit holds back
   does not reach what is behind it.
4. Each queue moves towards the steady state of the current load, by solving
   `L' = L + step * (arriving - full_rate * use(L'))`, where `use(L)` is the inverse of the
   steady-state length. That is the pointwise stationary fluid flow approximation (Wang, Tipper
   and Banerjee, 1996): under capacity it is the formula above, over capacity the queue grows by
   exactly what is not served. [Close to full](#a-queue-that-is-nearly-full) it is corrected.
5. Autoscalers read their metrics and decide.

A step may be long, such as half an hour of a week, and an autoscaler acts within seconds. So where a
group scales, a step is played in parts of two minutes at the most, and of 20 seconds while the load
turns or instances are on their way. For five minutes after a change of a group that follows the length of
a queue or its response time it is 10 seconds, since both are soon long or gone. The figures of the step are those of its parts: averages for rates,
times and use, the most for what is paid at one moment. A reading is used and an instance is billed at
its own time, whatever the steps. The other way round, a few steps with nearly the same load are played as
one while nothing is close to a limit, and what lies between is on the line that joins them.

When the run is over, each backlog is followed once more. A message that arrives now is served
after those before it, and by then there may be more workers: it waits until as many have left as
had come. On a shared CPU a request ends when the parts of it done at each moment add up to one.

Profiles that repeat are run through once before anything is recorded, so a day starts in the
state a day ends in. Others start after hours at their opening level.

A machine that has lost part of its capacity, because its credits are gone or through an event on a
single server, also does the work itself slower: with half of a CPU left, 10 ms of work take 20.

### A queue that is nearly full

Near 100% a queue needs hours to settle, and what a measurement shows depends on how long the load has
lasted. Seen from far away such a queue is a random walk that can't go below zero (a reflected Brownian
motion, Harrison, 1985) with the drift `d = arriving - full_rate` and a variance `v` a second. Three
things follow from its formulas, without any figure of ours:

- While it grows it idles less than a settled queue of the same length: at exactly 100% `2 / pi` of
  that, and with more load hardly at all. After `t` seconds at 100% it is `sqrt(2 v t / pi)` long.
- With room for `K` requests (`queue_limit`) its length is spread like an exponential time cut off at
  `K`. The density at `K` is what it refuses: at 100% load one request in `K + 1`, with an average
  length of `K / 2`. Below 90% the share refused is that of the M/M/c/K queue.
- How much of its length is chance: all of it when it has settled (the standard deviation is the
  average), three quarters while it grows at 100%, little when it is overloaded or full. The rest is
  there for everyone, so it moves the response times and doesn't spread them.

### Retries, timeouts and what a full queue does

A request that is refused, or takes longer than `clients.timeout`, fails. Each failure is tried
again up to `clients.retries` times: with a share `f` failing, one request makes
`1 + f + f² + ...` attempts, which is how a small overload becomes a large one. The error rate in
the result counts requests that failed after every attempt. A caller waits `clients.backoff` before the
next attempt, on average: of those who wait, a share of `1 - exp(-step / backoff)` comes back in a step.

A queue holds as many requests as can still be answered in time and refuses the rest
(`queue_limit` sets a smaller limit). Many programs do worse: they go on working for callers that
have gone. Set `clients.abandoned_work: true` if yours does. Then the queue grows, every answer
comes too late, and the overload lasts long after the load is back to normal.

### Autoscaling

A rule reads the average metric once per period (for a queue the messages in line at that moment,
without those being worked on), sees it `delay` seconds later, and acts after `points_out` readings over the target. New instances serve `ready_after` seconds after their
launch and are paid for from the launch. For target tracking the wanted count is
`instances * metric / target`, rounded up. An alarm of AWS that stays on acts again every minute, and its
cooldown or the warm-up says whether that adds anything. While the cooldown of Application Auto Scaling
lasts, what was added counts as part of what is asked for next, so only a larger change goes through. A
SageMaker endpoint and an ElastiCache cluster take the next change when the last one is done. Nobody lines up the periods of a metric with the
load, so a limit that is passed is taken to be passed in the middle of one. The first period whose average is over
the limit also needs enough of the higher load in it: with 45% before, 100% after and a limit of 60% that is 27% of a minute,
so its reading comes half a minute and 27% of a minute after the load. The length of a queue is read at one moment and not
averaged, so there it is half a period. An alarm over several periods has its limit passed in the
middle of one of them. A CPU cannot be more than 100% busy, so with a target of 50% one
decision at most doubles a group, however large the load is. That is why spikes outrun it.

A group may have several rules, each with its own metric, period and delay. It grows to the largest count that
any of them asks for, and shrinks only when all that can remove instances agree
([AWS](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html),
[Azure](https://learn.microsoft.com/en-us/azure/azure-monitor/autoscale/autoscale-understanding-settings),
[Kubernetes](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)). A step policy
of AWS acts on its own alarm and asks nobody. A rule whose metric has no figure adds nothing and stops the others from
removing; `gaps` names it.

Whose figures a reading is of matters while a group grows:

- An HPA adds up the figures of the pods that had one. Those that start count as idle before it looks at its
  tolerance, and the CPU of a new pod counts after one window of its metric.
- Google doesn't say how old the figures are that the autoscaler of a managed instance group acts on. Half a minute is assumed,
  and the range of a spike allows for none and for a whole one.
- Instances in their warm-up are left out of the average of an Auto Scaling group, and are a part of what the
  next step adds. The warm-up begins when the instance is in service, before a balancer has checked it.
- An autoscale rule of Azure averages its whole window, with the minutes from before the last change. Fewer
  instances are only taken when that would not start the rule that adds them again.

| Beside the rules | How it is played |
|---|---|
| Limits per time (`behavior` of an HPA, scale-in control) | As the Kubernetes controller does it: each policy counts from the number at the start of its period, `selectPolicy` picks one, and the stabilization windows go first |
| Plans by the clock | A scheduled action sets bounds and count, and they stay. A profile with an end takes the place of the bounds, one with a date before one that recurs. A cron trigger or a Google schedule only raises the minimum. Times are those of the plan's zone, with the days on which clocks change |
| Predictive scaling | The load of each hour in the period before, over the target. The instances are started `SchedulingBufferTime` before the hour. It never removes any, and passes the maximum only where the policy says so. A profile that doesn't repeat is one that nobody foresaw |
| Warm pool | Its instances start in their own time, cost their share while they wait, and are replaced |
| Zero instances | The last one goes after the cooldown without work, the first comes at the next look. Messages wait in their queue meanwhile; requests fail, unless something in front holds them (KEDA HTTP add-on, Knative) |
| Spot instances | An event with `interrupt` takes a share of them. The group starts as many others at once |
| Leaving instances | They finish their requests for the drain time and are paid for until then |
| A zone that is gone | An Auto Scaling group or ECS service starts as many others in the zones that are left, once it has noticed |

| Platform | Read from the code | Behaviour |
|---|---|---|
| Auto Scaling group | Target tracking, step and simple policies with their alarms, warm-up, detailed monitoring | 5 minute metrics unless detailed monitoring is on; instances warming up are left out of the average |
| ECS service | Application Auto Scaling target and policy | 1 minute metrics, 3 readings out, 15 in, cooldowns |
| Kubernetes workloads | HorizontalPodAutoscaler, or KEDA's `ScaledObject` or `HTTPScaledObject` | Every 15 s, 10% tolerance, at most double or 4 pods more per 15 s, 5 minutes before removing; CPU compared with the request |
| Nodes of a Kubernetes cluster | Node pools of the stack, or the cluster you give, with their minimum and maximum | All workloads share them. Every 10 s a look for pods without room, then the time a machine takes to start; a node goes after 10 minutes without need. The `auto_scaler_profile` of AKS and `consolidateAfter` of a Karpenter `NodePool` replace these times. Pods are packed as in the [estimate](../getting-started/kubernetes.md) |
| Machines behind other containers | `runtime.hosts` | A pod or task with no room waits for a new machine |
| Managed instance group | Autoscaler | The signal that asks for most machines, initialization period, 10 minutes before removing |
| Scale set, App Service plan | Autoscale setting | Rules on a time window, cooldown; the profile that holds at the time. A web app runs on every instance of its plan, and the plan is what costs; several apps on one plan are each played as if they had it alone, which is a gap. Prediction starts instances `look_ahead_time` before the load of the days before |
| App Service automatic scaling | Workers and most workers of the plan | An instance more when the CPU is 70% busy (assumed: Microsoft gives no figure), at most one a minute; one more is kept warm and paid for while there is load; instances go after ten minutes |
| Event Hubs auto-inflate | Throughput units and their maximum | 1,000 events or 1 MB a second each; units are added at 90% (assumed) and never taken away. The most units of an hour are paid for |
| Service Bus Premium, API Management | Units and the autoscale setting | Its rules on the use of the units. What a unit takes comes from [`limits`](../definitions.md#services). A new API Management unit takes 15 minutes; messaging units go from 1 to 2, 4, 8 and 16 |
| Application Gateway v2 | Fewest and most instances | 500 Mbps for each instance, which takes four minutes to come. Billed by capacity units of 2.22 Mbps, and never fewer than ten for each instance of the minimum. What a firewall's rules take is a gap |
| Spanner, Bigtable | Fewest and most nodes or processing units, CPU targets | Nodes for the CPU target; what a node does comes from [`limits`](../definitions.md#services). Asymmetric options and several clusters are gaps |
| Read pools of Cloud SQL and AlloyDB | Fewest and most nodes, targets, cooldowns, schedules | As a group of machines, on the CPU or on connections |
| App Engine | Fewest and most instances, targets | Standard as Cloud Run, flexible as a managed instance group |
| Container Apps | Scale rules, fewest and most replicas | As KEDA: every 15 s, double or 4 more at a time, 5 minutes before removing |
| Lambda | Reserved concurrency, the `scaling_config` and `provisioned_poller_config` of a queue's event source mapping | 1,000 more environments per 10 s; 1,000 at once per account; runs that read a queue grow by 300 a minute up to 1,250 or its maximum concurrency, in provisioned mode by 1,000 a minute with ten for each poller. Close to the limit some requests are refused by chance (Erlang's loss formula), which matters for small limits |
| Lambda provisioned concurrency | Its number, target tracking and scheduled actions | Prepared environments start nothing. The same formula says how many requests find none free: those start on demand, with a cold start and at the price of running on demand. A change takes a minute and a half to begin. Without requests the alarm has no figure, so nothing is removed |
| Machines under ECS tasks | The capacity provider of the service or its cluster, with managed scaling | Once a minute the machines that all tasks need, over the target capacity. No more within the warm-up, two at first when there is none, and empty ones go after 15 minutes, half of them a minute at the most. How many tasks fit comes from the CPU and memory of the task and the machine |
| Aurora and Neptune readers | Scalable target and policies of the cluster | Send reads to the instances that are readers. One instance is the writer: the one called writer or primary, else the first in line by `promotion_tier`. A writer written in the same resource as the readers is counted, and the gaps say that its writes are spread too |
| ElastiCache shards | Scalable target and policies on `NodeGroups` | The CPU of the engine is that of one core. A fifth of the shards at the least is added at a time; some go when the metric is under 75% of the target |
| SageMaker endpoint | The first production variant, its target and policies | Invocations of a minute for each instance, or steps |
| Spot Fleet | Target capacity, target and policies | As an Auto Scaling group of spot instances |
| Elastic Beanstalk | `aws:autoscaling:asg` and `aws:autoscaling:trigger` | The trigger's two alarms, on outgoing traffic when it says nothing, and six minutes between two changes |
| App Runner | Fewest and most instances, requests at once | One more when those there are full. Memory is paid for all of them and CPU for those at work |
| Kinesis stream on demand | Its mode and region | It takes twice its highest load at once. A new highest load counts after 15 minutes. A record uses a thousandth of a MB/s at the least |
| Cloud Run and its functions | Most and fewest instances of the service and the revision, concurrency, CPU and concurrency targets, manual mode | Follows the requests in progress and the CPU, at 60% unless the code says more; idle instances stay for a while. Under one CPU an instance takes one request at a time |
| Azure Functions | Plan, scale limits, instances always ready, HTTP concurrency | Consumption and Flex Consumption follow the requests in progress. An Elastic Premium plan does so too and pays for its instances and a warm one. On a dedicated plan nothing scales but the plan |
| Serverless Azure SQL | Least and most vCores, pause | Uses and pays for the vCores the work needs, never under the least; nothing once it pauses |
| Aurora, DocumentDB and Neptune Serverless | Least and most units of capacity | Capacity takes about 2.5 minutes to double, as measured for Aurora |
| DynamoDB and Keyspaces | Provisioned, with or without auto scaling, or on-demand | 5 minutes of unused capacity saved; auto scaling after 2 minutes over its target or 15 minutes 20 points under it, by the units consumed; each change takes 3 minutes, and a table is made smaller 4 times and then once an hour, reads and writes together; on-demand serves twice its last peak at once |
| Cosmos DB | `throughput` or the autoscale maximum, of the container or of its database | Reads and writes draw on the same request units, sized by the item; no saved capacity. Containers without units of their own share those of their database, and count as one service with its name |
| SignalR, Web PubSub | Units and the autoscale setting (Premium) | 1,000 clients connected to a unit. A client that stays connected is a `db_connection` with a `latency_ms`. Rules on the connection quota are followed, with one unit more or less at a time; one on the server load is a gap |
| Vector search on Vertex AI | Fewest and most replicas with machines of their own (`dedicated_resources`) | A search is CPU work there. Replicas for 60% of the CPU |

#### What is read of the rules

The same rule gives the same result in every format: Terraform, Ansible, CloudFormation, SAM and CDK,
Azure templates and Bicep, Kubernetes manifests, Helm and Kustomize, and Kubernetes objects declared in
Terraform. What the code says needs no line in the definition.

| Platform | Rules | Metrics | By the clock, and more |
| --- | --- | --- | --- |
| Auto Scaling group | Every policy: target tracking, step and simple policies in both directions, each with the alarms that run it (statistic, period, data points, comparison) | CPU, network, requests per target, response time, the length and age of an SQS queue, and a queue divided by the number of instances | Scheduled actions with their time zone, predictive scaling, warm pools, on-demand base and spot share, weights, instance warm-up, detailed monitoring |
| ECS service, DynamoDB table | Target tracking and step policies of Application Auto Scaling | CPU, memory, requests per target, and the metrics above | Scheduled actions (`cron` and `at`) |
| Managed instance group | Every signal at once, `ONLY_UP`, scale-in control | CPU, use of the load balancer from the backend service's rate or CPU limit, network, memory, requests, Pub/Sub messages | Schedules, predictive CPU |
| Autoscale setting | Every rule with its own window, statistic and cooldown; change by a count, a percentage or to a count | CPU, memory, HTTP queue, network, Service Bus and storage queues | Profiles that recur or have dates, with their own bounds and rules |
| Container Apps | `http`, `tcp`, storage queue and KEDA rules | Requests, connections at once, queues, CPU, memory | Cron rules, zero replicas |
| HorizontalPodAutoscaler | Every metric, as average or total; `behavior` with policies, windows and tolerance | CPU and memory of the pod or one container; requests, requests at once, queues and response times by their names | Zero pods where `minReplicas` is 0 |
| KEDA | Every trigger; polling, cooldown and activation; the HTTP add-on | CPU, memory, queues (SQS, Service Bus, RabbitMQ, Kafka, Pub/Sub, Redis and others), Prometheus queries on requests, requests at once or queues | Cron triggers, zero pods, `idleReplicaCount` |

Figures are turned into the model's units: requests or bytes of a minute into those of a second,
seconds of response time into milliseconds, an amount of CPU per pod into a share of its request.
Microsoft counts the "concurrent requests" of a container app as the requests of 15 seconds divided by
15, so that rule is one on requests a second.

A metric of your own, or a Prometheus query, is recognised by the words in its name:
`http_requests_total` counts requests, `rabbitmq_queue_messages_ready` a queue, `requests_in_flight`
requests at once, `histogram_quantile(0.95, ..._duration_seconds_bucket)` a response time.

What can't be followed is listed under the gaps of the result as `scaling`, with the resource and the
reason, and no other rule takes its place. That is so for metrics the load doesn't give, sums of
several metrics other than a backlog per instance, a formula of KEDA, a VerticalPodAutoscaler
that changes requests. Two autoscalers for one workload are named too: the controller
then scales nothing.

Services whose load a definition can't describe are named the same way, with the fewest and most
units that the code allows: replicas of a cache and nodes of Memcached, the indexes of a DynamoDB table,
EMR, Glue, Batch, Airflow, Flink, MSK Connect, DMS, Redshift, OpenSearch Serverless and Ingestion,
ElastiCache Serverless, and Lambda's managed instances; the jobs of Azure Container Apps, Data Explorer,
Synapse Spark, Stream Analytics and Logic Apps Standard; BigQuery reservations, Dataflow, Dataproc and VPC connectors. Their price stays the one of the code or of the usage
figures.

Disks that grow by themselves cost what they have grown to. Give `stored_bytes` under `usage`, for MSK that
of all brokers together. A disk never shrinks, and one that is large enough keeps the size in the code.

| Disk | Grows when | By | Up to |
| --- | --- | --- | --- |
| RDS with `max_allocated_storage` | a tenth or less is free | 10 GiB or a tenth, whichever is more | `max_allocated_storage` |
| MSK brokers with a storage policy | their use reaches the target of the policy | 10 GiB or a tenth, whichever is more | the policy's maximum |
| PostgreSQL flexible server on Azure with `auto_grow_enabled` | a fifth (from 1 TiB on a tenth) or 64 GiB is free, whichever is less | it doubles | 2 TiB, because the server has to stop to reach 4; from 8 TiB on up to 32 |
| MySQL flexible server on Azure, unless switched off | under 100 GB less than a tenth is free, from there less than 10 GB | 5 GB, from 100 GB on a twentieth | 16 TiB, memory optimized 32 |
| Cloud SQL, unless `disk_autoresize` is off | less than 5 GB and a 25th of the disk is free, 25 GB at the most | as much | `disk_autoresize_limit`, 64 TB without one |
| Cloud SQL on a Hyperdisk | less than a twentieth or 5 GB is free, whichever is more | 15% or 5 GB, whichever is more | the same |

#### In a Kubernetes cluster

The same workload scales the same on EKS, AKS, GKE and a cluster of your own; only its nodes differ.

| In the code | What the load does with it |
| --- | --- |
| Knative Service | Its autoscaler looks every 2 s at the requests at once (or a second) of the last 60 s, and of the last 6 s in a burst. The last pod goes after a minute without requests |
| KEDA `ScaledJob` | At every look one Job for so many messages, by its strategy. A Job ends when its messages are done, and is paid for until then |
| StatefulSet | One pod starts after the other, unless `podManagementPolicy` is `Parallel` |
| Startup and readiness probes | A new pod serves no sooner than their `initialDelaySeconds` |
| ResourceQuota | Pods over it never start: it caps the autoscaler's maximum, and the gap names it |
| PriorityClass | Pods with a higher priority take the place of others. So pause pods with a low one give their room at once, and a node starts for them |
| Cluster autoscaler | A node goes when it is less than half full for 10 minutes, one at a look, and none for 10 minutes after nodes were added. The `auto_scaler_profile` of AKS and the command line of an autoscaler in the stack change these figures |
| Karpenter's NodePool | A look about every second for pods, every 15 s for nodes to take away. `consolidateAfter` (0 s when it isn't set), `WhenEmpty` and budgets without a schedule (10% at once when there are none) count |

A cluster autoscaler looks at each node. Here a pool goes by how full its nodes are on average, so in truth
one more may go where pods lie unevenly. A
PodDisruptionBudget doesn't limit an autoscaler of pods. One that lets no pod be moved, or a pod marked as
`safe-to-evict: "false"`, keeps nodes that would go; the gaps name it. They also name what a VerticalPodAutoscaler
changes, node pools that AKS or GKE make themselves, a MachineAutoscaler of OpenShift, and GKE's profile
`OPTIMIZE_UTILIZATION`, for which Google publishes no times.

When instances join a group that has a backlog, every one gets as many of the new requests, but
requests that already wait stay where they are, as behind a load balancer. So the first ones stay
full and may go on refusing while the new ones have room: their queues are followed apart until both
are as long. Some answers then take as long as the queue at an old instance and the others no time, and the
percentiles are those of this mix. Old instances that still work a backlog off are full though the group is not, so there
is a [range](#a-range-near-the-limit) until they are done.

On a CPU that requests share, a crowd that would make a usual request take `m` seconds does `1 / m` of it each second. A
request is followed until these parts add up to its own work, along the crowd of the instance it came to: it meets those
that come later too, and one with three times the work meets more of them. When the crowd changes within a step, the slow
answers are those of the requests that come close to its longest, so a 95th percentile is followed from 78% of the way there. Work from a queue is taken by whoever is free.

**Chance adds instances too.** With few requests the CPU use of a quarter of a minute is not that of the
hour: its relative variance is `(1 + Cs²)` over the number of requests in it. Two pods that need 48% on
average, with a target of 50%, pass 55% in one reading of thirty. That adds a pod, and because the
highest reading of the last five minutes decides when pods go, it stays. The chance of each reading is
that of a gamma figure, which leans to the high side. An alarm that needs `n` readings in a row with a chance `p` each
goes off once in `(1 - p^n) / ((1 - p) p^n)` readings. An average over `m` of them moves over its limit more often than
one of `m` readings side by side: with a limit `u` standard deviations away, once in `sqrt(pi m) / (u p)` readings (the rate at
which a normal process crosses a level), or in `m / p` when the limit is near. An instance is added when the chances since the last
change add up to one such reading, and one is only taken away when the highest reading to expect in the time
the rule looks back allows it. The same goes for a number of requests, which varies by itself, and for the
length of a queue at one moment: messages at work vary as a count does, a line as much as it is long.

Not modelled: the choice of Karpenter or a cluster autoscaler between machine types, sending quotas of
SES (they differ per account), and the time limit of an API gateway's route.

### Credits

A limit with burst credits runs at its burst rate while there are some, spends what it uses
above the baseline and saves what it leaves below it: CPU credits of T and B sizes, gp2, st1 and
sc1 volumes, EFS, the EBS and network burst of smaller instances, API Gateway's token bucket and
DynamoDB's saved capacity. Without credits it drops to the baseline, or goes on for a charge
where the size is in unlimited mode; that charge is in the cost.

A resource starts with full credits if the load before the profile leaves some over, and with
none if not. That load is the average of a profile that repeats and the opening level of one that
does not.

### Caches and events

`cold_cache` empties the caches: every relation's `miss_ratio` and every step with `on_miss`
rises to 100% and falls back. The popularity of the keys follows Zipf's law: the `k`-th of `N` keys is
asked for with a chance `p(k)` in proportion to `k ^ -popularity`. After `n` requests the misses are

```text
misses(n) = sum over k of p(k) * exp(-p(k) * n)
```

until they are down to the usual share, where the cache is full (Che, Tung and Wang, 2002). `N` is
chosen so that 95% of the hits are back after `warms_in` at the average load. So the keys asked for
most are back within seconds and the rare ones take the rest of the time.

A key is back when the first answer to any request that missed it is back. What is refused fills
nothing, and what is let in counts from the moment its answer comes:

- Queries that wait in line for a connection, or for a database that takes them one by one, are
  answered in the order they came. The model counts back from now by as many misses as stand in line.
- Queries that share a CPU are each as likely as the others to end next, however late they came. In a
  short time `t` a share of `answers per second * t / queries under way` of them ends.

So a database that can't keep up keeps the cache empty for longer. But it does not stay empty for
ever: a popular key is asked for again and again, and one query that gets through and is quick is
enough to bring it back. The first seconds decide how bad it gets, so steps are split into parts as
short as a tenth of the time the cache has been filling.

Response times are those of the requests that are answered. When the database refuses two queries of
three, everyone who finds the answer in the cache is still answered at once, so fewer of the answers
are ones that waited.

The steps with `on_miss` are then taken by more requests, with all that follows for connections and
response times. Only the requests that take such a step need a connection for it. `events`
take a share of a resource's capacity away or make it slower for a while. A group loses that share
of its instances, and what they had goes to the others once [a check has noticed](#how-requests-are-handed-out).
With `zone` the instances in that zone are gone. The last instance works slower instead. With
`capacity: 0` whatever needs the resource fails.

## What breaks first, and what would hold

Every stretch in which a limit refuses work or stays over capacity is a finding, and so is a
missed goal, spent credits, a queue older than `goals.queue_age`, a group at its maximum, and
connection pools that can together open more connections than the database accepts. A finding
names an earlier one as its cause when the two overlap and touch the same actions.

A fix is never only computed. The change is made in the model and the whole profile is played
again; `holds` says whether the problem is gone, and `then` what breaks instead. `survival` is
the shortest list found that way with which nothing breaks. Fixes tried are: more instances, a
higher maximum, more instances before the rise, a bigger size, and a higher quota or pool.

## Cost over the same time

The estimate is made again with the averages of the simulation: average instances paid for (those starting,
finishing their requests, or waiting in a warm pool at their share included) and table
capacity, ACU hours, credits bought, and usage at the load that was served, retries included. So
the prices, tiers and allowances are those of the [estimate](pricing-model.md). For a profile
that repeats, `usd_per_month` is that figure. Hours share it: what is paid per instance follows
the instances of that hour, what is paid per use follows its load, the rest is the same every
hour. For a profile that does not repeat, `extra_usd` is what it costs beyond the same time at
the usual load. A part without a price is left out and the note says so.

The cost of a fix is that of the instances it adds, at the average of a repeating profile or, for
a one-off event, if they stay all month. It is `null` when it is not known.

## The result

`Evaluation.load` has two lists that are always there:

`latency`, one entry per action and load:

| Field | Meaning |
|---|---|
| `action`, `load` | The action; `average` or `peak` |
| `per_s` | Events per second at that load |
| `idle_ms` | Average with nothing else running |
| `mean_ms`, `p50_ms`, `p95_ms`, `p99_ms` | Response time; `null` when a limit is over 100% |
| `parts` | `name`, `work_ms`, `queue_ms`, `share`, in order; they add up to the average |
| `limited_by` | The limits over 100% |
| `complete` | `false` when the definition does not say how long the action waits for others |
| `certain` | `false` when something on its way is more than 85% busy; see [the range](#a-range-near-the-limit) |
| `mean_low_ms`, `mean_high_ms`, `p95_low_ms`, `p95_high_ms` | The range then, else `null` |
| `routes` | When the requests go to several groups: `to`, `share`, `mean_ms`, `p95_ms`, `is_copy`, `limited_by` of each |

`limits`, the first to be full on top:

| Field | Meaning |
|---|---|
| `address`, `limit`, `label` | Where (for servers that share the work, their group, or the first of them when they are written one by one), the name of the limit, the same in words |
| `members` | The resources of the group, empty for a part by itself |
| `use_average`, `use_peak` | Share used; 1 is full. With credits, of what lasts for ever. With the instances that scaling has at that load, if these are more than it starts with |
| `instances`, `use_at_start` | The instances (or units of a table) at the peak, and the share the peak would use of those it starts with; `null` when scaling adds none |
| `holds_until` | Multiple of the average load at which it is full with every instance scaling may add; `null` beyond 1,000 |
| `capacity`, `unit`, `source` | What it takes now and where the figure comes from |
| `account_wide` | It belongs to the account, not to this resource |

`requests[].routes` says for each group which rules sent the requests there (`rules[]` with `source` and
`label`), its `share`, `per_s_avg` and `usd_per_month`, and whether it gets copies (`is_copy`), only
stands by (`standby`), is the balancer's own answer (`answered`) or is `missing` from the code.
`hop_shares` lists the shares that a relation took from a rule.
`balancing`, one entry for each group with something that hands out its requests:

| Field | Meaning |
|---|---|
| `address`, `members` | The group |
| `by`, `source` | What hands them out, and the resource it was read from (`null` when the definition says it) |
| `algorithm` | `random`, `round_robin`, `least_requests`, `two_choices`, `two_draws` or `hash` |
| `zones`, `cross_zone` | Instances by zone, and whether the share of a zone goes to all of them |
| `sticky_s`, `drain_s`, `notices_s` | How long a client stays, how long an instance that leaves is kept, and how long one that is gone still gets requests |
| `busiest` | The work of the busiest instance over that of an average one |
| `unread` | What the code says that can't be followed, with the reason |

`Evaluation.scaling`, one entry for each part whose number of instances can change, with or without a
load profile:

| Field | Meaning |
| --- | --- |
| `address`, `members` | The part |
| `unit` | What is counted: `instances`, `pods`, `nodes`, `tasks`, `environments`, `ACUs` or another word |
| `by` | What changes the count, such as `target tracking` or `Karpenter` |
| `now`, `low`, `high` | How many there are at the average load (`null` when that is not known), the fewest and the most (`null` when nothing limits it) |
| `triggers[]` | What makes the count change: `kind`, `text` (`CPU over 55%`), `metric`, `target` and `source`, the resource it was read from |
| `warm`, `spot`, `to_zero` | Instances kept prepared, the share that the provider may take back, and whether it goes to none |
| `runs_on` | The node pools its pods run on |
| `usd_per_month` | What one of them costs a month, `null` where one has no price of its own |
| `unread` | What else changes it and can't be followed, with the reason |

`Evaluation.timeline` is there when the scenario (`load_inputs.load_profile`) or the definitions
(`load_profile`) have a profile, else `null`. All times are seconds from its start, all series
have one figure per entry of `times_s` and at most 288 entries. When steps are joined, rates are
averaged and everything else keeps its worst step.

| Field | Shape |
|---|---|
| `profile` | `kind`, `duration_s`, `step_s`, `repeats`, `mean`, `peak`, `peak_at_s` |
| `summary` | `requests`, `failed`, `error_rate`, `worst_p95_ms`, `worst_action`, `first_problem` (a sentence or `null`), `holds` |
| `events[]` | `label`, `at_s`, `lasts_s`, `addresses`, `capacity`, `slower`: bands to draw on a chart |
| `times_s` | Start of each point |
| `actions[]` | `action`, `external`, and series `offered_per_s`, `attempts_per_s`, `served_per_s`, `error_rate`, `mean_ms`, `p50_ms`, `p95_ms`, `p99_ms`, and where the action comes close to a limit `p95_low_ms`, `p95_high_ms` (else `null`); `routes[]` with `to`, `is_copy`, `attempts_per_s`, `error_rate` and `p95_ms` when the requests go to several groups |
| `limits[]` | `address`, `members`, `limit`, `label`, and series `use`, `lost`, and where they apply `credits` (share left) and `capacity`; the fullest first, those under 5% left out |
| `pools[]` | `address`, `members`, `scales_by`, series `serving`, `paid`, and where they apply `hosts`, `in_use`, `waiting`, `oldest_s`, `cold_share`, `busiest` (the work of the busiest instance over the average); `changes[]` as `[time, before, after, metric]` |
| `scaling[]` | One entry for each part that scales: `address`, `members`, `unit`, `by`, `usd_per_hour` (what one costs an hour), `phases[]` and `events[]`; see [below](#steps-of-scaling) |
| `findings[]` | `kind`, `severity` (`breaks`, `slows`, `costs`, `risk`), `at_s`, `lasts_s`, `address`, `members`, `limit`, `label`, `message`, `worst`, `unit`, `actions`, `caused_by` (index in this list), `fixes[]` |
| `fixes[]` | `do` (a sentence), `setting`, `value`, `instance_class`, `holds`, `then`, `usd_per_month` |
| `survival` | `steps[]` (as `fixes`; each one is needed), `holds`, `usd_per_month`; `null` when nothing breaks |
| `cost` | `starts_s` and `usd` per hour, `per_instance_hour` (what one instance costs an hour, by address), `total_usd`, `usd_per_month`, `steady_usd_per_month`, `extra_usd`, `average_instances` by address, `note` |
| `assumptions[]` | `id`, `what`, `value`, `unit`, `basis`, `note`, `url`, `read` |
| `gaps[]` | `[address, limit, reason]` for what could not be assessed |

The kinds of finding are `overloaded`, `throttled`, `full`, `credits_gone`, `surplus_credits`,
`at_most_instances`, `slow`, `errors`, `queue_age`, `too_many_connections`, `sharp_rise`; for scaling
`no_instances` (requests come while the group is at zero), `unseen_load` (it is over capacity and the metric of
its rules doesn't show it) and `flapping` (it keeps adding and removing though the load hardly changes).
For instances behind a balancer `uneven` (some instances have much more work than others) and `unnoticed` (requests go to instances that
are gone).

### Steps of scaling

A row of `phases` holds from its time until the next row:
`[at_s, low, high, ready, starting, draining, waiting, warm, failed]`. `low` and `high` are the fewest and
the most at that time, since a schedule can change them. `waiting` ones are wanted and have no place yet,
such as pods without a node. `draining` ones finish their requests and are paid for. Short
steps are joined in a long profile, so a part has at most 288 rows.

An entry of `events` is one change of the count that is wanted:

| Field | Meaning |
| --- | --- |
| `at_s`, `before`, `after` | When it is decided, and the count before and after |
| `reason` | `rule` (a metric), `plan` (the clock), `forecast`, `work` (the first after none), `idle` (none for a while), `room` (pods without a node), `load` (the platform follows it by itself), `interrupt` (the provider takes spot instances back), `failure` or `back` |
| `text` | The reason in words, such as `CPU 84% over 60%` |
| `metric`, `value`, `target` | What was read, and what it is compared with |
| `done_s` | When the last new one takes requests, or the last leaving one is gone; `null` when the load ends first |
| `at_most` | True when it now has the most it may have |
| `usd_per_hour` | What the change adds to an hour, negative for a saving; `null` where one has no price of its own |

What a platform changes in small amounts all the time (functions, tables, serverless databases) is told as rises
and falls, not as every step.

Amounts of money are strings, as in the estimate. `stackweight load --format json` writes
`latency`, `limits` and `timeline`; `stackweight evaluate --format json` writes everything.

## Every figure used

`documented` figures are written on the page linked. `derived` figures follow from one, as
noted. `assumed` figures are ours; `runtime` and `clients` in the definitions replace them. The
result lists the ones it used under `assumptions`.

<!-- facts: begin -->
| Fact | What it is | Value | Basis |
|---|---|---|---|
| `alb.check_fails` | Failed ones until a target is out | 2 checks | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html), read 2026-12-26 |
| `alb.check_joins` | Good ones until a target is back in | 5 checks | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html), read 2026-12-26 |
| `alb.check_new` | Good ones a new target needs | 1 check | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html), read 2026-12-26 |
| `alb.check_s` | Time between two health checks of a target | 30 s | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html), read 2026-12-26 |
| `alb.check_timeout_s` | Time a check waits for its answer | 5 s | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html), read 2026-12-26 |
| `alb.drain_s` | Time a target that leaves keeps its requests | 300 s | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html), read 2026-12-26 |
| `alb.growth_s` | Time an application load balancer takes to double what it carries | 300 s | [documented](https://aws.amazon.com/blogs/networking-and-content-delivery/using-load-balancer-capacity-unit-reservation-to-prepare-for-sharp-increases-in-traffic/), read 2026-12-25 |
| `alb.lcu_connections` | New connections in one LCU | 25 new connections/s | [documented](https://aws.amazon.com/elasticloadbalancing/pricing/), read 2026-12-25 |
| `alb.round_robin` | Application load balancer: requests go round, by each of its nodes, one per zone at least | 1 node per zone | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/how-elastic-load-balancing-works.html), read 2026-12-26 |
| `alloydb.memory_gib_per_vcpu` | Memory of AlloyDB for each vCPU | 8 GiB | [assumed](https://cloud.google.com/alloydb/pricing), read 2026-12-25. as its price list counts it |
| `apigateway.burst` | Size of the throttle's token bucket | 5000 requests | [documented](https://docs.aws.amazon.com/apigateway/latest/developerguide/limits.html), read 2026-12-25 |
| `apim.scale_s` | Time a new unit of API Management takes (15 minutes or longer) | 900 s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/api-management/api-management-howto-autoscale.md), read 2026-12-26 |
| `app.arrival_cv` | Spread of the gaps between requests | 1  | assumed. many independent clients give random (Poisson) arrivals |
| `app.service_cv` | Spread of CPU time and query time around their average | 1  | assumed. exponential times are the usual starting point; measure yours and set variability |
| `app.wait_cv` | Spread of the waits a definition gives (standard deviation over mean) | 0.5  | assumed. answers from a network service vary; 0 would make every percentile the average |
| `appengine.aim` | CPU and concurrency App Engine standard aims for when the code sets none | 0.6 share | assumed. that of Cloud Run; not checked on Google's page |
| `appengine.at_once` | Requests an App Engine standard instance takes at once when the code sets none | 10 requests | [assumed](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/app_engine_standard_app_version.html.markdown), read 2026-12-26. the provider's page says that it depends on the runtime; set max_concurrent_requests |
| `appengine.flex_cooldown_s` | Time a new App Engine flexible instance is left out of the sums | 120 s | [documented](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/app_engine_flexible_app_version.html.markdown), read 2026-12-26 |
| `appengine.flex_least` | Fewest instances of App Engine flexible that sets none | 2 instances | [documented](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/app_engine_flexible_app_version.html.markdown), read 2026-12-26 |
| `appengine.flex_most` | Most instances of App Engine flexible that sets none | 20 instances | [documented](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/app_engine_flexible_app_version.html.markdown), read 2026-12-26 |
| `appengine.standard_most` | Most instances of App Engine standard that sets none | 20 instances | [documented](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/app_engine_standard_app_version.html.markdown), read 2026-12-26 |
| `appgateway.drain_s` | Time an instance that leaves keeps its connections | 300 s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/application-gateway-autoscaling-zone-redundant.md), read 2026-12-26 |
| `appgateway.instance_bytes` | Traffic one instance of Application Gateway v2 carries (500 Mbps) | 6.25e+07 B/s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/understanding-pricing.md), read 2026-12-26 |
| `appgateway.max_instances` | Most instances of an Application Gateway v2 that sets none | 10 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/application-gateway-autoscaling-zone-redundant.md), read 2026-12-26 |
| `appgateway.reserved_units` | Capacity units that each instance set as the minimum reserves and costs | 10 capacity units | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/understanding-pricing.md), read 2026-12-26 |
| `appgateway.scale_at` | Use of its instances at which Application Gateway adds some | 80 % | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/application-gateway-autoscaling-zone-redundant.md), read 2026-12-26. the page says it adds them ahead of the load and gives no figure |
| `appgateway.scale_s` | Time a new instance of Application Gateway takes (three to five minutes) | 240 s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/application-gateway-autoscaling-zone-redundant.md), read 2026-12-26 |
| `appgateway.unit_bytes` | Traffic of one capacity unit of Application Gateway v2 (2.22 Mbps) | 277500 B/s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/application-gateway/understanding-pricing.md), read 2026-12-26 |
| `apprunner.max_concurrency` | Requests one App Runner instance takes at once, by default | 100 requests at once | [documented](https://docs.aws.amazon.com/apprunner/latest/api/API_CreateAutoScalingConfiguration.html), read 2026-12-26 |
| `apprunner.max_size` | Most instances of an App Runner service, by default | 25 instances | [documented](https://docs.aws.amazon.com/apprunner/latest/api/API_CreateAutoScalingConfiguration.html), read 2026-12-26 |
| `apprunner.min_size` | Instances App Runner keeps, by default | 1 instances | [documented](https://docs.aws.amazon.com/apprunner/latest/api/API_CreateAutoScalingConfiguration.html), read 2026-12-26 |
| `appservice.cpu_target` | CPU use at which automatic scaling of App Service adds instances | 0.7 share | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/app-service/manage-automatic-scaling.md), read 2026-12-26. the page says it adds some when requests slow down, and gives no figure |
| `appservice.instances_per_s` | How fast automatic scaling of App Service adds instances | 0.0166667 instances/s | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/app-service/manage-automatic-scaling.md), read 2026-12-26. the page says one every few seconds to a minute; the slowest is taken |
| `appservice.keeps_s` | Time until automatic scaling removes instances (five to ten minutes) | 600 s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/app-service/manage-automatic-scaling.md), read 2026-12-26 |
| `appservice.prewarmed` | Instances App Service keeps ready, and charges for, while a web app has load | 1 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/app-service/manage-automatic-scaling.md), read 2026-12-26 |
| `appservice.snat_ports` | Outbound ports an App Service instance starts with, per destination | 128 ports | [documented](https://learn.microsoft.com/en-us/azure/app-service/troubleshoot-intermittent-outbound-connection-errors), read 2026-12-25 |
| `appservice.snat_reclaim_s` | Time before the port of a closed connection can be used again | 240 s | [documented](https://learn.microsoft.com/en-us/azure/app-service/troubleshoot-intermittent-outbound-connection-errors), read 2026-12-25 |
| `asg.default_cooldown_s` | Warm-up of a new instance when the group sets none (its default cooldown) | 300 s | [documented](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html), read 2026-12-25 |
| `asg.detailed_metric_period_s` | How often EC2 publishes CPU use with detailed monitoring | 60 s | [documented](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html), read 2026-12-25 |
| `asg.metric_period_s` | How often EC2 publishes CPU use without detailed monitoring | 300 s | [documented](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html), read 2026-12-25 |
| `asg.notice_s` | Time until a group finds an instance gone without the checks of a balancer | 60 s | [assumed](https://docs.aws.amazon.com/autoscaling/ec2/userguide/health-checks-overview.html), read 2026-12-26. AWS looks from time to time and gives no figure; EC2 checks its machines every minute |
| `asg.schedule_buffer_s` | How long before its forecast predictive scaling starts instances | 300 s | [documented](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html), read 2026-12-26 |
| `asg.warm_running_ready_s` | Time a running instance of a warm pool takes to serve | 15 s | [assumed](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html), read 2026-12-26. AWS gives no figure; it only has to pass the checks of the load balancer |
| `asg.warm_stopped_ready_s` | Time a stopped instance of a warm pool takes to serve | 45 s | [assumed](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html), read 2026-12-26. AWS gives no figure; it starts again without its first setup; set ready_after |
| `aurora.doubling_s` | Time capacity takes to double under load | 147 s | [derived](https://aws.amazon.com/blogs/database/aurora-serverless-faster-performance-enhanced-scaling-and-still-scales-down-to-zero/), read 2026-12-25. AWS measured 22 minutes from 0.5 to 256 ACUs, which is nine doublings |
| `aurora.replica_ready_s` | Time a new database reader takes to serve | 600 s | [assumed](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/Aurora.Integrating.AutoScaling.html), read 2026-12-26. AWS gives no figure; the storage is shared, so nothing is copied; set ready_after |
| `aurora.step_acu` | Smallest change of capacity | 0.5 ACU | [documented](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora-serverless-v2.how-it-works.html), read 2026-12-25 |
| `aurora.vcpu_per_acu` | CPU that comes with one ACU (about 2 GiB of memory) | 0.25 vCPU | [assumed](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora-serverless-v2.how-it-works.html), read 2026-12-25. AWS says only 'corresponding CPU'; memory-optimised classes have 8 GiB per vCPU |
| `aws.alarm_points_in` | Periods under the target before capacity is removed | 15 periods | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/AutoScaling.html), read 2026-12-25. stated for DynamoDB; EC2 and ECS document only that they scale in more gradually |
| `aws.alarm_points_out` | Periods above the target before target tracking adds capacity | 3 periods | [derived](https://aws.amazon.com/about-aws/whats-new/2026/06/amazon-ecs-faster-autoscaling/), read 2026-12-25. AWS measured 363 s from a load step to the scale-out at one-minute metrics and 86 s at 20-second metrics; three periods plus the time to publish them fits both |
| `aws.metric_delay_s` | Time before a one-minute metric can be read | 120 s | [derived](https://aws.amazon.com/about-aws/whats-new/2026/06/amazon-ecs-faster-autoscaling/), read 2026-12-25. 363 s less three one-minute periods and the minute in progress |
| `aws.scale_in_ratio` | How far under the target the metric must be before capacity is removed | 0.9 x target | [assumed](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html), read 2026-12-25. AWS says it waits until removing capacity would not cause swings, without a figure |
| `azure.autoscale_run_s` | How often autoscale rules run (30 to 60 seconds, by resource type) | 60 s | [documented](https://learn.microsoft.com/en-us/azure/azure-monitor/autoscale/autoscale-understanding-settings), read 2026-12-25 |
| `azure.autoscale_window_s` | Shortest window a rule can average over | 300 s | [documented](https://learn.microsoft.com/en-us/azure/templates/microsoft.insights/autoscalesettings), read 2026-12-25 |
| `azure.cooldown_s` | Wait after a scale action when a rule gives none | 300 s | [assumed](https://learn.microsoft.com/en-us/azure/azure-monitor/autoscale/autoscale-understanding-settings), read 2026-12-25. the page's example uses five minutes |
| `azure.gateway_check_fails` | Failed ones until a server is out | 3 probes | [documented](https://learn.microsoft.com/azure/application-gateway/application-gateway-probe-overview), read 2026-12-26 |
| `azure.gateway_check_s` | Time between two probes, and for each | 30 s | [documented](https://learn.microsoft.com/azure/application-gateway/application-gateway-probe-overview), read 2026-12-26 |
| `azure.gateway_drain_s` | Time a server that leaves keeps its connections | 30 s | [documented](https://learn.microsoft.com/azure/application-gateway/configuration-http-settings), read 2026-12-26 |
| `azure.gateway_round_robin` | Application Gateway: servers get their turn | 1 turn each | [documented](https://learn.microsoft.com/training/modules/intro-to-azure-application-gateway/3-how-azure-application-gateway-works), read 2026-12-26 |
| `azure.lb_check_fails` | Failed ones until an instance is out | 2 probes | [assumed](https://learn.microsoft.com/azure/load-balancer/load-balancer-custom-probe-overview), read 2026-12-25. the default of the azurerm provider |
| `azure.lb_check_s` | Time between two probes, when code sets none | 15 s | [documented](https://learn.microsoft.com/azure/load-balancer/load-balancer-custom-probe-overview), read 2026-12-26 |
| `azure.lb_hash` | Azure Load Balancer: a hash of the connection picks | 5 fields | [documented](https://learn.microsoft.com/azure/load-balancer/distribution-mode-concepts), read 2026-12-26 |
| `azure.metric_delay_s` | Time before autoscale sees a one-minute metric | 60 s | assumed. Microsoft gives no figure; the minute has to be over and written down |
| `azure.vm_ready_s` | Time a new scale set instance takes to serve | 180 s | assumed. not published; set ready_after for your image |
| `azuresql.doubling_s` | Time a serverless Azure SQL database takes to double its vCores | 1 s | assumed. it may use up to its most vCores at any moment; not checked on Microsoft's page |
| `azuresql.min_vcores` | Fewest vCores of a serverless database that sets none | 0.5 vCores | assumed. not checked on Microsoft's page; set min_capacity |
| `azuresql.pause_s` | Time without work until a serverless database pauses, when the code sets none | 3600 s | assumed. not checked on Microsoft's page; set auto_pause_delay_in_minutes |
| `beanstalk.cooldown_s` | Default cooldown of an Elastic Beanstalk environment | 360 s | [documented](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/command-options-general.html), read 2026-12-26 |
| `cache.popularity` | How unevenly the keys of a cache are asked for (Zipf's law) | 0.8 exponent | assumed. Breslau and others (1999) found 0.64 to 0.83 in the requests of six web proxies; set cold_cache.popularity for yours |
| `clb.check_joins` | Good ones until an instance is back | 10 checks | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/classic/elb-healthchecks.html), read 2026-12-26 |
| `clb.least_requests` | Classic load balancer: HTTP requests go to the instance with fewest, connections go round | 1 instance | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/how-elastic-load-balancing-works.html), read 2026-12-26 |
| `client.session_s` | Time a client keeps coming, when it stays with one instance | 600 s | assumed. depends on the application; set sticky under balancing |
| `client.timeout_s` | How long a client waits when clients.timeout is unset | 60 s | [assumed](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html), read 2026-12-25. the idle timeout of an application load balancer |
| `cluster_autoscaler.after_add_s` | How long after nodes were added none is removed | 600 s | [documented](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md), read 2026-12-26 |
| `cluster_autoscaler.scan_s` | How often it looks for pods without a node | 10 s | [documented](https://docs.aws.amazon.com/eks/latest/best-practices/cas.html), read 2026-12-25 |
| `cluster_autoscaler.threshold` | Only nodes whose pods ask for less than this are removed | 50 % | [documented](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md), read 2026-12-26. of the CPU or the memory, whichever is more |
| `cluster_autoscaler.unneeded_s` | How long a node must be unneeded before it is removed | 600 s | [documented](https://learn.microsoft.com/en-us/azure/aks/cluster-autoscaler), read 2026-12-25 |
| `container.cpu_period_ms` | Time in which a container may use its CPU limit before it is paused | 100 ms | [documented](https://docs.kernel.org/6.16/scheduler/sched-bwc.html), read 2026-12-25. the Linux kernel's default period |
| `container.machine_vcpus` | CPUs of the machine under a container with a CPU limit | 4 vCPUs | assumed. small machines for containers have 2 to 8; twice the limit when that is more |
| `containerapps.max_replicas` | Most replicas of a container app that sets none | 10 replicas | [documented](https://learn.microsoft.com/en-us/azure/container-apps/scale-app), read 2026-12-26 |
| `containerapps.requests` | What one replica takes when an app has no scale rule | 10 requests/s | [documented](https://learn.microsoft.com/en-us/azure/container-apps/scale-app), read 2026-12-26. called concurrent requests; the page counts them as those of 15 seconds over 15 |
| `cosmos.autoscale_least` | What an autoscale container of Cosmos DB keeps of its maximum when it is idle | 0.1 share | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/healthcare-apis/azure-api-for-fhir/autoscale-azure-api-fhir.md), read 2026-12-26 |
| `cosmos.read_ru_100kb` | Request units to read an item of 100 KB | 10 RU | [documented](https://learn.microsoft.com/en-us/azure/cosmos-db/key-value-store-cost), read 2026-12-25. without indexing, at session consistency or weaker |
| `cosmos.read_ru_1kb` | Request units to read an item of 1 KB | 1 RU | [documented](https://learn.microsoft.com/en-us/azure/cosmos-db/key-value-store-cost), read 2026-12-25. without indexing, at session consistency or weaker |
| `cosmos.write_ru_100kb` | Request units to write an item of 100 KB | 50 RU | [documented](https://learn.microsoft.com/en-us/azure/cosmos-db/key-value-store-cost), read 2026-12-25. without indexing, at session consistency or weaker |
| `cosmos.write_ru_1kb` | Request units to write an item of 1 KB | 5 RU | [documented](https://learn.microsoft.com/en-us/azure/cosmos-db/key-value-store-cost), read 2026-12-25. without indexing, at session consistency or weaker |
| `dynamodb.burst_s` | Unused provisioned capacity kept for bursts | 300 s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/burst-adaptive-capacity.html), read 2026-12-25 |
| `dynamodb.decreases` | Times a table can be made smaller at once; one more comes each hour | 4 changes | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ServiceQuotas.html), read 2026-12-26 |
| `dynamodb.on_demand_growth` | How far over its last peak an on-demand table can go at once | 2 x previous peak | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/on-demand-capacity-mode.html), read 2026-12-25 |
| `dynamodb.on_demand_reads` | First throughput of an on-demand table | 12000 reads/s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/on-demand-capacity-mode.html), read 2026-12-25 |
| `dynamodb.on_demand_window_s` | Time before a new peak counts as the previous one | 1800 s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/on-demand-capacity-mode.html), read 2026-12-25 |
| `dynamodb.on_demand_writes` | First throughput of an on-demand table | 4000 writes/s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/on-demand-capacity-mode.html), read 2026-12-25 |
| `dynamodb.partition_reads` | Most reads one partition serves | 3000 units/s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/burst-adaptive-capacity.html), read 2026-12-25 |
| `dynamodb.partition_writes` | Most writes one partition serves | 1000 units/s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/burst-adaptive-capacity.html), read 2026-12-25 |
| `dynamodb.scale_apply_s` | Time a capacity change takes to apply | 180 s | [derived](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/AutoScaling.html), read 2026-12-25. the page says several minutes |
| `dynamodb.scale_in_points` | How far the use must be under the target before provisioned capacity is lowered | 20 points | [documented](https://aws.amazon.com/premiumsupport/knowledge-center/dynamodb-auto-scaling/), read 2026-12-26. a target of 70% removes units under 50% |
| `dynamodb.scale_out_periods` | Minutes above the target before provisioned capacity is raised | 2 minutes | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/AutoScaling.html), read 2026-12-25 |
| `dynamodb.table_quota` | Default quota per table, reads or writes | 40000 units/s | [documented](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ServiceQuotas.html), read 2026-12-25 |
| `ebs.instance_burst_s` | How long a smaller instance sustains its maximum disk bandwidth, once a day | 1800 s | [documented](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ebs-optimized.html), read 2026-12-25 |
| `ec2.instance_ready_s` | Time a new instance takes to serve requests | 120 s | [derived](https://docs.aws.amazon.com/eks/latest/best-practices/cas.html), read 2026-12-25. the page's own example of a node launch; set ready_after for your image |
| `ec2.network_burst_s` | How long an instance keeps its burst bandwidth | 300 s | [derived](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-network-bandwidth.html), read 2026-12-25. the page says 5 to 60 minutes depending on the size; the shortest is used |
| `ecs.cooldown_s` | Default cooldown of an ECS service's policies | 300 s | [documented](https://docs.aws.amazon.com/autoscaling/application/userguide/target-tracking-scaling-policy-overview.html), read 2026-12-25 |
| `ecs.managed_in_s` | Time with fewer machines needed before a capacity provider removes some | 900 s | [documented](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/managed-scaling-behavior.html), read 2026-12-26 |
| `ecs.managed_period_s` | Time between two looks of a capacity provider at the machines its tasks need | 60 s | [documented](https://aws.amazon.com/blogs/containers/deep-dive-on-amazon-ecs-cluster-auto-scaling/), read 2026-12-26. the page gives one figure a minute; one of them over the target is taken to be enough |
| `ecs.managed_warm_up_s` | Time after a new machine before a capacity provider adds more, by default | 300 s | [documented](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/managed-scaling-behavior.html), read 2026-12-26 |
| `ecs.registered_memory` | Memory of a Linux instance that tasks may have | 0.975 share | [derived](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/memory-management.html), read 2026-12-25. the page's own example: 7,985 MiB of the 8,192 of an m4.large |
| `ecs.task_ready_s` | Time a new ECS task takes to run | 23 s | [derived](https://aws.amazon.com/about-aws/whats-new/2026/06/amazon-ecs-faster-autoscaling/), read 2026-12-25. 386 s in all less 363 s to trigger, in the test AWS published; a large image or a slow health check takes longer |
| `efs.baseline_mib_per_tib` | Bursting mode's baseline (at least 1 MiB/s) | 50 MiB/s per TiB | [documented](https://docs.aws.amazon.com/efs/latest/ug/performance.html), read 2026-12-25 |
| `efs.burst_mib_per_tib` | Bursting mode's burst (at least 100 MiB/s) | 100 MiB/s per TiB | [documented](https://docs.aws.amazon.com/efs/latest/ug/performance.html), read 2026-12-25 |
| `efs.credits_tib` | Most burst credits of a file system under 1 TiB | 2.1 TiB | [documented](https://docs.aws.amazon.com/efs/latest/ug/performance.html), read 2026-12-25 |
| `elasticache.cooldown_s` | Default cooldown of an ElastiCache cluster's policies | 600 s | [documented](https://docs.aws.amazon.com/autoscaling/application/userguide/target-tracking-scaling-policy-overview.html), read 2026-12-26 |
| `elasticache.least_out` | Shards added at the least, as a share of those there | 0.2 share | [documented](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/AutoScaling-Scaling-Policies-Target.html), read 2026-12-26 |
| `elasticache.scale_in_ratio` | How far under the target the metric must be before shards are removed | 0.75 x target | [documented](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/AutoScaling-Scaling-Policies-Target.html), read 2026-12-26 |
| `elasticache.shard_ready_s` | Time until a new shard has its share of the keys | 900 s | [assumed](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/AutoScaling.html), read 2026-12-26. AWS gives no figure, only that it may take noticeable time; it depends on what the cluster stores; set ready_after |
| `eventhubs.inflate_at` | Use of the throughput units at which auto-inflate adds some | 90 % | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/event-hubs/event-hubs-auto-inflate.md), read 2026-12-26. the page says it adds units before requests are refused, and not at what use |
| `eventhubs.inflate_s` | Time until throughput units that auto-inflate adds count | 60 s | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/event-hubs/event-hubs-auto-inflate.md), read 2026-12-26. not published |
| `functions.cpu_target` | CPU use at which Azure Functions runs more instances | 0.7 share | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/event-driven-scaling.md), read 2026-12-26. it goes by requests in progress, and a busy CPU makes these pile up; no figure is given |
| `functions.flex_instances` | Most instances of a Flex Consumption app that sets no limit | 100 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/event-driven-scaling.md), read 2026-12-26 |
| `functions.http_instances_per_s` | How fast Azure Functions adds instances for HTTP triggers | 1 instances/s | [documented](https://learn.microsoft.com/en-us/azure/azure-functions/event-driven-scaling), read 2026-12-25 |
| `functions.linux_instances` | Most instances of a function app on a Consumption plan with Linux | 100 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-scale.md), read 2026-12-26 |
| `functions.premium_linux` | Most instances of an Elastic Premium plan with Linux that sets no limit | 20 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-scale.md), read 2026-12-26. 20 to 100, by region |
| `functions.premium_windows` | Most instances of an Elastic Premium plan with Windows that sets no limit | 100 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-scale.md), read 2026-12-26 |
| `functions.prewarmed` | Instances an Elastic Premium plan keeps ready, and charges for, while there is load | 1 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-premium-plan.md), read 2026-12-26 |
| `functions.windows_instances` | Most instances of a function app on a Consumption plan with Windows | 200 instances | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-scale.md), read 2026-12-26 |
| `gcf1.max_instances` | Most instances of a 1st gen function that sets none | 3000 instances | assumed. not checked on Google's page; set max_instances |
| `gcp.check_count` | Checks in a row until a backend is out, or in | 2 checks | [documented](https://docs.cloud.google.com/load-balancing/docs/health-check-concepts), read 2026-12-26 |
| `gcp.check_s` | Time between two health checks, and for each | 5 s | [documented](https://docs.cloud.google.com/load-balancing/docs/health-check-concepts), read 2026-12-26 |
| `gcp.front_ends` | Google front ends that hand out the requests of one backend service | 8 nodes | assumed. Google doesn't say how many serve one load balancer; with several, turns are less even |
| `gcp.round_robin` | Backend service: round robin unless another policy is set | 1 turn each | [documented](https://docs.cloud.google.com/compute/docs/reference/v1/backendServices), read 2026-12-26 |
| `google.nodes_ready_s` | Time a new node of Spanner, Bigtable, a read pool or a deployed index takes to serve | 60 s | assumed. not checked on Google's pages; set ready_after |
| `google.nodes_window_s` | Spanner, Bigtable and Vertex AI keep enough nodes for the peak of this window | 600 s | assumed. that of managed instance groups; not checked on Google's pages |
| `google.read_pool_cooldown_s` | Wait after a change of a Cloud SQL read pool when the code sets none | 600 s | assumed. not checked on Google's page; set the two cooldowns |
| `gp2.burst_iops` | What a gp2 volume under 1 TiB bursts to | 3000 IOPS | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html), read 2026-12-25 |
| `gp2.credits` | Most credits a gp2 volume holds | 5.4e+06 I/O credits | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html), read 2026-12-25 |
| `gp2.iops_per_gib` | Baseline of a gp2 volume (at least 100) | 3 IOPS/GiB | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html), read 2026-12-25 |
| `gp3.iops` | Included with a gp3 volume; it never bursts | 3000 IOPS | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html), read 2026-12-25 |
| `gp3.throughput_mib` | Included with a gp3 volume | 125 MiB/s | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html), read 2026-12-25 |
| `hpa.metric_delay_s` | Age of the CPU figure it reads | 15 s | [derived](https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md#how-often-metrics-are-scraped), read 2026-12-25. metrics-server asks every 15 seconds for what the kubelet works out every 10 to 20 (defaultHousekeepingInterval, and as much again by chance); on average half of each has passed |
| `hpa.metric_window_s` | Time a new pod has to be ready before its CPU counts: one window of the metric | 15 s | [documented](https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md#how-often-metrics-are-scraped), read 2026-12-26. the controller leaves out figures from before one window after the pod became ready |
| `hpa.period_s` | How often a HorizontalPodAutoscaler looks at its metric | 15 s | [documented](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25 |
| `hpa.pod_metric_delay_s` | Age of a figure that the pods count themselves, such as requests a second | 7.5 s | [assumed](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25. an adapter that asks the pods every 15 seconds is assumed; on average half has passed, and the kubelet has no part in it |
| `hpa.scale_down_window_s` | It scales down to the highest count of this window | 300 s | [documented](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25 |
| `hpa.scale_up_percent` | Or the share of the running pods, whichever is more | 100 % | [documented](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25 |
| `hpa.scale_up_pods` | Pods it may add every 15 seconds | 4 pods | [documented](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25 |
| `hpa.tolerance` | Difference from the target it ignores | 0.1 share | [documented](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), read 2026-12-25 |
| `ingress.replicas` | Pods of the ingress controller | 2 pods | assumed. the stack's code doesn't show them; set balancers under balancing |
| `ingress_nginx.round_robin` | ingress-nginx: round robin unless set to ewma | 1 turn each | [documented](https://github.com/kubernetes/ingress-nginx/blob/main/docs/user-guide/nginx-configuration/configmap.md), read 2026-12-26 |
| `karpenter.batch_s` | How long Karpenter waits for more pods before it starts nodes | 1 s | [documented](https://github.com/kubernetes-sigs/karpenter/blob/main/pkg/operator/options/options.go), read 2026-12-26 |
| `karpenter.check_s` | How long it checks that a node isn't needed, after consolidateAfter | 15 s | [documented](https://github.com/kubernetes-sigs/karpenter/blob/main/pkg/controllers/disruption/consolidation.go), read 2026-12-26 |
| `keda.cooldown_s` | Time without work before the last pod goes | 300 s | [documented](https://github.com/kedacore/keda-docs/blob/main/content/docs/2.18/reference/scaledobject-spec.md), read 2026-12-26 |
| `keda.http_stream_s` | How often KEDA's HTTP add-on tells KEDA whether requests wait | 0.2 s | [documented](https://github.com/kedacore/http-add-on/blob/main/scaler/config.go), read 2026-12-26 |
| `keda.poll_s` | How often KEDA looks at a trigger while there are no pods | 30 s | [documented](https://github.com/kedacore/keda-docs/blob/main/content/docs/2.18/reference/scaledobject-spec.md), read 2026-12-26 |
| `keyspaces.on_demand_growth` | How far over its last peak an on-demand Keyspaces table can go at once | 2 x previous peak | [documented](https://docs.aws.amazon.com/keyspaces/latest/devguide/ReadWriteCapacityMode.OnDemand.html), read 2026-12-26 |
| `keyspaces.on_demand_reads` | First throughput of an on-demand Keyspaces table | 12000 reads/s | [documented](https://docs.aws.amazon.com/keyspaces/latest/devguide/ReadWriteCapacityMode.OnDemand.html), read 2026-12-26 |
| `keyspaces.on_demand_window_s` | Time before a new peak of a Keyspaces table counts as the previous one | 1800 s | [documented](https://docs.aws.amazon.com/keyspaces/latest/devguide/ReadWriteCapacityMode.OnDemand.html), read 2026-12-26 |
| `keyspaces.on_demand_writes` | First throughput of an on-demand Keyspaces table | 4000 writes/s | [documented](https://docs.aws.amazon.com/keyspaces/latest/devguide/ReadWriteCapacityMode.OnDemand.html), read 2026-12-26 |
| `keyspaces.table_quota` | Default quota per Keyspaces table, reads or writes | 40000 units/s | [documented](https://docs.aws.amazon.com/keyspaces/latest/devguide/quotas.html), read 2026-12-26 |
| `kinesis.on_demand_first` | Writes a new stream on demand takes | 4 MB/s | [documented](https://docs.aws.amazon.com/streams/latest/dev/service-sizes-and-limits.html), read 2026-12-26 |
| `kinesis.on_demand_growth` | A stream on demand takes this many times its highest load of 30 days | 2 x peak | [documented](https://docs.aws.amazon.com/streams/latest/dev/how-do-i-size-a-stream.html), read 2026-12-26 |
| `kinesis.on_demand_quota` | Most writes to a stream on demand in most regions | 200 MB/s | [documented](https://docs.aws.amazon.com/streams/latest/dev/service-sizes-and-limits.html), read 2026-12-26 |
| `kinesis.on_demand_quota_large` | The same in N. Virginia, Oregon and Ireland | 10000 MB/s | [documented](https://docs.aws.amazon.com/streams/latest/dev/service-sizes-and-limits.html), read 2026-12-26 |
| `kinesis.on_demand_window_s` | Time until a new highest load counts: the load may double within it | 900 s | [documented](https://docs.aws.amazon.com/streams/latest/dev/how-do-i-size-a-stream.html), read 2026-12-26 |
| `kinesis.shard_records` | Records a shard takes beside its 1 MB/s; small records reach this first | 1000 records/s per MB/s | [documented](https://docs.aws.amazon.com/streams/latest/dev/service-sizes-and-limits.html), read 2026-12-26. given for one shard; a stream on demand is made of the same shards |
| `knative.panic_window_s` | The same in a burst: when these ask for twice the pods there are | 6 s | [documented](https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml), read 2026-12-26 |
| `knative.target` | Share of its target or of containerConcurrency that a pod gets on average | 70 % | [documented](https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml), read 2026-12-26 |
| `knative.tick_s` | How often Knative's autoscaler decides | 2 s | [documented](https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml), read 2026-12-26 |
| `knative.window_s` | The time whose average it goes by | 60 s | [documented](https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml), read 2026-12-26 |
| `kube_proxy.affinity_s` | Time a client stays with ClientIP affinity | 10800 s | [assumed](https://kubernetes.io/docs/reference/networking/virtual-ips/), read 2026-12-25. the default of the Service API |
| `kube_proxy.random` | A Service picks a pod at random for each connection | 1 pod | [documented](https://kubernetes.io/docs/reference/networking/virtual-ips/), read 2026-12-26 |
| `lambda.account_concurrency` | Function runs at once in an account and region, by default | 1000 requests at once | [documented](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html), read 2026-12-25 |
| `lambda.cold_share` | Requests that start a new environment while the load is steady | 0.005 share | [assumed](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtime-environment.html), read 2026-12-25. the page says cold starts are typically under 1% of invocations; half of that is assumed |
| `lambda.cold_start_ms` | Time a new environment takes to start | 500 ms | [assumed](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtime-environment.html), read 2026-12-25. the page gives a range, under 100 ms to over 1 second; set cold_start for your runtime and package size |
| `lambda.pollers_add_per_min` | How fast provisioned mode adds runs at once | 1000 runs per minute | [documented](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html), read 2026-12-26 |
| `lambda.pollers_max` | Event pollers of provisioned mode at the most, by default | 200 pollers | [documented](https://docs.aws.amazon.com/lambda/latest/api/API_ProvisionedPollerConfig.html), read 2026-12-26 |
| `lambda.pollers_min` | Event pollers of provisioned mode at the least, by default | 2 pollers | [documented](https://docs.aws.amazon.com/lambda/latest/api/API_ProvisionedPollerConfig.html), read 2026-12-26 |
| `lambda.provisioned_per_min` | How fast provisioned concurrency is prepared; none of it serves before all of it is there | 6000 environments per minute | [documented](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html), read 2026-12-26 |
| `lambda.provisioned_ready_s` | Time before Lambda starts to prepare provisioned concurrency | 90 s | [derived](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html), read 2026-12-25. the page says a minute or two; the middle of it |
| `lambda.rps_per_concurrency` | Requests a second allowed per unit of concurrency | 10 requests/s per unit | [documented](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html), read 2026-12-25 |
| `lambda.runs_per_poller` | Runs at once that one event poller of provisioned mode handles | 10 runs at once | [documented](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html), read 2026-12-26 |
| `lambda.scale_per_10s` | How fast one function can add environments | 1000 environments per 10 s | [documented](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html), read 2026-12-25 |
| `lambda.sqs_add_per_min` | How fast a queue's readers grow | 300 runs per minute | [documented](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html), read 2026-12-25 |
| `lambda.sqs_max` | Most runs at once for one queue | 1250 runs at once | [documented](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html), read 2026-12-25 |
| `lambda.sqs_start` | Runs at once when a queue starts to be read | 5 runs at once | [documented](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html), read 2026-12-25 |
| `mesh.two_choices` | A mesh's proxy looks at two pods and takes the better one | 2 pods | assumed. Envoy's least request policy, Istio's default, picks the best of two; Linkerd's EWMA too |
| `mig.crowded_growth` | Instances it adds at most, of those whose CPU it knows, when they are close to full | 50 % | [documented](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25 |
| `mig.crowded_percent` | CPU use that it takes to be close to full | 95 % | [assumed](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25. Google says close to 100% and gives no figure |
| `mig.delay_s` | Age of the figures it reads, of one minute each | 30 s | [assumed](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25. Google gives no time; half way between none and another minute |
| `mig.initialization_s` | Time a new instance is left out of the autoscaler's sums | 60 s | [documented](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25 |
| `mig.instance_ready_s` | Time a new instance takes to serve requests | 60 s | [assumed](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25. the default initialization period is used; set ready_after for your image |
| `mig.max_utilization` | CPU use a backend service calls full when it sets no max_utilization | 0.8 share | assumed. the default of the Terraform provider |
| `mig.stabilization_s` | It keeps enough instances for the peak of this window | 600 s | [documented](https://docs.cloud.google.com/compute/docs/autoscaler/scaling-cpu), read 2026-12-25 |
| `nat.connections_per_destination` | Connections at once to one destination, per address of a NAT gateway | 55000 connections | [documented](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html), read 2026-12-25 |
| `nlb.zone_only` | Network load balancer: a node hands connections only to its own zone, by a hash | 1 zone | [documented](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/how-elastic-load-balancing-works.html), read 2026-12-26 |
| `pod.grace_s` | Time a pod gets to end its requests | 30 s | [documented](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/), read 2026-12-26 |
| `pod.probe_s` | Time between two readiness probes | 10 s | [documented](https://kubernetes.io/docs/concepts/workloads/pods/probes/), read 2026-12-26 |
| `pod.ready_s` | Time a new pod takes to be ready on a node with room | 30 s | assumed. depends on the image and the readiness probe; set ready_after |
| `profile.timezone` | The time zone of a load profile that names none | 0 hours from UTC | assumed. Some of the scaling goes by the clock of a time zone. Set timezone in load_profile when the load follows people elsewhere. |
| `run.cold_start_ms` | Time a new Cloud Run instance takes to start | 2000 ms | assumed. not published; it depends on the image; set cold_start |
| `run.idle_s` | How long an idle instance may be kept | 900 s | [documented](https://docs.cloud.google.com/run/docs/about-instance-autoscaling), read 2026-12-25 |
| `run.max_instances` | Default most instances per project and region | 100 instances | [documented](https://docs.cloud.google.com/run/quotas), read 2026-12-25 |
| `run.target` | CPU and concurrency Cloud Run aims for per instance | 0.6 share | [documented](https://docs.cloud.google.com/run/docs/about-instance-autoscaling), read 2026-12-25 |
| `sagemaker.instance_ready_s` | Time a new instance of a model endpoint takes to serve | 300 s | [assumed](https://docs.aws.amazon.com/sagemaker/latest/dg/endpoint-auto-scaling-policy.html), read 2026-12-26. AWS gives no figure; a large model or container takes longer; set ready_after |
| `sc1.baseline_mib_per_tib` | Baseline of an sc1 volume | 12 MiB/s per TiB | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/hdd-vols.html), read 2026-12-25 |
| `sc1.burst_mib_per_tib` | Burst of an sc1 volume (250 at most) | 80 MiB/s per TiB | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/hdd-vols.html), read 2026-12-25 |
| `serverless_database.doubling_s` | Time capacity of DocumentDB and Neptune Serverless takes to double under load | 147 s | [assumed](https://docs.aws.amazon.com/documentdb/latest/devguide/docdb-serverless-how-it-works.html), read 2026-12-26. AWS gives no figure, only that larger instances grow in larger steps, as Aurora's do; Aurora's measured figure is used |
| `servicebus.scale_s` | Time a new messaging unit of Service Bus takes | 60 s | [assumed](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/service-bus-messaging/automate-update-messaging-units.md), read 2026-12-26. not published |
| `signalr.connections` | Clients connected to a unit of SignalR or Web PubSub, Standard or Premium | 1000 connections | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/includes/signalr-service-limits.md), read 2026-12-26 |
| `signalr.connections_free` | Clients connected to SignalR or Web PubSub of the Free tier | 20 connections | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/includes/signalr-service-limits.md), read 2026-12-26 |
| `signalr.scale_s` | Time until autoscale of SignalR or Web PubSub takes effect (3 to 5 minutes) | 240 s | [documented](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-signalr/signalr-howto-scale-autoscale.md), read 2026-12-26 |
| `st1.baseline_mib_per_tib` | Baseline of an st1 volume | 40 MiB/s per TiB | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/hdd-vols.html), read 2026-12-25 |
| `st1.burst_mib_per_tib` | Burst of an st1 volume (500 at most) | 250 MiB/s per TiB | [documented](https://docs.aws.amazon.com/ebs/latest/userguide/hdd-vols.html), read 2026-12-25 |
| `vertex.cpu_target` | CPU use at which Vertex AI adds replicas, unless the code has a target | 60 percent | [documented](https://github.com/googleapis/googleapis/blob/master/google/cloud/aiplatform/v1/machine_resources.proto), read 2026-12-26 |
<!-- facts: end -->
