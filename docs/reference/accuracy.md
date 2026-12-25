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
machine was shared and noisy**: other work ran on it the whole time (load average up to 12),
runs were short (9 seconds) and each figure is the median of three. The containers had priority,
but single figures can still be off by a fifth from one run to the next.

| System | First limit | Full at, predicted | Full at, measured | Off by |
|---|---|---|---|---|
| CPU of the API | api CPU | 200/s | 189/s | +6% |
| CPU of the database | db CPU | 75/s | 86/s | -13% |
| Connection pool | pool | 96/s | 97/s | 0% |
| A page: CPU, cache and query | db CPU | 85/s | 93/s | -9% |

The first limit was named correctly each time. The database could do more than predicted because
a query costs less CPU when many run: 13.3 ms at 30 a second, and 86 a second on one CPU leave at
most 11.6 ms for each.

| System | Load | Mean ms, predicted / measured | Median | 95th percentile |
|---|---|---|---|---|
| CPU of the API | 30% | 9.4 / 8.4 | 8.5 / 7.6 | 17.2 / 16.0 |
| CPU of the API | 50% | 11.2 / 9.8 | 9.5 / 8.5 | 23.1 / 20.8 |
| CPU of the API | 70% | 15.3 / 16.1 | 12.1 / 11.8 | 35.9 / 41.2 |
| CPU of the API | 90% | 36.2 / 42.7 | 26.5 / 24.8 | 98.6 / 126.6 |
| CPU of the database | 30% | 29.7 / 25.5 | 24.9 / 20.6 | 64.9 / 64.2 |
| CPU of the database | 50% | 37.3 / 32.3 | 26.9 / 26.1 | 99.6 / 75.9 |
| CPU of the database | 70% | 55.1 / 62.2 | 31.7 / 31.4 | 179.1 / 248.4 |
| CPU of the database | 90% | 145.7 / 87.1 | 66.3 / 45.1 | 544.9 / 311.9 |
| Connection pool | 30% | 43.8 / 43.7 | 42.5 / 43.2 | 66.6 / 45.3 |
| Connection pool | 50% | 45.4 / 44.9 | 43.7 / 43.2 | 70.8 / 58.5 |
| Connection pool | 70% | 51.6 / 48.7 | 47.8 / 43.7 | 89.1 / 72.8 |
| Connection pool | 90% | 88.1 / 60.4 | 71.0 / 49.2 | 201.2 / 110.8 |
| A page: CPU, cache and query | 30% | 34.2 / 32.0 | 30.3 / 27.1 | 65.9 / 68.0 |
| A page: CPU, cache and query | 50% | 41.3 / 48.3 | 32.6 / 36.2 | 96.9 / 117.3 |
| A page: CPU, cache and query | 70% | 57.6 / 74.6 | 37.4 / 53.9 | 167.7 / 207.6 |
| A page: CPU, cache and query | 90% | 138.4 / 322.0 | 68.3 / 281.7 | 492.3 / 761.4 |

Up to 70% of capacity the average is within 25%, and the median within about 20% except for the
page at 70% (31% too low). At 90% a few percent more or less capacity double the time, so it cannot
be predicted well: the page came out at less than half the measured time, the database at 1.7 times.

A burst of 1.5 times the capacity for ten seconds, starting from half the capacity:

| System | Worst average in the burst, predicted / measured | Back to normal |
|---|---|---|
| CPU of the API | 5,033 / 7,147 ms | 24.0 / 30.7 s |
| CPU of the database | 5,148 / 3,704 ms | 24.0 / 22.6 s |
| Connection pool | 5,074 / 4,464 ms | 24.0 / 24.0 s |
| A page: CPU, cache and query | 5,145 / 3,875 ms | 24.0 / 24.1 s |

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
