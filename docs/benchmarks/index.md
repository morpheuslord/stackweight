# Benchmarks

How close Stackweight comes to the real figures, how that was measured, and where it is off. Every result here is
a comparison with something outside the program: the providers' own pages, published bills, arithmetic by hand,
simulators that play every single request, load tests that others published, and a small real application.

**Before** is the program before a piece of the accuracy work of 1.0.2 and **now** is the program after it, on 27
December 2026 unless a table names another day. Each table names its commits. Where two columns are not a clean
comparison, or where nobody wrote down a "before", the page says so. [What is missing](missing.md) lists what has no
price and what is known to be off.

How fast the app is with 300 projects, 30,000 scans and 50 people at once has [a page of its own](speed.md).

You can add to it: [compare Stackweight with your own bill](take-part.md).

## In short

![Bars with the share that is right before and now: price examples 24% and 100%, named combinations 82% and 100%, stacks that scale 17% and 100%, totals of random systems 84% and 99.8%, random groups 47% and 92%, whole systems under load 54% and 73%.](charts/short-light.svg#only-light)
![Bars with the share that is right before and now: price examples 24% and 100%, named combinations 82% and 100%, stacks that scale 17% and 100%, totals of random systems 84% and 99.8%, random groups 47% and 92%, whole systems under load 54% and 73%.](charts/short-dark.svg#only-dark)

| What | Compared with | Before | Now |
| --- | --- | ---: | ---: |
| Price examples within their limit, 1% for most | 133 examples and price tables of AWS, Azure and Google Cloud | 32 | 133 |
| Published bills within 1% | 17 amounts from 9 bills | not recorded | 14 |
| Named combinations of loads, systems, formats, failures and versions | simulators, hand calculations, rules | 283 of 346 | 346 of 346 |
| Named stacks that scale and share their load | simulators, hand calculations | 10 of 60 | 60 of 60 |
| Random AWS and Azure systems with a total within 2% | a separate bill | 958 of 1,143 | 1,141 of 1,143 |
| Random Google Cloud systems with a total within 2% | a separate bill | 486 of 600 | 600 of 600 |
| Random groups that scale, every check right | simulators | 28 of 60 | 55 of 60 |
| Random whole systems under load, every check right | simulators | 28 of 52 | 64 of 88 |
| Whether the internet, or one resource, reaches another, in [cases nobody had seen](security-map.md) | the rules of the three clouds | 112 of 138 | 138 of 138 |

The named combinations were used to find faults, so passing them all is what they are for. The random ones are the
honest test: nobody had looked at them while the program was being corrected. In the last row the two columns are
[not the same systems](#the-last-large-round).

**Which clouds.** The costs of AWS, Azure and Google Cloud were tested against a separate bill, those of Google Cloud on 29
December. Nothing was compared with a whole invoice.

**What you can rely on.** The prices of resources, and nearly always what breaks first and at which load. **What to
treat as a warning and not as a promise.** Response times above 80 to 90% load, the share of requests that fail in an
overload, and everything about a sudden jump on Kubernetes. [Where it is still off](#where-it-is-still-off) has the
list.

## The rules

These were set before the last rounds were played:

| Figure | Right when |
| --- | --- |
| Cost | within 1% of a published example, 2% of what the simulated instances cost, 5% for Cloud Run |
| What fails first | the same part |
| Breaking point | within 10% of the load |
| Average and 95th percentile, up to 90% load | within 15%, plus what chance explains (two standard errors of the simulator's own figure) |
| The same above 90% load | the range that Stackweight shows holds at least 5 of 10 plays |
| Instances over time | as played in 95% of the minutes |
| Share of requests that fail | within 2 points or 5% of it, plus what chance explains |

- **A case that misses changes the program, not the case.** Where a simulator turned out to be wrong, the provider's
  documentation decided, and both columns were judged with the corrected one. The one exception is
  [the last large round](#the-last-large-round).
- **The number of a random system decides everything about it.** The same number gives the same system again. Numbers
  that were used to find a fault never count as a proof afterwards.
- **Nothing is compared with earlier output of Stackweight.** That would only show that it still makes the same
  mistake.

## Cost

### Worked examples of the providers

The pricing pages of the providers print worked examples. Each one that a stack can describe was written down as a
case: the page, the day it was read, the resources, their usage, and what the page says it costs. It is priced with an
extract of the provider's own price list. This is a whole case:

```yaml
- id: lambda-mobile-backend
  source: https://aws.amazon.com/lambda/pricing/
  read: '2026-12-24'
  says: '3 million requests of 120 ms at 1,536 MB after the free tier: compute $2.33, requests $0.40,
    total $2.73'
  stack:
    aws_lambda_function.fn: {memory_size: 1536}
  usage:
    aws_lambda_function.fn: {invocations_per_month: 3000000.0, avg_duration_ms: 120, log_bytes_ingested_per_month: 0}
  expect: {total: '2.73'}
```

And this is what judges it:

```python
def _close(actual: Decimal, wanted: Decimal, within_percent: Decimal) -> bool:
    # Pages print whole cents: half a cent off is the same figure.
    return abs(actual - wanted) <= max(abs(wanted) * within_percent / 100, Decimal("0.0051"))
```

| Provider | Cases | Right in 1.0.1 | Another amount in 1.0.1 | 1.0.1 could not price it | Right now |
| --- | ---: | ---: | ---: | ---: | ---: |
| AWS | 66 | 23 | 16 | 27 | 66 |
| Azure | 32 | 9 | 3 | 20 | 32 |
| Google Cloud | 35 | 0 | 0 | 35 | 35 |
| **All** | **133** | **32** | **19** | **82** | **133** |

For "before", the engine of version 1.0.1 was given the same 133 cases on 27 December. A setting that it did not have,
such as the hours of the month, was left out for it. "Could not price it" isn't a wrong price: 1.0.1 shows such a line as
not priced. Part of those lines may be missing only because the extract holds the rows that the program asks for
today.

The largest differences now are 0.88% for Azure Front Door, whose page rounds a price that the price list has more
exactly, 0.50% for a DynamoDB table and 0.39% for an EBS volume, whose pages round in the middle of the calculation.

### The price lists as they are pulled

The cases above are priced with extracts, so they can't show a filter that finds the wrong row among all the others.
[`stackweight prices check`](../reference/cli.md#stackweight-prices-check) prices cases with a whole price file and compares
the result with the page. On 29 December the lists were AWS's as pulled that day (1.2 million rows), Azure's of
28 December (1 million rows) and Google Cloud's [public SKU page](https://cloud.google.com/skus) as read on 28 and
29 December 2026.

| Figures read from the provider's pages | Cases compared | Same before | Same now |
| --- | ---: | ---: | ---: |
| AWS, worked examples read on 24 December | 65 | 65 | 65 |
| Azure, worked examples and amounts worked out from its rates | 68 | 22 | 68 |
| Google Cloud, 54 single prices read on 29 December | 42 | 37 | 42 |

"Before" is the main branch of that day. It took a thirtieth of the price of three storage classes and twice the price of a
Firestore write, and it did not find the renamed key management service. Every single price of Google Cloud is within 0.1% of
its page. Beside these cases, all 384 machine types on its
[general-purpose page](https://cloud.google.com/products/compute/pricing/general-purpose) were compared one by one, with no
difference above 0.3%.

The same day every price filter of the catalog that names a fixed price, and those of every case, looked its price up in
three regions of each cloud:

| Provider | Lookups | Found one price | Several prices, the lowest that charges taken | Not found |
| --- | ---: | ---: | ---: | ---: |
| AWS | 1,985 | 1,912 | 9 | 64 |
| Azure | 636 | 632 | 0 | 4 |
| Google Cloud | 913 | 887 | 9 | 17 |

What was not found is not sold in that region: each of these filters found its price in another one. For Azure, 43 lookups of
Defender for Cloud and Microsoft Sentinel are not in the table, because that copy of the list doesn't hold these services.
Their names, and those of Entra Domain Services, were looked up in a list of East US pulled later that day: all 26 filters
find their price, and 16 figures of Azure's pages agree with it. Defender for SQL and for Storage are 2% lower in an estimate,
because the page rounds a month up to 744 hours.
[What is missing](missing.md#where-prices-come-from) says what that means for an estimate.

What this doesn't show: the pages of AWS and Azure could not be read again on 29 December, so their figures are the ones
recorded with the cases, for one region each. The figures of Google Cloud are those of Iowa. Its list came from the public
SKU page and not from the Billing API that an installation reads with its key; the two have not been compared.

### Published bills

People have published bills with the usage behind them. 17 amounts of 9 bills could be built again; 14 come within 1%.
The other three are off by 7.2%, by 73 cents and by 2 cents, and
[pricing gaps](../reference/pricing-gaps.md#published-bills) says why. How many version 1.0.1 got right was not
recorded.

### Whole stacks by hand

| Checked against | Number | Now |
| --- | ---: | --- |
| Stacks with a month of changing load, worked out line by line | 10 | every line within half a cent |
| Months of a year, a launch, weekends, tiers that are crossed, data that grows | 29 | every line within half a cent |
| The same stack in several regions | 14 of AWS, 10 of Azure | every line within half a cent |
| The same system in Terraform, Ansible, CloudFormation, CDK, ARM and Bicep | 5 systems | the same total |

There is no "before" for these: they were written together with the fixes.

### Random systems in every format

A random system is drawn first: machines, disks, databases, clusters, queues, their settings and their links. So what it
holds is known before any code exists. Then writers turn it into code in awkward but valid ways: modules, loops,
conditions, nested stacks, roles, charts, overlays. A second program works out the bill from the providers' price
rows. It shares nothing with Stackweight.

```python
b = oracle.bill(system, usage)  # the bill without Stackweight
est = evaluate(read(files(system)))  # Stackweight, from the written code
if off(charge_engine, charge_bill, 0.002):
    fail  # each charge: 0.2%, or half a cent
if off(total_engine, total_bill, 0.02):
    fail  # the total: 2%, or two cents
```

51 checks were run on the same new systems with both programs: before is commit `0716d5ed` of 26 December, when this
round began, and now is `927cb6ec` of 27 December.

![Bars with the share of cases that fail in each area, before and now. Now is at or near none everywhere.](charts/formats-light.svg#only-light)
![Bars with the share of cases that fail in each area, before and now. Now is at or near none everywhere.](charts/formats-dark.svg#only-dark)

| Area | Cases | Failed before | Failed now |
| --- | ---: | ---: | ---: |
| Terraform | 4,402 | 1,531 | 0 |
| Ansible | 1,976 | 1,424 | 0 |
| CloudFormation, SAM and CDK | 2,319 | 95 | 0 |
| ARM and Bicep | 3,968 | 188 | 0 |
| Kubernetes, Helm and Kustomize | 7,896 | 911 | 10 |
| Costs | 4,793 | 1,411 | 35 |
| History, and rules such as hidden passwords | 804 | 38 | 0 |
| Broken and extreme input | 1,158 | 200 | 0 |
| **All** | **27,316** | **5,798** | **45** |

A failed case isn't always a wrong price. One case is a whole system or a set of expressions, and one detail fails it.
Often it was a value that Stackweight said it did not know. Of the 45 that are left, 34 are one fault in the
traffic to a gateway in another zone, [fixed since](#the-nat-gateway-fix), 10 are ways in which Helm prints a number,
which change no price, and in one the test itself stopped. How many version 1.0.1 failed was not recorded.

The AWS prices are the public lists of three regions, fetched on 26 December. The Azure prices are of 24 December. In this
round only what is read from the code was checked for Google Cloud. [Its costs](#google-cloud) had a round of their own. No
real invoice was compared.

The totals, against the separate bill:

| Systems | Number | Within 2%, before | Within 2%, now |
| --- | ---: | ---: | ---: |
| Without usage | 354 | 231 | 354 |
| Priced by usage, with tiers and free amounts | 396 | 374 | 394 |
| Databases, clusters, gateways, licences | 393 | 353 | 393 |

The two that are left are off by up to 3.4%. Both hold a Kinesis stream, for which the separate bill had missed a rule
of AWS that Stackweight follows.

### Google Cloud

The same idea, on 29 December: a number draws a random system of 29 resource types in Iowa, Belgium or Mumbai, a writer turns
it into Terraform, and a second program works out the bill. That program imports nothing from Stackweight and reads none of
its catalog. The systems hold machines of ten families with Spot, GPUs and local disks, groups and disks in one zone
or several, Cloud SQL, Memorystore, clusters of both kinds, load balancers, networks, Cloud Storage in every class,
Pub/Sub, BigQuery, Cloud Run, functions, Filestore, Spanner, Bigtable and smaller services. A charge has to agree within 0.2%
or half a cent, a total within 2% or two cents, and one wrong charge fails the whole system. The systems had not been used
to find a fault, and both versions got the same ones.

| Systems | Number | Failed before, `a445a95e` | Failed now, `d12cf551` | Total within 2%, before | Total within 2%, now |
| --- | ---: | ---: | ---: | ---: | ---: |
| Only what the code alone costs | 300 | 140 | 0 | 272 | 300 |
| With usage figures, tiers and free amounts | 300 | 182 | 0 | 214 | 300 |

The largest causes: prices listed per second in one region and per hour in another, which made the memory of functions 3,600 times
too dear; the colder storage classes at a thirtieth of their price; every regional Spanner instance in Europe left out without a
word; and the price of a whole continent where a region has its own. All of them are fixed.

After more types were added, 300 other systems were tried on commit `f1fca869`, and none failed. The types added later are
checked by worked examples and are not in this round.

What it doesn't show:

- Both programs read the same price rows, from Google's [public SKU page](https://cloud.google.com/skus) as it stood on 28 and
  29 December 2026. A mistake in that list would not show.
- Traffic between places, discounts for committed use, groups that scale and the lower price of data that BigQuery keeps for long
  are not in it.
- Machines of the C3 and C3D families with local disks, and the G4, A4 and X4 families, are shown as unknown. Spanner in several regions
  and the data cache of Cloud SQL have no price, with the reason.

### The NAT gateway fix

The largest known miss in the costs of a load was this one. A private server that reached S3, SQS, DynamoDB or another
region through a NAT gateway paid nothing for each GB in the gateway, unless the step named it with `via`. And the way to
a gateway in another zone was charged in one direction only. Both were fixed on 28 December, in commit `771860e6`, and
tried on new random AWS systems:

| Check | Cases | Failed before, `36bbe423` | Failed now, `771860e6` |
| --- | ---: | ---: | ---: |
| Costs of the traffic, in three regions | 150 | 93 | 0 |
| The same in six more regions | 150 | 93 | 0 |

These 300 cases are not part of the 27,316. They are stricter: a step that doesn't name its gateway was left out of the
count there. What 50 reads of 40 KB a second from a private server cost in a month:

| Example | Before | Now |
| --- | ---: | ---: |
| AWS, S3 through a NAT gateway | $156.13 | $376.41 |
| Azure, Blob Storage through a NAT Gateway | $173.30 | $393.58 |

Azure was checked with tests by hand and with this example, not with random systems.

### What the cost checks don't cover

- **Google Cloud** as its Billing API gives it. The tests use the figures of the public SKU page, read on 28 and
  29 December 2026, because the API needs a key. For your own estimates, give Stackweight a key: the API is Google's official
  price list and the one that `stackweight prices fetch gcp` reads.
- **Scaling costs** were compared with a range and not with one figure, because a group follows its load with a delay.
- **Your own bill** also has taxes, support plans and private terms. [Pricing gaps](../reference/pricing-gaps.md)
  lists what stays open.
- **AWS and Azure, not checked at all:** transit gateways and peering, a content delivery network in the path of a load, the
  cost of autoscaling on Azure, Aurora Serverless, and step scaling policies.

## Load

### How a simulator checks the load model

Stackweight works out response times and limits with formulas. The simulators use none of them. They are programs in
which each request is a small script that takes its turn: it arrives at a random moment, waits for a CPU, asks a cache,
waits for the database, and is counted when it is answered. They import nothing of the load model. This is one request
of the system "a cache before a database":

```python
def request() -> Program:
    born = world.now
    yield world.random.choice(api).work(world.draw(work, 1))
    yield world.sleep(world.draw(look, 0.5))
    if not store.get(key := store.key()):
        yield db.work(world.draw(query, 1))
        store.put(key)
    counted.answered(born, world.now)
```

The autoscalers are played as well, each written from the documentation of its platform. The one for pods reads its
metrics every 15 seconds, at a moment that nobody can know, so it starts at a random one:

```python
def begin(self) -> None:
    """Start the metrics server's scrapes and the controller's loop, each every 15 s."""
    world = self.fleet.world
    self.spent: dict[int, tuple[float, float, int]] = {}
    world.at(world.now + world.random.random() * 15, self._scrape)
    world.at(world.now + world.random.random() * 15, self._sync)
```

Every system is played several times with other random numbers. Two plays of the same system differ too, and a table
below says by how much.

### Shapes of systems under steady load

Random systems of twelve shapes, between 30% and 93% of what they carry. "Half / nine in ten" says: half of the figures
are off by less than the first number, nine of ten by less than the second.

| Shape | Average: before | after | today | 95th percentile: before | after | today |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A cache before a database | 0.8% / 4.9% | 0.8% / 4.9% | 0.9% / 3.8% | 2.5% / 9.6% | 1.6% / 5.8% | 1.5% / 5.4% |
| Workers that take messages from a queue | 2.7% / 22% | 1.4% / 13% | 1.7% / 6.6% | 16% / 41% | 9.8% / 33% | 4.2% / 34.1% |
| Limit on requests at once, connection pool, database | 1.4% / 12% | 1.5% / 6.1% | 1.5% / 5.4% | 2.7% / 20% | 2.2% / 9.0% | 2.3% / 8.1% |
| Calls side by side | 0.2% / 1.6% | 0.2% / 1.5% | 0.3% / 1.1% | 1.1% / 6.9% | 1.0% / 8.0% | 1.0% / 6.5% |
| Functions with cold starts | 1.4% / 2.8% | 1.4% / 2.8% | 1.4% / 2.7% | 1.7% / 2.3% | 1.7% / 2.3% | 1.9% / 2.4% |
| Pods with a CPU limit | 20% / 52% | 2.9% / 12% | 1.3% / 7.2% | 31% / 68% | 3.4% / 12% | 4.0% / 14.1% |
| A database with read copies | 0.7% / 3.0% | 0.7% / 3.0% | 0.8% / 2.2% | 4.0% / 11% | 3.4% / 8.6% | 3.4% / 8.7% |
| Rate limit and retries | 0.2% / 0.4% | 0.2% / 0.4% | 0.2% / 0.4% | 0.2% / 0.6% | 0.3% / 0.7% | 0.2% / 0.7% |
| Many light and a few heavy requests | 1.6% / 10% | 1.6% / 10% | 1.6% / 7.5% | 15% / 45% | 3.2% / 16% | 2.8% / 13.5% |
| A cache between two services | not recorded | not recorded | 1.1% / 10.6% | not recorded | not recorded | 1.7% / 13.2% |
| Three deployments on two clouds | not recorded | not recorded | 0.4% / 3.6% | not recorded | not recorded | 1.5% / 5.7% |
| Programs with one event loop | not recorded | not recorded | 1.6% / 6.8% | not recorded | not recorded | 3.5% / 13.9% |

The first two pairs of columns are the same 300 systems of each shape, judged on 25 December before and after the
first work on the load model (commits `4c5c9786` and `369de625`). The last ones are 40 other, new systems of each shape,
played on 27 December with commit `accea9fb`. With 40 systems, "nine in ten" hangs on four of them.

What breaks first, and at which load:

| Shape | Named right: before | after | today | Most it carries, off by: before | after | today |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A cache before a database | 100% | 100% | 100% | 0.0% / 0.9% | 0.0% / 0.9% | 0.0% / 0.7% |
| Workers that take messages from a queue | 100% | 100% | 100% | 0.5% / 1.4% | 0.5% / 1.5% | 0.5% / 1.7% |
| Limit on requests at once, connection pool, database | 92% | 97% | 100% | 0.7% / 6.0% | 0.6% / 1.5% | 0.5% / 2.1% |
| Calls side by side | 100% | 100% | 100% | 0.4% / 1.0% | 0.4% / 1.0% | 0.4% / 0.8% |
| Functions with cold starts | 100% | 100% | 100% | 9.4% / 25% | 0.2% / 0.6% | 0.2% / 0.6% |
| Pods with a CPU limit | 100% | 100% | 100% | 0.4% / 0.9% | 0.4% / 0.9% | 0.5% / 1.0% |
| A database with read copies | 99% | 99% | 98% | 0.4% / 1.0% | 0.4% / 1.0% | 0.6% / 1.1% |
| Rate limit and retries | 100% | 100% | 100% | 0.0% / 0.0% | 0.0% / 0.0% | 0.0% / 0.0% |
| Many light and a few heavy requests | 100% | 100% | 100% | 0.6% / 1.6% | 0.6% / 1.6% | 0.7% / 2.0% |
| A cache between two services | not recorded | not recorded | 90% | not recorded | not recorded | 0.6% / 9.0% |
| Three deployments on two clouds | not recorded | not recorded | 92% | not recorded | not recorded | 0.5% / 2.9% |
| Programs with one event loop | not recorded | not recorded | 100% | not recorded | not recorded | 0.3% / 1.1% |

Two plays of the simulator itself differ in the average, for nine systems in ten, by up to 15.1%.
The last three shapes were added after the first comparison.

### When the load jumps

"Same verdict" means that both say requests fail, or both say that none does. The first two columns of each figure are
300 systems on 25 December, the last 40 new ones on 27 December, as above.

| Load that jumps | Same verdict: before | after | today | Worst average, off by: before | after | today | Back to normal, off by: before | after | today |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Servers in a group | 98% | 98% | 98% | 3.0% / 30% | 2.9% / 29% | 2.8% / 8.4% | 15 s / 45 s | 15 s / 45 s | 30 s / 45 s |
| Workers that follow a queue | 100% | 100% | 100% | 124% / 229% | 11% / 40% | 9.1% / 26.7% | 30 s / 60 s | 15 s / 45 s | 15 s / 30 s |
| Pods in an autoscaler | 93% | 94% | 98% | 27% / 50% | 23% / 86% | 16.8% / 47.0% | 30 s / 45 s | 30 s / 60 s | 0 s / 15 s |
| An emptied cache | 90% | 93% | 100% | 100% / 100% | 65% / 92% | 9.7% / 41.6% | 728 s / 1,005 s | 120 s / 690 s | 30 s / 45 s |

Two plays of a jump differ a lot too. Measured on 100 systems of each kind, for nine in ten: 60% for pods, and 135% for
an emptied cache.

### Answers during a sudden spike

On 31 December 60 random groups got a load that jumps to between 2 and 6 times the usual within two minutes and stays there: 29
groups of pods, 6 of EC2, 7 of ECS, 11 of Azure and 7 of Google Cloud, with rules of their own. Each was played 20 times, every
time with other moments at which the platform looks at its metrics, and with three hours of its usual load before. None of them had
been used for the work. The first column is commit `6da728c1`, from before the work on spikes, the second `8076c128` of 30 December, and
the third the change that this page came with. The simulator is the same in all of them.

A play is cut into half minutes, and those in which Stackweight says the same are taken together, up to ten minutes. Counted are
the moments with a queue, in the plays or in what Stackweight says. The queue is there in 47 of the 60 groups.

| 95th percentile while there is a queue | `6da728c1` | `8076c128` | Now |
| --- | ---: | ---: | ---: |
| Plays inside the range, on average | 32% | 77% | 80% |
| Moments with at least half of the plays inside | 135 of 408 | 324 of 379 | 330 of 382 |
| Moments with at least eight of ten inside, which is the aim | 92 of 408 | 238 of 379 | 266 of 382 |
| High end of the range over its low end, median | 1.7 | 1.9 | 2.0 |
| The same for eight of ten plays | 1.4 | 1.5 | 1.5 |
| The figure itself is within 15% of the middle play | 115 of 408 | 244 of 379 | 259 of 382 |
| Off by, half of the moments | 32% | 10% | 9% |
| Half minutes up to 90% load that are within 15% | 4,236 of 4,440 | 4,360 of 4,440 | 4,360 of 4,440 |

The same by the part of the spike:

| Plays inside the range | `6da728c1` | `8076c128` | Now | Width now | Width of the plays |
| --- | ---: | ---: | ---: | ---: | ---: |
| In the first minute | 46% | 75% | 78% | 2.0 | 1.7 |
| While the load waits for new instances | 43% | 87% | 92% | 1.8 | 1.4 |
| In the minutes in which the first ones join | 17% | 72% | 79% | 2.6 | 2.0 |
| After that, while more are added or the queue is worked off | 29% | 76% | 76% | 2.1 | 1.4 |

In 56 moments the high end is more than ten times the low end. Some are groups that have an instance more or less by chance when the
load rises. In others a queue comes to its end, and whether that is half a minute earlier or later is the difference between a second and a
minute. Without these moments 79% of the plays are inside.

Earlier versions of this page had other figures, for other groups. Their plays began with a new group a quarter or half an hour before the
spike, while Stackweight takes a load that has been there for hours, so some groups had not grown yet that had to. Before that, plays ended
with the load, and requests that were still running then were left out, which are the slowest ones. The load goes on for 5 to 30 minutes now
after the last moment that counts.

Google doesn't say how old the figures are that its autoscaler acts on. In every second play of its groups they are used at once, in the
others a minute later. Stackweight assumes 30 seconds.

What still misses, the largest first:

- **The end of a queue.** The fullest of the old instances is done last, and the model follows an average one, so its queue ends up to half
  a minute early. A range that allows for it holds nine more of a hundred plays, but is almost twice as wide, so it was left out.
- **Pods in the minute in which the first new ones join.** Which of them are ready, and in which order, differs from play to play.

### Six matrices of named combinations

The matrices make sure that nothing is forgotten: every kind of load at every level, every shape of system, every
format on every cloud, every way to fail. Each combination has a name and an expectation from outside the program.
[Every combination](matrices.md) with its result before and now is on a page of its own.

![Bars with the share of combinations that are right in each of the six matrices, before and now. Now it is all of them.](charts/matrices-light.svg#only-light)
![Bars with the share of combinations that are right in each of the six matrices, before and now. Now it is all of them.](charts/matrices-dark.svg#only-dark)

| Matrix | Combinations | Before | Now |
| --- | ---: | ---: | ---: |
| 1. Loads over time, from none to three times too much | 72 | 58 | 72 |
| 2. Shapes of systems | 68 | 59 | 68 |
| 3. Formats and clouds | 66 | 51 | 66 |
| 4. When things go wrong | 79 | 63 | 79 |
| 5. Versions and comparisons | 61 | 52 | 61 |
| 6. Stacks that scale and share their load | 60 | 10 | 60 |
| **All** | **406** | **293** | **406** |

**In version 1.0.2** one of the 406 is off: "pods under a spike, room enough". A change that went in after the count
above put its highest average response time 25.9% over the simulated one, where that combination allows 25%. It is
fixed for the next version, at 13.2%.

"Before" is commit `164dc0ef` of 25 December for the first five, as written down at the first run, and `31883212` of 26
December for the sixth. "Now" is commit `accea9fb` of 27 December. Only the 19 combinations of matrix 5 that need a
database were not repeated that day: their "now" is from 26 December. A check in these matrices looks like this, and a
combination passes when all of its checks do:

```python
def within(
    what: str, found: float, wanted: float, share: float, source: str, least: float = 0.0
) -> Check:
    """Check that ``found`` is off by at most ``share`` of ``wanted``, or by ``least``."""
    ok = math.isfinite(found) and abs(found - wanted) <= max(share * abs(wanted), least) + 1e-12
    off = f" ({100 * (found / wanted - 1):+.1f}%)" if wanted else ""
    return Check(what, ok, _text(found) + off, f"{_text(wanted)} ± {100 * share:.0f}%", source)
```

### Random stacks that scale

A generator draws a cloud, two to five parts that call each other, their sizes, their scaling rules, how long an
instance takes to start, and a load over time with a step, a ramp, a spike or two peaks. It writes real Terraform,
CloudFormation, Bicep or Kubernetes code, which Stackweight reads like anyone's. The simulator gets the drawn numbers and
never sees what Stackweight read. For a system of web servers that hand work to a queue, that gives:

| Check | Stackweight | Simulator |
| --- | ---: | ---: |
| Requests that come in | 22,830 | 22,780 |
| Most web servers | 3 | 3.25 |
| The first one added serves after | 822 s | 784 s |
| Web servers over time | 63 of 63 minutes as played | |
| Average response time | 330 ms | 320 ms |
| 95th percentile | 1,062 ms | 999 ms |
| Cost of the time | $0.31 | $0.31 to $0.34 |

60 random groups that nobody had used for a fix, given to both programs:

![Bars with the share of 60 random groups that are right in each check, before and after. All checks but one got better.](charts/groups-light.svg#only-light)
![Bars with the share of 60 random groups that are right in each check, before and after. All checks but one got better.](charts/groups-dark.svg#only-dark)

| What is compared | Before, `31883212` | Now, `32d6e06a` |
| --- | ---: | ---: |
| **Every check right** | **28 of 60** | **55 of 60** |
| Instances over time | 43 of 60 | 60 of 60 |
| Most instances | 46 of 60 | 60 of 60 |
| Average, up to 90% load | 57 of 60 | 60 of 60 |
| 95th percentile, up to 90% load | 56 of 60 | 60 of 60 |
| Share of requests that fail | 60 of 60 | 60 of 60 |
| Cost of the time, within 2% | 22 of 33 | 32 of 33 |
| Moment at which the first added instance serves | 49 of 50 | 46 of 50 |

And 60 random groups behind a load balancer, with the average and the 95th percentile both within 15%: 49 before, 51 now.
Both commits are of 26 December, and the simulators were the same in both columns.

### The last large round

Before 1.0.2 was closed, 2,284 random setups that nobody had seen were played once, on commit `4f38461a`. 2,114 of them,
93%, were right in every check. The first round of the same kinds stands beside them.

!!! warning "These two columns are not a clean before and after"
    The systems differ between the rounds, and so do their numbers. The simulators were corrected in between as well as the
    program, and four of the first results are from after 50 fixes. A setup that missed was played more often before it
    counted as a miss, and one that passed was not, which makes the shares a little too good.

| Kind | First round | Last round |
| --- | ---: | ---: |
| Single groups that scale * | 74 of 92 (80%) | 148 of 156 (95%) |
| Whole systems | 28 of 52 (54%) | 64 of 88 (73%) |
| The same system said another way | 3 of 31 (10%) | 2 of 30 (7%) |
| Load balancing, steady | 197 of 221 (89%) | 179 of 200 (90%) |
| Load balancing, uneven shares | 200 of 225 (89%) | 198 of 200 (99%) |
| Load balancing, clients that stay | 18 of 25 (72%) | 79 of 100 (79%) |
| Load balancing, instances that join, leave and die | 100 of 165 (61%) | 78 of 100 (78%) |
| Settings of balancers, read from code | 1,344 of 1,600 (84%) | 95 of 100 (95%) |
| Rules that hold for any load | 232 of 269 (86%) | 300 of 300 (100%) |
| An autoscaler on its own | 321 of 342 (94%) | 300 of 300 (100%) |
| Tables and streams | 243 of 300 (81%) | 144 of 150 (96%) |
| Read replicas and cache shards * | 115 of 120 (96%) | 131 of 150 (87%) |
| Lambda * | 109 of 120 (91%) | 148 of 150 (99%) |
| Spanner, Bigtable, SQL pools, Azure units, Aurora capacity * | 107 of 120 (89%) | 153 of 160 (96%) |
| Cloud Run * | 2 of 120 (2%) | 95 of 100 (95%) |

Rows marked with * had their first round after 38 to 50 fixes. "The same system said another way" is the strictest
test: one group is written as two halves, and every figure has to stay the same up to rounding. Most figures move by
a few percent. In 3 of the 30 systems the share of requests that fail changed a lot, in the worst from 8% to 46%. Two
of the 28 misses ran into a time limit.

A whole system counts only when each of its 13 or so checks is right. Seen one by one, they say more about what to
trust:

![Bars with the share of whole systems that are right, in the first and the last round, for every check at once and for each check. Every check at once went from 54% to 73%. The share of requests that fail and the most messages waiting went down.](charts/systems-light.svg#only-light)
![Bars with the share of whole systems that are right, in the first and the last round, for every check at once and for each check. Every check at once went from 54% to 73%. The share of requests that fail and the most messages waiting went down.](charts/systems-dark.svg#only-dark)

| Check | First round, `0716d5ed` | Last round, `4f38461a` |
| --- | ---: | ---: |
| What fails first | 17 of 17 | 43 of 43 |
| When it begins to fail | 17 of 17 | 43 of 43 |
| Nothing breaks where nothing should | 11 of 11 | 12 of 12 |
| Average, up to 90% load | 51 of 52 | 82 of 85 |
| 95th percentile, up to 90% load | 51 of 52 | 80 of 85 |
| Most instances | 122 of 125 | 188 of 198 |
| Instances over time | 120 of 125 | 192 of 198 |
| Share of requests that fail | 49 of 52 | 79 of 86 |
| Cost of the time | 20 of 37 | 56 of 63 |
| Most messages waiting | 14 of 15 | 8 of 10 |

After this round one more fault was fixed, and the same 88 systems were played again: 66 were right instead of 64. That
isn't an unseen result any more, because two of these systems showed the fault.

### Load tests that others published

Two publications describe their system well enough to build it again.

**An SAP ERP system** with two CPUs and users who think for 10 seconds, in
[Rolia, Casale and others, 2009](https://www.doc.ic.ac.uk/~gcasale/content/pdfs/valuetools09erp.pdf). The paper gives the
CPU time of each kind of work. What it doesn't explain at ten users is taken as a fixed wait, so that point fits by
construction.

| Users | 6 processes: measured | Stackweight | 3 processes: measured | Stackweight |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 142 ms | 143 ms (0%) | 142 ms | 143 ms (+1%) |
| 50 | 152 ms | 146 ms (-4%) | 155 ms | 149 ms (-3%) |
| 75 | 157 ms | 154 ms (-2%) | 164 ms | 159 ms (-3%) |
| 100 | 165 ms | 167 ms (+1%) | 191 ms | 177 ms (-7%) |
| 150 | 210 ms | 220 ms (+5%) | 320 ms | 239 ms (-26%) |
| 175 | 293 ms | 284 ms (-3%) | 473 ms | 335 ms (-29%) |

**The most requests a web server answers**, by number of CPUs, in [NGINX's own
test](https://blog.nginx.org/blog/testing-the-performance-of-nginx-and-nginx-plus-web-servers). Stackweight gets the
result with one CPU and the speed of the network cards.

| Over HTTPS | CPUs | Measured, a second | Stackweight is off by |
| --- | ---: | ---: | ---: |
| 1 KB | 2 | 85,139 | -6% |
| 1 KB | 4 | 178,395 | -10% |
| 1 KB | 8 | 359,576 | -11% |
| 1 KB | 16 | 690,329 | -7% |
| 1 KB | 32 | 1,207,959 | +7% |
| 100 KB | 4 | 19,355 | 0% |
| 100 KB | 16 | 77,427 | 0% |
| 100 KB | 32 | 90,430 | +8% |

"Before" was not recorded for these two.

With three processes and many users Stackweight is far too low, and why is not known.

### A real application

[`tools/realism`](https://github.com/morpheuslord/stackweight/tree/main/tools/realism) runs a small application in
containers: an API, PostgreSQL and Redis, each with a CPU limit. One quiet run measures what a request costs. Those two
or three figures are all that Stackweight is told. It then says at which load each system is full and how long answers
take on the way there, and a load generator finds out.

| System | Full at: predicted / measured, 25 December | 26 December | Load | Average: predicted / measured, 26 December | 95th percentile |
| --- | ---: | ---: | ---: | ---: | ---: |
| CPU of the API | 200 / 189 and 200 / 192 a second | 188 / 188 | 50% | 11 / 10 ms | 23 / 20 ms |
|  |  |  | 70% | 15 / 13 ms | 35 / 32 ms |
|  |  |  | 84% | 25 / 23 ms | 65 / 60 ms |
| CPU of the database | 75 / 86 and 102 / 90 | 65 / 69 | 51% | 43 / 44 ms | 97 / 111 ms |
|  |  |  | 88% | 138 / 291 ms | 408 / 1174 ms |
| Connection pool | 96 / 97 and 96 / 97 | 98 / 97 | 48% | 45 / 45 ms | 69 / 57 ms |
|  |  |  | 85% | 68 / 65 ms | 139 / 123 ms |
| A page: CPU, cache and query | 85 / 93 and 81 / 94 | 65 / 64 | 40% | 43 / 36 ms | 77 / 83 ms |
|  |  |  | 70% | 65 / 104 ms | 150 / 433 ms |

The part that is full first was named right every time. On 25 December, with the program of that day and other work on
the machine, the load at which it is full was off by up to 14%. On 26 December, on a quiet machine, it was off by 6% at
most.

The machine was a virtual one with four CPUs that changes its speed from one second to the next. That may be why the
database answered twice as slowly as predicted at 88% load, but it isn't proven. The application was not measured again
after the later changes of the load model.

### A real Kubernetes cluster

One cluster (k3s) ran two pods with an autoscaler, and the load jumped to four times the usual for some minutes. It
was measured twice, on a busy machine, on 26 December.

| Figure | First run: measured / simulator / Stackweight | Second run |
| --- | ---: | ---: |
| Average | 35 / 288 / 569 ms | 57 / 205 / 700 ms |
| 95th percentile | 134 / 2,209 / 840 ms | 338 / 1,523 / 979 ms |
| Requests that failed | 0 / 0 / 0% | 0 / 0 / 0% |
| Pods | never more than one apart | never more than one apart |

The number of pods is right, and that nothing fails is right. **The response times during the jump are far too high**,
in the simulator as well. For about 40 seconds the load asked for 105% of what two pods may use, so a few percent
decide whether a queue grows. This is not solved.

## Where it is still off

What each of these looks like in the program, and what you can do about it, is on the page
[What is missing](missing.md#costs-of-a-load).

Costs of a load:

- **SQS messages over 64 KB** count as one request each.
- **DynamoDB and Keyspaces with a scheduled change of their limits**: 3 cases were off, in one the cost was less than half
  of what it should be.
- **An S3 lifecycle rule that deletes data** stops the growth only for logs that the stack itself writes, so for other data later
  months come out too dear.
- **Cross-zone balancing that is set on the target group** and not on the load balancer isn't seen.

Load and scaling:

- **Two services in a row that each take a limited number of requests, before a full database.** Stackweight said that
  7% of the requests fail where 28% did.
- **The share of requests that fail** in an overload: right in 79 of 86 random systems.
- **Queue workers that grow in one jump after a spike**: too many workers and too long a queue.
- **Database replicas that follow a target**: 11 of 38 for RDS and 4 of 37 for Neptune were off, with a cost up to 37%
  too low.
- **Pods whose CPU stays just under the target of their autoscaler**: they are added late or not at all.
- **Containers with a CPU limit**: in 16 of 58 cases under steady load the response times were off, mostly too long, the
  95th percentile by up to 87%. With only 2 to 5 requests at once, three were said to break 11 to 32% sooner than they do.
- **Response times on Kubernetes while the load jumps**, as measured above.
- **Response times in a spike once the first new instances serve**: about half of the plays are inside the range. [The
  figures](#answers-during-a-sudden-spike).
- **Clients that stay with their instance**, when there are only a few of them: which instance gets most is luck.
- **What you don't describe isn't there**: locks, garbage collection, slow neighbours.

## Repeat it

From [a clone](../getting-started/install.md#from-a-clone). The random systems need no cloud account and no Docker.

```sh
# The examples, bills and whole stacks: about 15 seconds
uv run pytest packages/core/tests/realism

# Matrices 1 and 2, one line for each combination: about 3 minutes each
PYTHONPATH=packages/core/tests uv run python tools/realism/matrix.py --matrix load
PYTHONPATH=packages/core/tests uv run python tools/realism/matrix.py --matrix system

# Matrices 3 to 6: about 9 minutes
STACKWEIGHT_MATRIX=1 uv run pytest packages/core/tests/matrices

# New random systems of every shape; take another first number to get others
PYTHONPATH=packages/core/tests uv run python tools/realism/simulated.py --systems 20 --from 9100000

# The published load tests
uv run pytest packages/core/tests/timeline/test_published.py
```

The real application needs Docker and a machine that does nothing else for two and a half hours. [Its
guide](https://github.com/morpheuslord/stackweight/blob/main/tools/realism/README.md) says how to run it, the balancers
and the cluster. The generators of the random systems in every format and of the random stacks that scale are not in
the repository. What they found is: each fault has a test there.

---

*Work to make these figures more accurate is going on. The weak spots above come first, and this page will show the
new results.*
