# Accuracy

How close the estimates come to what a system really does, how that was measured, and where they
are off.

## Load

The [load model](load-model.md) is checked in two ways: against a simulator that plays every
single request, and against a small real system. The first shows whether the calculation is right
for the system as described. The second shows how much the description itself leaves out.

### Against a request simulator

`packages/core/tests/support/request_simulator.py` plays requests one by one: they arrive at random,
queue, share a CPU, hold workers and connections, are refused, come back, and machines are launched
by a late metric. It uses none of the model's formulas and none of its code. Random systems are
drawn (one or two groups of 1 to 3 machines with 1, 2 or 4 CPUs, with and without a limit on
requests at once, one or two kinds of request, steady or uneven work) and both are asked for the
same figures. Measured on 25 December 2026, seeds 200 to 279 and 300 to 339 of the test:

| Busiest resource | Systems | Figure | Half are off by less than | 90% by less than | Worst |
|---|---|---|---|---|---|
| 20% to 80% | 80 | Average | 0.7% | 3.4% | 10% |
| | | Median | 1.0% | 5.9% | 16% |
| | | 95th percentile | 1.6% | 7.8% | 16% |
| 80% to 93% | 40 | Average | 3.4% | 9.3% | 28% |
| | | Median | 4.5% | 19% | 34% |
| | | 95th percentile | 7.2% | 16% | 37% |

The worst cases have two busy queues one after the other, with the requests of one held up by the
other. Near 100% part of the difference is the simulator's own chance.

Over time, with the load changing:

| Compared | Agreement the tests ask for |
|---|---|
| Moment at which a growing load is too much | Within 30 seconds in an hour |
| Requests answered in all | Within 2% |
| Requests refused | Within 5% |
| Time at which instances are added, and how many | Within one reading of the metric, and one instance |
| Time at which a backlog has cleared | Within 60 seconds |
| Longest average response time in a backlog | Within 10% |
| Attempts per request with retries | Within 5% |
| Overload with workers, a connection pool and a database behind it | Rate within 5%, time within 15% |

Every run of the test suite repeats a part of this (14 random systems and all of the second table).
The whole comparison takes a minute and a half more:

```sh
uv run pytest packages/core/tests/timeline/test_agreement.py --agreement
```

### Against a real system

