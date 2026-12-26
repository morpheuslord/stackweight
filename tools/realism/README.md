# Measuring a real system

This runs a small real application under CPU limits, measures it, describes the same system to
Stackweight and compares the two. It is not part of the tests or of CI: it needs Docker, a few
hours and a machine that does nothing else.

## What runs

- `app.py`: an API on Starlette and uvicorn. Its endpoints do CPU work, a heavy query, a slow query
  that only waits, a page with a bit of everything, a read that asks the cache first, and a job for
  a queue.
- `worker.py`: takes jobs from the queue, one at a time. In one system more of these containers are
  started while jobs pile up, as an autoscaler would do.
- PostgreSQL (`postgres:19-alpine`) and Redis (`redis:8-alpine`), the images the tests use. The API
  runs in `python:3.13-slim` with this repository's own environment mounted read-only, so the
  package versions are those of `uv.lock`.
- `loadgen.py`: an open-loop load generator. Requests start at random moments at the given rate,
  whatever the server does, and their time counts from the moment they were due.
- `quiet.py`: tells whether the machine is quiet enough.

The API and the database have a CPU limit (`--cpus`) and a core of their own. The cache and
the workers, which mostly wait, share one. It needs four cores and Linux, because it calls the API
on its container address.

## Run it

```sh
cd tools/realism
uv run python run.py --json results.json
```

| Option | Meaning |
| --- | --- |
| `--seconds 30` | Length of one run at half load, without its warm-up. Fuller systems are played for longer, up to five minutes, because their queues change more slowly, and so are those that query their database rarely |
| `--warm 5` | Seconds at the start of each run that do not count |
| `--repeats 5` | Runs per figure; the median counts, and how far they are apart is shown with it |
| `--retries 3` | Disturbed runs that are thrown away and played again, for each figure |
| `--anyway` | Measure on a busy machine as well, to try the tool out |
| `--only page` | Only the cases with this in their endpoint or name |
| `--shares 0.5 0.8` | The loads to play, as a share of the predicted capacity |
| `--json FILE` | Also write everything that was measured |

Plan two and a half hours for everything. It prints three tables in Markdown: where each system is
full, its response times on the way there, and what a burst does. Runs that something disturbed are
listed below them.

To check quickly that it works, not to measure:

```sh
uv run python run.py --anyway --seconds 5 --warm 1 --repeats 1 --retries 0 --shares 0.5
```

## A quiet machine

Before anything else the tool watches the machine for three seconds, and it stops when other
programs use more than 0.15 CPUs or the hypervisor takes CPU time away. The same is watched during
every run, together with how late the load generator started its requests. A run that was disturbed
does not count and is played again.

Virtual machines also change their speed from one minute to the next, by a third and more. So the
CPU time that a request costs is measured in every run, from outside the containers, and each run
is compared with a prediction for its own costs.

Within a run they drop to half their speed for a second or two, many times in a minute. A database
that is 65% full on average is over its limit meanwhile. `probe.py` therefore times a small piece of
work on the CPU of the API and of the database all along, which takes 2% of each. The prediction is
for machines that are slow at those moments. The results also have the prediction for one steady
speed (`steady_`), which is what the app shows.

## How it compares

1. A run at 30 requests a second measures what one request costs: the CPU time of each container
   from its control group, less what it uses with nothing to do, and the rest of the response
   time. That is what the median has on top of the CPU time and of the queues at that rate, which
   half fill a database that needs 15 ms for a query.
2. Those three figures, the CPU limits and the pool size go into a definition file, as anyone
   would write it (`definition()` in `run.py`). Nothing else about the system is given.
3. Stackweight predicts the first limit, the requests a second at which it is full, the response
   times at each load and what the burst does.
4. For the cache, the share of requests that found nothing is read off the application at each load,
   as its owner would read it off the metrics. For workers that are added, the time a new one takes
   to start is measured once and given.
   The application fills its cache before it takes requests, so that this share is the one of a
   cache in use. What the cache answers never waits for the database: with too much load more is
   answered than the database allows for. So where this system is full is counted by the queries
   that the database finishes.
5. The same loads are played against the containers. A short run sends a few percent more or less
   than it was asked to, so response times are predicted for what was sent.

Every run that counted is in the JSON under `runs`. A median hides which one was odd.

`generator_late` in the JSON is how late the generator started its requests at the 99th
percentile. When it is more than a few milliseconds, the machine was too busy to measure on.

Containers and networks are named `swr-` and a random part, and are removed at the end.

## Real balancers

`balancers.py` puts HAProxy (`haproxy:3.2-alpine`) and NGINX (`nginx:1.29-alpine`), both pinned by
their digest, in front of three servers with a core each. It measures how they hand out requests: in
turn, to the one with the fewest, to the better of two, at random and by weights. In other cases the
third server joins and leaves while load comes, warms up with a slow start, or dies and is found by
the health checks.

```sh
cd tools/realism
PYTHONPATH=../../packages/core/tests uv run python balancers.py --repeats 4 --raw balancers.json
PYTHONPATH=../../packages/core/tests uv run python balancers.py --judge balancers.json
```

