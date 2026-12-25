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
| Worked examples and price tables on the providers' pages | 132 | All within 1% |
| Whole stacks with a month of changing load, worked out by hand line by line | 10 | Every line within half a cent |
| Months of a year, a launch, weekends, tiers crossed and data that grows, by hand | 29 | Every line within half a cent |
| Regions, against a calculation from the providers' own price files | 14 AWS, 10 Azure | Every line within half a cent |
| Reservations and savings plans at list rates | 18 | None |
| Amounts of published bills | 17 | 14 within 1% ([the other three](pricing-gaps.md#published-bills)) |
| The realistic shop stack in `ap-south-1`, checked by hand | 1 | less than 0.1% above the hand calculation ([why](pricing-gaps.md#worked-check-the-realistic-shop-stack)) |

The cases are in `packages/core/tests/realism/`. Each one names its page and the day it was read
(24 or 25 December 2026). They run with every build:

```sh
uv run pytest packages/core/tests/realism
```

```text
425 passed in 19.75s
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
| [Azure Cache for Redis](https://azure.microsoft.com/en-us/pricing/details/cache/) | 3 | none, by hand |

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
| [Datastream](https://cloud.google.com/datastream/pricing) | 1 | none |
| [Pub/Sub](https://cloud.google.com/pubsub/pricing) | 1 | none |
| [Firestore](https://docs.cloud.google.com/firestore/native/docs/billing-example) | 2 | none |
| [AlloyDB](https://cloud.google.com/alloydb/pricing) | 1 | none, by hand |

### Regions

One stack with 50 charges, before free allowances. The second figure is what the estimate gave
before the corrections of 1.0.2 where it was different.

| AWS region | A month | Before |
| --- | ---: | --- |
| `us-east-1` | $924.38 | the same |
| `eu-west-1` | $976.64 | secrets API calls had no price |
| `eu-central-1` | $1,039.20 | the same |
| `ap-south-1` | $1,091.46 | the same |
| `ap-southeast-1` | $1,159.42 | the secret had no price |
| `ap-northeast-1` | $1,168.18 | the same |
| `me-central-1` | $1,081.79 | load balancers had no price |
| `sa-east-1` | $1,529.66 | the same |
| `us-gov-west-1` | $1,126.47 | free allowances it does not have |

All 36 public regions besides `us-east-1` were compared this way once. 13 more regions had no price
for load balancers. The price list of `sa-west-1` lacks 8 of the charges and that of
`ap-southeast-6` one cache size, so these show as not priced.

In Azure a stack with 33 charges was compared in 10 regions: `eastus` $1,685.81, `westeurope`
$1,857.56, `centralindia` $1,865.26, `brazilsouth` $2,436.06 and six more. Every charge agrees.
Before, Azure Cache for Redis Standard and Premium came out at half their price in every region.

### The same system, written differently

At the prices of December 2026, with its load, the realistic shop costs $2,637.15 a month in
Terraform, Ansible, CloudFormation and CDK, and a site on Azure $277.62 in Terraform, ARM and Bicep.
A store costs $338.39 as Kubernetes manifests on EKS and as plain Terraform. Five systems on two
clouds cost the same in one folder, as five deployments, and after a branch is merged.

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

- **AWS** prices come from AWS's own price list. China has none that is public.
- **Azure** meters were compared with the 22 services in the project's price snapshot (virtual
  machines, disks, databases, networks, Front Door, storage, functions and others). For the other 32 services, 96 charges in all, the
  meter names follow the pricing pages and have not been compared with the price list. When a name
  is wrong the resource shows as not priced, never with a wrong price.
- **Google Cloud** needs an API key for its price list. The tests use the names of the price list
  with the prices of the pages, for `us-central1`. The names of 23 services were
  compared with Google's SKU pages in Iowa, Belgium, Mumbai, Singapore and São Paulo; the prices of
  the four other places were not, because the pages load them by script. Cloud Storage, VPN, the GKE
  fee, Secret Manager, Artifact Registry, Cloud Build, KMS, Scheduler, Tasks and Vertex AI could not
  be compared. The vCPU and memory prices of the machine types
  were derived from the machine prices on the page, so those 11 cases check how a machine is put
  together, not an independent price.
- A page's example shows the charges of one service. What a real bill adds is taxes, support plans,
  private terms, and work nobody described. See [Pricing gaps](pricing-gaps.md).

To compare with a bill of your own, set the [hours of the month](../getting-started/estimate.md#hours-in-the-month),
the discounts and the credits, and give the usage figures of that month.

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