[`tools/realism`](https://github.com/morpheuslord/stackweight/tree/main/tools/realism) runs a real
application in containers with CPU limits: an API on Starlette and uvicorn, PostgreSQL 16 and
Redis. One run at a low load measures what one request costs. Those two or three figures, the CPU
limits and the size of the connection pool are all that Stackweight is told. It then predicts at
which load each system is full, the response times before that, and what a burst does.

Measured on 25 December 2026 on a virtual machine with 4 CPUs of an Intel Xeon at 2.10 GHz. **The
machine was shared and noisy**: other work ran on it (load average up to 12 during the first run and
up to 8 during the second), each load was played for 9 seconds, and each figure is the median of
three. The containers had priority, but single figures still differ from run to run, so both runs
are shown, with what was predicted before what was measured.

| System | First limit | Full at, predicted / measured, first run | Off by | Second run | Off by |
|---|---|---|---|---|---|
| CPU of the API | api CPU | 200/s / 189/s | +6% | 200/s / 192/s | +4% |
| CPU of the database | db CPU | 75/s / 86/s | -13% | 102/s / 90/s | +14% |
| Connection pool | pool | 96/s / 97/s | 0% | 96/s / 97/s | 0% |
| A page: CPU, cache and query | db CPU | 85/s / 93/s | -9% | 81/s / 94/s | -14% |

The first limit was named correctly every time, and its load was off by 14% at most. The error comes
from the one figure that is put in: the same query cost 13.3 ms of CPU in one run and 9.8 ms in the
other when it was measured alone.

| System | Load | Average ms, first run | Second run | 95th percentile, first run | Second run |
|---|---|---|---|---|---|
| CPU of the API | 28% | 9.2 / 8.4 | 8.3 / 8.0 | 16.8 / 16.0 | 15.8 / 15.1 |
| CPU of the API | 48% | 10.9 / 9.8 | 9.9 / 10.9 | 22.2 / 20.8 | 21.2 / 22.2 |
| CPU of the API | 67% | 14.4 / 16.1 | 13.5 / 13.4 | 33.1 / 41.2 | 32.2 / 32.0 |
| CPU of the API | 87% | 28.6 / 42.7 | 27.7 / 26.2 | 75.8 / 126.6 | 75.0 / 62.9 |
| CPU of the database | 29% | 29.5 / 25.5 | 21.2 / 19.3 | 63.9 / 64.2 | 46.1 / 42.7 |
| CPU of the database | 48 / 47% | 36.3 / 32.3 | 25.8 / 27.1 | 94.9 / 75.9 | 67.3 / 65.6 |
| CPU of the database | 66 / 65% | 49.4 / 62.2 | 35.5 / 42.7 | 153.6 / 248.4 | 110.8 / 115.8 |
| CPU of the database | 83 / 85% | 88.8 / 87.1 | 73.0 / 139.7 | 325.0 / 311.9 | 272.4 / 415.6 |
| Connection pool | 29% | 43.7 / 43.7 | 43.5 / 43.8 | 66.5 / 45.3 | 66.1 / 46.4 |
| Connection pool | 47% | 45.0 / 44.9 | 44.8 / 44.9 | 69.7 / 58.5 | 69.4 / 57.1 |
| Connection pool | 64% | 49.0 / 48.7 | 48.7 / 48.4 | 80.9 / 72.8 | 80.5 / 72.6 |
| Connection pool | 84% | 67.2 / 60.4 | 66.7 / 59.9 | 137.7 / 110.8 | 136.7 / 108.4 |
| A page: CPU, cache and query | 29% | 34.0 / 32.0 | 36.7 / 26.1 | 65.1 / 68.0 | 69.3 / 60.1 |
| A page: CPU, cache and query | 47% | 40.0 / 48.3 | 42.9 / 30.3 | 91.0 / 117.3 | 96.6 / 68.2 |
| A page: CPU, cache and query | 65% | 51.9 / 74.6 | 54.9 / 56.3 | 142.9 / 207.6 | 149.0 / 141.0 |
| A page: CPU, cache and query | 84 / 83% | 94.0 / 322.0 | 94.3 / 53.1 | 322.7 / 761.4 | 318.1 / 135.1 |

The load is what was sent, as a share of the predicted limit. Up to 70% of it half of the averages
are off by less than 10%, and 21 of 24 by less than 21%; the page is the exception, with up to 42%.
Above 80%, where a few percent of capacity double the time, four of eight are within 12% and the
others off by a third to three quarters, in both directions. Use figures close to the limit as a
warning, not as a time.

A burst of 1.5 times the capacity for ten seconds, starting from half the capacity:

| System | Worst average, first run | Second run | Back to normal, first run | Second run |
|---|---|---|---|---|
| CPU of the API | 5,033 / 7,147 ms | 5,032 / 5,141 ms | 24.0 / 30.7 s | 24.0 / 27.3 s |
| CPU of the database | 5,148 / 3,704 ms | 5,159 / 5,255 ms | 24.0 / 22.6 s | 24.5 / 26.1 s |
| Connection pool | 5,074 / 4,464 ms | 5,066 / 4,461 ms | 24.0 / 24.0 s | 24.0 / 24.1 s |
| A page: CPU, cache and query | 5,145 / 3,875 ms | 5,110 / 1,930 ms | 24.0 / 24.1 s | 24.0 / 17.9 s |

### What still differs

- **A program doesn't always answer in order.** uvicorn gives new requests a turn before old ones
  are finished, so in a backlog some wait much longer than the model's average and others hardly.
- **Costs change with the load.** Caches, batching and busy waiting make one request cheaper or
  dearer than it was when it was measured alone. Measure at a load near the real one.
- **What isn't described isn't there**: garbage collection, checkpoints, locks (unless `lock` says
  so), noisy neighbours, and a CPU limit that pauses a container in slices.
- **Two hot queues in a row** are the weakest case of the model, as in the first table.
- **Autoscaling was compared with the simulator only.** The delays of the cloud platforms come from
  their documentation ([every figure](load-model.md#every-figure-used)), not from measurements
  of ours. AWS publishes one end to end time for ECS, which the figures are fitted to.

Use the figures to find what breaks first and roughly when. For a promise about response times,
run a load test with the numbers it gives you.

To repeat the measurement on your own machine, follow
[the README of the tool](https://github.com/morpheuslord/stackweight/blob/main/tools/realism/README.md).