The first command only measures and keeps every request, the second needs no Docker and puts three
columns beside each other: what was measured, what the simulator of the test matrix says
(`support/fleet.py`), so that the matrix is judged by something real, and what Stackweight says.
Without `--raw` both are done at once. The whole campaign takes about 50 minutes on a quiet machine.
`--only dies` picks cases by their name, `--use 0.9` plays another load, and `--anyway --seconds 12
--repeats 1 --retries 0` tries it out in a few minutes.

Every run is compared by itself. The CPU time of a request comes from the control groups of the
servers in that run, over the requests that HAProxy counted for them, because a virtual machine
changes its speed. The simulator gets requests at the very moments of the run and draws only their
work anew, 24 times. So what is left of chance is the work, and the column of the measurement says
how large that is: `± 4%` is the standard error of the average over the runs.

Who got how many requests, and since when a server counts as gone, is read from HAProxy's own
counters ten times a second. NGINX has none, so there the CPU time of the servers says it.

`balance random` of HAProxy draws from a ring on which a server has 16 places for each unit of its
weight, so with the usual weight of 1 the servers' parts of the ring differ by about a fifth. The rig gives
them the largest weight to measure the method and not the ring. `random(2)` may draw the same server
twice (`two_draws`), `random two` of NGINX doesn't (`two_choices`).

A dead server is noticed later than the number of checks times their interval: each failed check
waits for its own timeout first, and HAProxy starts to count the interval after it. Without
`timeout check` that timeout is as long as the interval. The definition therefore says `every: 2.5s` for an
interval of 2 s and a timeout of 0.5 s.

The 95th percentile of a run in which something changes is that of all its requests, put together from
what Stackweight says of every half second. An average of percentiles would be lower: a few seconds with
long queues hold most of the slowest requests.

## A real cluster

`cluster.py` runs k3s in one container (`rancher/k3s`, pinned), with the images it needs handed over
as a file. It applies a Deployment with a CPU limit, a Service and a HorizontalPodAutoscaler, gives
the same files to `stackweight load`, and then sends a load that rises and falls again. The pods are
followed with one watch, and their CPU time is read once a second from their control groups.

| Case | What it shows |
| --- | --- |
| HPA as it comes | The default `behavior`: up at once, down after five minutes. The burst asks for 1.2 times what two pods can do |
| HPA, one pod every 30 s, two pods 85% full | `behavior` in both directions, and response times below 90% load all the way |
| HPA, one pod every 30 s, two pods just full | The same with a burst that asks for as much as two pods can do |
| HPA on CPU and memory | Two metrics, of which the one that asks for more counts |

At the end it compares the weights of an `HTTPRoute` with who really got the requests, and a Service
with connections that are kept and with new ones.

```sh
PYTHONPATH=../../packages/core/tests uv run python cluster.py --json cluster.json
```

How to read the tables:

- Everything is compared over time, 30 seconds to a row, not only as one average. Half a minute with too
  few pods puts seconds on every request that comes then, and that decides the average of the whole run.
- Beside what Stackweight says stands what the simulator of the test matrix gives in twelve runs, lowest to
  highest. That is how far two runs of the same thing are apart by chance. Below 90% use it is a few
  milliseconds. Where the load is about what the pods can do it is anything from 60 ms to over a second, so
  one real run can't tell there whether an average is right. It can tell whether it is possible.
- The cost of a request is measured on some 1,250 requests before the run. Their work varies by half of its
  average, as real requests do, so 150 of them would leave the cost unsure by 4%, which is the difference
  between two pods that cope and two that don't.
- The pods run one event loop each. The definition says `order: in_order` and no `concurrency`: a request
  that waits for the network does not keep the loop from the next one.

It needs a Docker that runs privileged containers. A container in a container may often not lower its OOM
score, which the kubelet asks for with the first container of every pod, so containerd is told not to try
(`restrict_oom_score_adj`). The machine itself is not changed: the kubelet makes its control groups below
those of its own container. The workflow "Real cluster" does the same on a runner of GitHub, when it is
started by hand, and keeps the tables as an artifact.

## Against a simulator

`simulated.py` needs no Docker. It plays random systems of every shape request by request and
compares them with the model.

```sh
cd ../..
PYTHONPATH=packages/core/tests uv run python tools/realism/simulated.py --systems 20
```

`--shapes cache,pods` picks shapes, `--processes 4` uses more cores, and `--keep FOLDER` stores what
was counted, so that a changed model is judged again within minutes. 300 systems of every shape take
two hours on two cores.

`matrix.py` runs the named combinations of `support/load_matrix.py` (`--matrix load`) and
`support/system_matrix.py` (`--matrix system`) and prints one line for each, with what missed its
target. The tests in `packages/core/tests/matrix` run the same: a quick part in every build, all of it
with `--agreement`.

```sh
PYTHONPATH=packages/core/tests uv run python tools/realism/matrix.py --matrix system
```

Sixty stacks that scale and share their load, in every format, are in
`packages/core/tests/matrices/scaling`. A few run with every build, all of them with:

```sh
STACKWEIGHT_MATRIX=1 uv run pytest packages/core/tests/matrices/scaling
```
