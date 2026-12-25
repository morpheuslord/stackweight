# Accuracy

How close the estimates come to what a system really does, how that was measured, and where they
are off.

## Cost

The cost engine is checked against the providers' own arithmetic. Every worked example that a
pricing page prints, and that a stack can describe, was turned into a stack with its usage and
priced with the provider's published prices. The estimate has to land within 1% of the page. When
one did not, the engine or a cost model was fixed, not the example.

| Checked against | Number | Result |
| --- | ---: | --- |
| Worked examples and price tables on the providers' pages | 124 | All within 1%. 113 agree to half a cent or to 0.01% |
| Whole stacks with a month of changing load, worked out by hand line by line | 10 | Every line within half a cent |
| The realistic shop stack in `ap-south-1`, checked by hand | 1 | 0.3% above the hand calculation ([why](pricing-gaps.md#worked-check-the-realistic-shop-stack)) |

The cases are in `packages/core/tests/realism/`. Each one names its page and the day it was read
(24 or 25 December 2026). They run with every build:

```sh
uv run pytest packages/core/tests/realism
```

```text
314 passed in 6.35s
```

### AWS

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Lambda](https://aws.amazon.com/lambda/pricing/) | 3 | none |
| [Elastic Load Balancing](https://aws.amazon.com/elasticloadbalancing/pricing/) | 7 | 0.09% |
| [DynamoDB on demand](https://aws.amazon.com/dynamodb/pricing/on-demand/) | 3 | none |
| [DynamoDB provisioned](https://aws.amazon.com/dynamodb/pricing/provisioned/) | 2 | 0.50% |
| [API Gateway](https://aws.amazon.com/api-gateway/pricing/) | 6 | none |
| [Fargate](https://aws.amazon.com/fargate/pricing/) | 3 | none |
| [Step Functions](https://aws.amazon.com/step-functions/pricing/) | 4 | 0.02% |
| [Secrets Manager](https://aws.amazon.com/secrets-manager/pricing/) | 1 | none |
| [EBS](https://aws.amazon.com/ebs/pricing/) | 7 | 0.39% |
| [Kinesis Data Streams](https://aws.amazon.com/kinesis/data-streams/pricing/) | 2 | none |
| [KMS](https://aws.amazon.com/kms/pricing/) | 3 | none |
| [Route 53](https://aws.amazon.com/route53/pricing/) | 3 | none |
| [VPC: public IPv4 and NAT gateway](https://aws.amazon.com/vpc/pricing/) | 2 | none |
| [Glue](https://aws.amazon.com/glue/pricing/) | 2 | none |
| [EKS](https://aws.amazon.com/eks/pricing/) | 2 | none |
| [CloudWatch](https://aws.amazon.com/cloudwatch/pricing/) | 1 | none |
| [ElastiCache](https://aws.amazon.com/elasticache/pricing/) | 7 | 0.10% |
| [IAM Access Analyzer](https://aws.amazon.com/iam/access-analyzer/pricing/) | 2 | none |
| [MSK](https://aws.amazon.com/msk/pricing/) | 4 | 0.01% |
| [Dedicated Hosts](https://aws.amazon.com/ec2/dedicated-hosts/pricing/) | 1 | none, by hand |
| [Cloud WAN](https://aws.amazon.com/cloud-wan/pricing/) | 1 | none, by hand |

### Azure

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Application Gateway](https://learn.microsoft.com/en-us/azure/application-gateway/understanding-pricing) | 6 | none |
| [Functions](https://azure.microsoft.com/en-us/pricing/details/functions/) | 1 | none |
| [Blob storage](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-storage-estimate-costs) | 3 | none |
| [Cosmos DB](https://learn.microsoft.com/en-us/azure/cosmos-db/understand-your-bill) | 10 | none |
| [SQL Database serverless](https://learn.microsoft.com/en-us/azure/azure-sql/database/serverless-tier-billing) | 1 | none |
| [Front Door](https://learn.microsoft.com/en-us/azure/frontdoor/understanding-pricing) | 2 | 0.88% |
| [Managed disks](https://learn.microsoft.com/en-us/azure/virtual-machines/disks-understand-billing) | 5 | 0.02% |

### Google Cloud

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Cloud NAT](https://cloud.google.com/nat/pricing) | 2 | none |
| [Cloud Load Balancing](https://cloud.google.com/load-balancing/pricing) | 4 | none |
| [Cloud KMS](https://cloud.google.com/kms/pricing) | 1 | none |
| [Cloud DNS](https://cloud.google.com/dns/pricing) | 2 | none |
| [Cloud Run](https://cloud.google.com/run/pricing) | 1 | none |
| [Filestore](https://cloud.google.com/filestore/pricing) | 1 | none |
| [Spanner](https://cloud.google.com/spanner/pricing) | 1 | none |
| [Compute Engine machines](https://cloud.google.com/compute/vm-instance-pricing) | 11 | none |
| [Sustained use discount](https://cloud.google.com/compute/docs/sustained-use-discounts) | 1 | none |
| [Cloud SQL](https://cloud.google.com/sql/pricing) | 4 | none |
| [Bigtable](https://cloud.google.com/bigtable/pricing) | 1 | none |
| [Memorystore for Redis](https://cloud.google.com/memorystore/docs/redis/pricing) | 1 | none |

### Where the differences come from

- **Front Door, 0.88%.** The page works with 0.084 dollars per GB for the first 10 TB. The price
  list has 0.0825. The estimate follows the price list.
- **DynamoDB provisioned, 0.50%, and EBS io2, 0.39%.** The pages round in the middle of the
  calculation. The estimate rounds nothing until the end.
- **Everything else** is the last cent of a page that prints whole cents.

Some pages contradict themselves. The case then follows the page's own lines:

- The Cosmos DB page prints 6,010 dollars for an account that writes in every region. Its lines add
  up to 4,858.
- The Front Door page prints 1,727 dollars. Its lines add up to 1,707.
- The Fargate page's Windows example uses older rates than the price list. The case uses the page's
  rates, so it checks the calculation and not the price.

### Whole stacks

Each stack mixes provisioned, stored and usage charges, with a load that changes over the month.
The bill was worked out by hand from the published prices.

| Stack | A month | Lines |
| --- | ---: | ---: |
| AWS shop: two servers, a load balancer, a standby database, a NAT gateway and an evening peak | $1,614.01 | 14 |
| AWS serverless API that nobody calls | $0.00 | 0 |
| The same API in its first month, 100,000 requests on weekdays | $3.33 | 9 |
| The same API after growth, 500 million requests | $1,750.07 | 9 |
| AWS container platform: a cluster, storage past 50 TB and shared files | $2,657.68 | 10 |
| Azure business app used on weekdays | $387.16 | 9 |
| Azure event service: quiet days and one campaign week | $290.77 | 8 |
| Google Cloud web app: two N1 machines, a load balancer and a database | $362.00 | 16 |
| Google Cloud pipeline that is busy at night | $144.40 | 10 |
| A base on AWS with a stage on Azure | $168.58 | 8 |

### What always has to hold

Property tests take every case above and check that:

- more usage never costs less;
- two resources that share the work cost the same per unit as one, because tiers and free
  allowances belong to the account;
- the total is the sum of its lines, with no rounding on the way, in any display currency;
- only what is billed by the hour follows the hours of the month;
- a credit pays for what is left after discounts, and never more.

There is one exception to the first rule, and it is Google's own. Up to 32 machines, Cloud NAT
costs 0.0014 dollars an hour for each; above 32 it is a flat 0.044. The 33rd machine makes the
gateway slightly cheaper.

### What the checks do not cover

- **AWS** prices come from AWS's own price list, for `us-east-1` in most cases. Other regions use
  the same rules with their own rows.
- **Azure** meters were compared with the 22 services in the project's price snapshot (virtual
  machines, disks, databases, networks, Front Door, storage, functions and others). For the other Azure services the
  meter names follow the pricing pages and have not been compared with the price list. When a name
  is wrong the resource shows as not priced, never with a wrong price.
- **Google Cloud** needs an API key for its price list. The tests use the names of the price list
  with the prices of the pages, for `us-central1`. The vCPU and memory prices of the machine types
  were derived from the machine prices on the page, so those 11 cases check how a machine is put
  together, not an independent price.
- A page's example shows the charges of one service. What a real bill adds is taxes, support plans,
  private terms, and work nobody described. See [Pricing gaps](pricing-gaps.md).

To compare with a bill of your own, set the [hours of the month](../getting-started/estimate.md#hours-in-the-month),
the discounts and the credits, and give the usage figures of that month.

## Load

The [load model](load-model.md) is checked in three ways: against simulators that play every single
request, against measurements that others published, and against a small real system. The first shows
whether the calculation is right for the system as described. The other two show how much the
description itself leaves out.

"Earlier" is the model as it was on 25 December 2026 before this comparison, "now" the model of this
version. Both were asked about the same systems. Each pair such as "1.5% / 6.1%" says: half of the
figures are off by less than the first number, nine of ten by less than the second.

### Shapes of real systems, played request by request

`packages/core/tests/support/shape_simulator.py` plays requests one by one: they arrive at random,
queue, share a CPU, hold workers and connections, miss a cache, are refused and come back. It uses
none of the model's formulas and none of its code. For each shape 300 random systems were drawn at a
load between 30% and 93% of what they carry. The model gets what an owner would know: times measured
with nobody else there, sizes, limits, and the share of requests that miss the cache at that load.

| Shape | Average, earlier | Now | Median, earlier | Now | 95th percentile, earlier | Now |
| --- | --- | --- | --- | --- | --- | --- |
| A cache before a database | 0.8% / 4.9% | 0.8% / 4.9% | 1.8% / 8.3% | 1.1% / 3.4% | 2.5% / 9.6% | 1.6% / 5.8% |
| Workers that take messages from a queue | 2.7% / 22% | 1.4% / 13% | 5.2% / 26% | 1.5% / 8.4% | 16% / 41% | 9.8% / 33% |
| Limit on requests at once, connection pool, database | 1.4% / 12% | 1.5% / 6.1% | 1.2% / 9.5% | 1.2% / 4.8% | 2.7% / 20% | 2.2% / 9.0% |
| Calls side by side | 0.2% / 1.6% | 0.2% / 1.5% | 1.7% / 3.5% | 1.5% / 2.5% | 1.1% / 6.9% | 1.0% / 8.0% |
| Functions with cold starts | 1.4% / 2.8% | 1.4% / 2.8% | 0.3% / 0.6% | 0.3% / 0.6% | 1.7% / 2.3% | 1.7% / 2.3% |
| Pods with a CPU limit | 20% / 52% | 2.9% / 12% | 12% / 36% | 4.3% / 33% | 31% / 68% | 3.4% / 12% |
| A database with read copies | 0.7% / 3.0% | 0.7% / 3.0% | 3.7% / 15% | 3.1% / 8.4% | 4.0% / 11% | 3.4% / 8.6% |
| Rate limit and retries | 0.2% / 0.4% | 0.2% / 0.4% | 0.2% / 0.5% | 0.2% / 0.5% | 0.2% / 0.6% | 0.3% / 0.7% |
| Many light and a few heavy requests | 1.6% / 10% | 1.6% / 10% | 7.3% / 34% | 1.5% / 11% | 15% / 45% | 3.2% / 16% |

Of all figures at up to 90% of the limit, 98% of the averages, 96% of the medians and 94% of the 95th
percentiles are off by 15% or less. Earlier it was 92%, 87% and 78%.

What breaks first, and at which load:

| Shape | First limit named right, earlier | Now | Most it carries, earlier | Now |
| --- | --- | --- | --- | --- |
| A cache before a database | 100% | 100% | 0.0% / 0.9% | 0.0% / 0.9% |
| Workers that take messages from a queue | 100% | 100% | 0.5% / 1.4% | 0.5% / 1.5% |
| Limit on requests at once, connection pool, database | 92% | 97% | 0.7% / 6.0% | 0.6% / 1.5% |
| Calls side by side | 100% | 100% | 0.4% / 1.0% | 0.4% / 1.0% |
| Functions with cold starts | 100% | 100% | 9.4% / 25% | 0.2% / 0.6% |
| Pods with a CPU limit | 100% | 100% | 0.4% / 0.9% | 0.4% / 0.9% |
| A database with read copies | 99% | 99% | 0.4% / 1.0% | 0.4% / 1.0% |
| Rate limit and retries | 100% | 100% | 0.0% / 0.0% | 0.0% / 0.0% |
| Many light and a few heavy requests | 100% | 100% | 0.6% / 1.6% | 0.6% / 1.6% |

Read the second table with care. Most of these shapes have one limit that is far ahead of the
others, so naming it is easy; only the connection pool has several that compete. For the cache the
share of misses is counted in the simulator and given to the model, so the load it carries is nearly
given as well. Chance is part of every difference: above 80% load two runs of the simulator itself
differ in the average by 15% or more for one system in ten of most shapes, and by 43% with rare
heavy requests.

### When the load jumps

300 random systems of each kind, with an autoscaler that sees late metrics and starts instances that
need time. "Same verdict" means both say that requests fail, or both say that none does.

| Spike | Same verdict, earlier | Now | Worst average, earlier | Now | Back to normal, earlier | Now | Instances, now |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Servers in a group | 98% | 98% | 3.0% / 30% | 2.9% / 29% | 15 s / 45 s | 15 s / 45 s | 0.5 / 4 |
| Workers that follow a queue | 100% | 100% | 124% / 229% | 11% / 40% | 30 s / 60 s | 15 s / 45 s | 0 / 2.5 |
| Pods in an autoscaler | 93% | 94% | 27% / 50% | 23% / 86% | 30 s / 45 s | 30 s / 60 s | 0.5 / 2.5 |
| An emptied cache | 90% | 93% | 100% / 100% | 65% / 92% | 728 s / 1,005 s | 120 s / 690 s | - |

Two of these are not good:

- **Pods.** The worst average is mostly too high now, and for nine of ten the error grew. Chance
  often starts one more pod before the spike, because the metric of a few pods wobbles over its
  target. The model follows the average and starts later. It errs on the safe side.
- **An emptied cache.** The worst moment is about half as bad in the model as in the simulator. A
  database with a backlog answers late, so the cache fills late and more requests miss meanwhile.
  The model lets the cache fill at the pace you give in `warms_in`. Set that time as measured under
  load, not on a quiet system.

### Networks of queues

`support/request_simulator.py` is the older comparison: one or two groups of 1 to 3 machines with 1,
2 or 4 CPUs, with and without a limit on requests at once, one or two kinds of request, steady or
uneven work.

| Busiest resource | Systems | Figure | Earlier: half, 90%, worst | Now: half, 90%, worst |
| --- | --- | --- | --- | --- |
| 20% to 80% | 150 | Average | 0.4%, 2.5%, 11% | 0.4%, 2.0%, 14% |
| | | Median | 0.6%, 5.5%, 26% | 0.5%, 2.9%, 27% |
| | | 95th percentile | 1.2%, 6.3%, 26% | 0.6%, 2.6%, 20% |
| | | 99th percentile | 1.9%, 13%, 39% | 1.2%, 4.4%, 27% |
| 80% to 93% | 150 | Average | 1.3%, 5.2%, 47% | 1.2%, 4.4%, 17% |
| | | Median | 3.5%, 16%, 47% | 1.4%, 5.1%, 13% |
| | | 95th percentile | 4.4%, 16%, 47% | 2.0%, 6.2%, 19% |
| | | 99th percentile | 5.1%, 27%, 54% | 2.8%, 8.4%, 28% |

Over time, with the load changing:

| Compared | Agreement the tests ask for |
| --- | --- |
| Moment at which a growing load is too much | Within 30 seconds in an hour |
| Requests answered in all | Within 2% |
| Requests refused | Within 5% |
| Time at which instances are added, and how many | Within one reading of the metric, and one instance |
| Time at which a backlog has cleared | Within 60 seconds |
| Longest average response time in a backlog | Within 10% |
| Attempts per request with retries | Within 5% |
| Overload with workers, a connection pool and a database behind it | Rate within 5%, time within 15% |

### The range near the limit

Above 85% use the result has [a range](load-model.md#a-range-near-the-limit) that eight of ten
measurements should fall into. On 60 random systems at 85% to 96%, 86% of the averages and 83% of the
95th percentiles of single runs did.

### Against published measurements

Two sources describe their system well enough to rebuild it. Both leave things open; what was assumed
is part of the result.

**An SAP ERP system** with two CPUs and 10 to 175 users who think for 10 seconds, in
[Rolia, Casale and others, 2009](https://www.doc.ic.ac.uk/~gcasale/content/pdfs/valuetools09erp.pdf),
tables 1 and 2. The paper gives the CPU time of each kind of work. Assumed: what CPU time does not
explain with ten users is a fixed wait; CPU use that the listed work does not explain is background
work in pieces of 10 ms; requests come at random.

| Users | 6 processes, measured | Model | Off by | 3 processes, measured | Model | Off by |
| --- | --- | --- | --- | --- | --- | --- |
| 10 | 142 ms | 143 ms | 0% | 142 ms | 143 ms | +1% |
| 50 | 152 ms | 146 ms | -4% | 155 ms | 149 ms | -4% |
| 75 | 157 ms | 154 ms | -2% | 164 ms | 159 ms | -3% |
| 100 | 165 ms | 166 ms | +1% | 191 ms | 175 ms | -8% |
| 150 | 210 ms | 217 ms | +3% | 320 ms | 233 ms | -27% |
| 175 | 293 ms | 277 ms | -6% | 473 ms | 324 ms | -31% |

The points with 10 users fit by construction. With three processes and many users the model is far
too low; why is not known.

**NGINX's test of its web server** by number of CPUs, in
[its blog](https://blog.nginx.org/blog/testing-the-performance-of-nginx-and-nginx-plus-web-servers).
The model is given the result with one CPU and the 80 Gbit/s of the network cards, nothing else.

| Served over HTTPS | CPUs | Measured, requests a second | Model | Off by |
| --- | --- | --- | --- | --- |
| 1 KB | 2 | 85,139 | 80,414 | -6% |
| 1 KB | 4 | 178,395 | 160,828 | -10% |
| 1 KB | 8 | 359,576 | 321,656 | -11% |
| 1 KB | 16 | 690,329 | 643,312 | -7% |
| 1 KB | 32 | 1,207,959 | 1,286,624 | +7% |
| 100 KB | 4 | 19,355 | 19,320 | 0% |
| 100 KB | 16 | 77,427 | 77,280 | 0% |
| 100 KB | 32 | 90,430 | 97,656 | +8% |

### Repeat it

A part of all this runs with every build. The long comparisons:

```sh
uv run pytest packages/core/tests/timeline/test_agreement.py --agreement
PYTHONPATH=packages/core/tests uv run python tools/realism/simulated.py --systems 20
```

### Against a real system

[`tools/realism`](https://github.com/morpheuslord/stackweight/tree/main/tools/realism) runs a real
application in containers with CPU limits: an API on Starlette and uvicorn, PostgreSQL 16 and
Redis. One run at a low load measures what one request costs. Those two or three figures, the CPU
limits and the size of the connection pool are all that Stackweight is told. It then predicts at
which load each system is full, the response times before that, and what a burst does.

**These figures were predicted by the earlier model.** A new campaign on a machine that does nothing
else is still to be done; the tool now also covers a cache, a queue with workers, and workers that
are added in a burst.

Measured on 25 December 2026 on a virtual machine with 4 CPUs of an Intel Xeon at 2.10 GHz. **The
machine was shared and noisy**: other work ran on it (load average up to 12 during the first run and
up to 8 during the second), each load was played for 9 seconds, and each figure is the median of
three. The containers had priority, but single figures still differ from run to run, so both runs
are shown, with what was predicted before what was measured.

| System | First limit | Full at, predicted / measured, first run | Off by | Second run | Off by |
| --- | --- | --- | --- | --- | --- |
| CPU of the API | api CPU | 200/s / 189/s | +6% | 200/s / 192/s | +4% |
| CPU of the database | db CPU | 75/s / 86/s | -13% | 102/s / 90/s | +14% |
| Connection pool | pool | 96/s / 97/s | 0% | 96/s / 97/s | 0% |
| A page: CPU, cache and query | db CPU | 85/s / 93/s | -9% | 81/s / 94/s | -14% |

The first limit was named correctly every time, and its load was off by 14% at most. The error comes
from the one figure that is put in: the same query cost 13.3 ms of CPU in one run and 9.8 ms in the
other when it was measured alone.

| System | Load | Average ms, first run | Second run | 95th percentile, first run | Second run |
| --- | --- | --- | --- | --- | --- |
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
| --- | --- | --- | --- | --- |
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
  so) and noisy neighbours.
- **Messages taken in batches, and messages that fail and come back**, make the slowest ones slower
  than the model says: with batches at more than 70% load the 95th percentile is typically a quarter
  too low. Where one message in a hundred takes ten times as long, it is typically 15% too high at
  low load.
- **Pods with a small limit and long requests**: the average fits, but the median is up to 70% too
  high when one request needs about as much CPU time as the limit gives in 100 ms.
- **A CPU limit takes requests that run in parallel for granted.** Say `order: in_order` for a program
  with one event loop, or its response times come out too low.
- **The way a balancer picks a server** is taken as random. One that takes turns, or looks for the
  least busy server, makes waits shorter.
- **Autoscaling was compared with the simulator only.** The delays of the cloud platforms come from
  their documentation ([every figure](load-model.md#every-figure-used)), not from measurements
  of ours. AWS publishes one end to end time for ECS, which the figures are fitted to.

Use the figures to find what breaks first and roughly when. For a promise about response times,
run a load test with the numbers it gives you.

To repeat the measurement on your own machine, follow
[the README of the tool](https://github.com/morpheuslord/stackweight/blob/main/tools/realism/README.md).
