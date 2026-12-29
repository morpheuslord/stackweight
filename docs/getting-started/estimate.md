# Estimate a stack's monthly cost

`stackweight estimate` says what a stack costs in a month, resource by resource, and which parts it
could not price. It uses the catalog's cost models and a price snapshot file per provider. It works
offline: prices come only from the snapshot files you give it, and a price is never taken from
another region.

The steps are:

1. Get a price snapshot for each provider the stack uses (`stackweight prices`).
2. Run `stackweight estimate` on the stack directory, a zip, or a `ParsedStack` file.
3. Add monthly figures that the code cannot say (stored bytes, requests, data out) in a usage file.

If you have a [load definition](../definitions.md), use `stackweight evaluate` instead. It works out
most of the figures of step 3 from what your users do. See [Evaluate load and
bottlenecks](load.md).

## Try it with the fixture prices

The repository has a test stack and a price file with made-up prices for it. Every SKU in
that file starts with `FIXTURE-`; do not use it for a real estimate.

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_dating_app.rows.jsonl \
  --out aws-fixture.jsonl.gz --source "fixture: made-up prices"

uv run stackweight estimate packages/core/tests/fixtures/stacks/terraform/aws_dating_app \
  --prices aws-fixture.jsonl.gz \
  --usage packages/core/tests/fixtures/usage/aws_dating_app.yaml
```

A warning names what the price file lacks. Then the table lists one line item per cost component, and
the totals:

```text
warning: the aws price file has no prices of AWSSecretsManager, so 1 charge is not in the total; add --service AWSSecretsManager to stackweight prices fetch aws
RESOURCE                                          COMPONENT                                           CATEGORY         QUANTITY  MONTHLY USD
adjustment.aws                                    AWS free allowance: CloudFront 1 TB data out        usage              200 GB       -17.00
...
aws_cloudfront_distribution.media                 data_out                                            usage              200 GB        17.00
...
aws_nat_gateway.a                                 hours                                               fixed            730 hour        35.04
...
module.logs.aws_cloudwatch_log_group.this["alb"]  ingestion                                           usage                1 GB         0.50
module.logs.aws_cloudwatch_log_group.this["alb"]  storage                                             usage      0.075 GB-month         0.00
module.logs.aws_cloudwatch_log_group.this["api"]  ingestion                                           usage               30 GB        15.00
...

Total: 338.60 USD per month
Range: 326.43 to 367.61 USD per month
  of which worked out: $0.50, between $0.00 and $10.04
Coverage: 99% of resources (6 priced, 5 with assumptions, 1 of them only in part, 26 free, 0 not priced, 0 excluded)
Not in the total: 1 charge has no price, on resources that are priced otherwise
Could save 8.00 USD per month: CloudFront Pro flat-rate plan for aws_cloudfront_distribution.media (15.00 instead of 23.00; not in the total)
Worked out, as nobody gave the figure:
  log_bytes_ingested_per_month of module.logs.aws_cloudwatch_log_group.this["alb"] ($0.50): Assumed: 1 GB of logs a month, as nothing in the code says what writes here
Not priced:
  aws_db_instance.main (aws.rds_managed_secret): price_not_found: AWSSecretsManager {productFamily=Secret} in eu-west-1
Prices: aws aws-20261226T172446Z-42590db34641
```

The `alb` log group has no usage figure in the fixture on purpose, so it shows how a
missing figure is [worked out](#figures-nobody-gave). The secret has no price because the made-up price file does not
hold one. "Could save" lists [cheaper settings and plans](#cheaper-ways-to-run-the-same-thing).
[Reading the result](#reading-the-result) explains the rest.

## Estimate your own stack

This is a stack in `./infra` that runs in AWS, in Ireland. Without a clone of the repository, leave
out `uv run`.

1. Check that the code can be read, and give the variables that have no value. The guide of each
   format says how, for example [Terraform](terraform.md#give-variables-their-values).

    ```sh
    uv run stackweight parse ./infra --out infra.json
    ```

2. Fetch the prices of your region. The table under [Which services to
   name](#which-services-to-name) says what to fetch for what. These five cover servers, disks, load
   balancers, databases, buckets, addresses and data transfer. They took half a minute and 23 MB.

    ```sh
    uv run stackweight prices fetch aws --region eu-west-1 --service AmazonEC2 --service AmazonRDS \
      --service AmazonS3 --service AmazonVPC --service AWSDataTransfer --out aws.jsonl.gz
    ```

3. Price the stack, with the same variables as in step 1:

    ```sh
    uv run stackweight estimate ./infra --prices aws.jsonl.gz
    ```

4. Read the list under "Not priced". `price_not_found` names a service to fetch, and `unknown_input`
   names a [usage figure](#usage-figures) or a value to give. [What the reasons
   mean](#what-the-reasons-mean) has them all.

## Price snapshots

A snapshot file is gzip-compressed JSON Lines: a header line (provider, source, creation
time, row count, SHA-256 of the rows) and one price row per line. `stackweight estimate`
checks the hash and row count before it uses any price. Give one file per provider.

### Fetch public list prices

```sh
uv run stackweight prices fetch aws --service AmazonEC2 --service AmazonS3 \
  --region eu-west-1 --out aws.jsonl.gz
```

```text
wrote aws.jsonl.gz: 371523 aws price rows
```

`fetch` reads the provider's public prices over HTTPS and needs no account with the provider:

| Provider | Read from | Needs |
| --- | --- | --- |
| `aws` | AWS Price List Bulk API | `--service` |
| `azure` | Azure Retail Prices API | `--service` |
| `gcp` | Cloud Billing Catalog API | `--service`, and an API key in the `GCP_PRICING_API_KEY` environment variable. The key is free: [how to create one](../deploy/komodo.md#google-cloud-prices) |
| `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `twingate`, `tailscale` | Their published pricing pages | Nothing more. Every service is read when you name none |

- **Region.** Name it as the provider does: `eu-west-1`, `westeurope`, `europe-west1`. Repeat
  `--region` for several. Prices that belong to no region, such as a DNS zone, always come along.
  Leave it out to keep every region. For every service the catalog prices, that is about five
  minutes for Azure and half an hour for AWS.
- **One file per provider.** A new fetch replaces the file, so name all the services each time. The
  file is written under a temporary name and moved into place when it is complete.
- **Age.** A snapshot does not change by itself. Fetch again when you want today's prices.
  `stackweight prices verify` says when a file was made.

### Which services to name

Name the services as the price list does. Most stacks need only a few of these.

| AWS | `--service` |
| --- | --- |
| EC2 instances, Auto Scaling groups, EKS nodes, EBS volumes, application, network and classic load balancers, NAT gateways | `AmazonEC2` |
| Public IPv4 addresses, VPC endpoints, transit gateways, VPN | `AmazonVPC` |
| Data out to the internet, between zones and between regions | `AWSDataTransfer` |
| RDS and Aurora | `AmazonRDS`, and `AWSSecretsManager` when RDS manages the password |
| ElastiCache, DynamoDB, OpenSearch | `AmazonElastiCache`, `AmazonDynamoDB`, `AmazonES` |
| S3, CloudFront | `AmazonS3`, `AmazonCloudFront` |
| CloudWatch logs, alarms and metrics | `AmazonCloudWatch` |
| Lambda, API Gateway, Step Functions | `AWSLambda`, `AmazonApiGateway`, `AmazonStates` |
| SQS, SNS, EventBridge | `AWSQueueService`, `AmazonSNS`, `AWSEvents` |
| ECS on Fargate, ECR | `AmazonECS`, `AmazonECR` |
| EKS clusters, and pods on Fargate | `AmazonEKS` |
| Route 53, WAF, KMS, Secrets Manager | `AmazonRoute53`, `awswaf`, `awskms`, `AWSSecretsManager` |

| Azure | `--service` |
| --- | --- |
| Virtual machines, scale sets, AKS nodes | `"Virtual Machines"` |
| Managed disks, storage accounts | `Storage` |
| Public IP addresses, private endpoints, peering | `"Virtual Network"` |
| Load Balancer, NAT Gateway, Application Gateway | `"Load Balancer"`, `"NAT Gateway"`, `"Application Gateway"` |
| Data out to the internet and between regions | `Bandwidth` |
| AKS clusters, Container Apps, Container Registry | `"Azure Kubernetes Service"`, `"Azure Container Apps"`, `"Container Registry"` |
| App Service, Functions | `"Azure App Service"`, `Functions` |
| Databases | `"SQL Database"`, `"Azure Database for PostgreSQL"`, `"Azure Database for MySQL"`, `"Azure Cosmos DB"`, `"Redis Cache"` |
| Service Bus, Event Hubs, Event Grid | `"Service Bus"`, `"Event Hubs"`, `"Event Grid"` |
| Front Door, DNS, Key Vault, Log Analytics | `"Azure Front Door Service"`, `"Azure DNS"`, `"Key Vault"`, `"Log Analytics"` |

| Google Cloud | `--service` |
| --- | --- |
| Machines, disks, external addresses, data out | `"Compute Engine"` |
| Load balancers, Cloud NAT, Cloud Armor, VPN | `Networking` |
| GKE clusters | `"Kubernetes Engine"` |
| Cloud SQL, Memorystore for Redis | `"Cloud SQL"`, `"Cloud Memorystore for Redis"` |
| Cloud Storage, BigQuery | `"Cloud Storage"`, `BigQuery` |
| Cloud Run, Cloud Run functions | `"Cloud Run"`, `"Cloud Run Functions"` |
| Pub/Sub, Cloud Logging | `"Cloud Pub/Sub"`, `"Cloud Logging"` |

An estimate names what is missing, so you need not know this in advance. This is the shop of the
[Terraform guide](terraform.md) with a file that holds only S3 prices:

```text
note: environment=production is not in use. Pick one with --env production.
warning: the aws price file has no prices of AmazonEC2, so 6 charges are not in the total; add --service AmazonEC2 to stackweight prices fetch aws
warning: the aws price file has no prices of AmazonRDS, so 4 charges are not in the total; add --service AmazonRDS to stackweight prices fetch aws
...
Not priced:
  aws_db_instance.main: price_not_found: AmazonRDS {databaseEngine=PostgreSQL, ...} in eu-west-1
  aws_instance.api[0]: price_not_found: AmazonEC2 {capacitystatus=Used, instanceType=t4g.small, ...} in eu-west-1
...
```

`evaluate` and `load` print the same warnings. `compare` doesn't: it names what has no price in its last
line. When the service is in the file and the price is still not found, the region or the machine type is
not in the provider's list. `prices verify` shows the services and regions of a file.

To have everything the catalog can price, let the script the releases use write the list. For AWS in
one region this is about 90 services, and took under a minute and 24 MB:

```bash
services=()
while read -r name; do
  services+=(--service "$name")
done < <(uv run python -I tools/ci/release_price_services.py aws)
uv run stackweight prices fetch aws --region eu-west-1 "${services[@]}" --out aws.jsonl.gz
```

It is in the repository, and takes `aws`, `azure` or `gcp`. Each
[release](https://github.com/morpheuslord/stackweight/releases/latest) also has AWS and Azure price
files of every region attached, from the day of the release. The AWS file is about 490 MB and slow to read, so for
AWS a file of your own region is the better choice.

### When a fetch fails

No file is left behind, and the exit code is 1. When the platform's prices come from pages, a price
that could not be read is left out with a warning, and the rest is written.

| Message | What to do |
| --- | --- |
| `.../AmazonEc3/current/region_index.json answered HTTP 404` | AWS has no service of that name. Names are case-sensitive |
| `no prices found for the services and regions given; nothing written` | Check the region, and for Azure the service name too |
| `the GCP price fetcher needs an API key (GCP_PRICING_API_KEY)` | Set the variable |
| `GCP services not found in the billing catalog: ...` | Check the name |
| `request to ... failed` | The host cannot be reached from here. Run the fetch on another machine and copy the file |

One wrong Azure name among several gives no message, because the others have prices. Nor does a wrong
region when a service, such as `AmazonS3`, also has prices that belong to no region. Run
`prices verify` on the file and check its lists of services and regions.

### Import price rows

`prices import` builds a snapshot from a JSON Lines file of price rows you prepared
yourself, one provider per file. Each line has the fields `provider`, `service`, `sku`,
`region`, `unit`, `usd_per_unit`, `term` (`on_demand`, `reserved` or `savings_plan`),
`attributes` and `effective_from`, and optionally `tier_start` and `tier_end`.
The fixture file above is an example.

### Check a snapshot

```sh
uv run stackweight prices verify aws.jsonl.gz
```

```text
aws.jsonl.gz: provider aws, 371523 rows, source 'aws-bulk-api', created 2026-12-25T16:37:19.633603+00:00, id aws-20261225T163719Z-8ecff9bc3a06
  services: AmazonEC2, AmazonS3
  regions: aws-other, eu-west-1
```

A file that cannot be used gives the reason, such as `error: aws.jsonl.gz is damaged: EOFError`, and
exit code 1.

### Several providers

Give one file for each:

```sh
uv run stackweight estimate ./infra --prices aws.jsonl.gz --prices cloudflare.jsonl.gz
```

A provider in the stack without a file gets a warning, `no price snapshot for cloudflare; its
resources are not priced`. The rest is priced. [Map everything outside the
stack](outside-services.md) is an example with six platforms.

## Usage figures

Some costs depend on how much is used: storage, requests, data out. The code does not say it. Without
a figure from you or from a load definition, the estimate works one out from the stack and says so.

### Figures nobody gave

A figure that nobody gave comes from what the stack holds (Amazon Macie watches its buckets, a
security service checks its resources), from what one resource writes to another (a trail's logs
to their bucket and log group, for as long as those keep them), or else from a stated light use. Under the
total stands what rests on such figures, with the lowest and highest cost to expect, and below that each
figure with its reason. The range of the total holds that lowest and highest cost:

```text
Total: 271.35 USD per month
Range: 262.85 to 440.54 USD per month
  of which worked out: $14.09, between $5.59 and $183.28
...
Worked out, as nobody gave the figure:
  security_checks_per_month of cloudformation.aws_securityhub_account.Hub ($8.28): Assumed: a hundred checks of the account and four of each resource of the stack, once a day
  stored_bytes of aws_s3_bucket.reports ($0.24): Assumed, light use: 10 GB stored
```

A reason that starts with "Assumed" holds a number that is Stackweight's own, not the provider's. When
the high end is far from the total, look for the figure with the largest cost and give the real one. Yours always
wins, and so does one from a load definition. A resource whose figure cannot be worked out is listed under
"Not priced" with the key it needs.

`worked_out_usage: false` in the [adjustments](#adjustments) switches this off: then every such
charge has no price until someone gives its figure.

### Give your own

Put the figures in a YAML or JSON file, by the resource's address and the key, and give it with
`--usage usage.yaml`:

```yaml
aws_s3_bucket.media:
  stored_bytes: 500 GiB          # keys about bytes also take size literals
  get_requests_per_month: 2000000
  put_requests_per_month: 200000
aws_lb.api:
  active_connections: 500
  new_connections_per_s: 20
  bytes_processed_per_month: 100 GiB
  rule_evaluations_per_s: 0
```

A key that ends in `_per_month` is the sum of the month and one that ends in `_per_s` is an average
per second. `stored_bytes` is the average over the month. Where to read them for a system that
already runs: the provider's console shows the size of a bucket, the connections of a load balancer
and the data out of a distribution.

- A size is a number of bytes, or a number with a unit: `500 GiB`, `200GB`, `1 TB`.
- An address with quotes or brackets is written as it is:
  `module.logs.aws_cloudwatch_log_group.this["api"]:`.
- A figure for an address that is not in the stack prints a warning. So does a key that no charge of
  the resource reads, with the key that was meant or those it takes: `no charge of aws_s3_bucket.media
  reads the usage figure stored_byte; did you mean stored_bytes?`
- `0` is a figure too. Use it for what you know is not used.
- All the keys of a type are in its cost model,
  `packages/core/src/stackweight/catalog/data/<provider>/costmodels/<type>.yaml`, and
  `manual_usage_keys.yaml` next to the providers says what most of them mean.

With a load definition, `stackweight evaluate` works out requests and data by itself, and `--usage`
fills in or replaces figures. See [Usage figures and the load](load.md#usage-figures-and-the-load).

## Adjustments

`--adjustments FILE` takes discounts, commitments, credits, the hours of the month, the range
multipliers and a display currency, in YAML or JSON:

```yaml
month_hours: 744
commitments:
  - {provider: aws, kind: savings_plan, coverage_pct: 50, term_years: 1, discount_pct: 27}
discount_pct: {aws: 10}
credits_usd: {aws: 100}
range_low: 0.7
range_high: 1.5
display: {code: EUR, usd_rate: 0.9, rate_date: 2026-12-01}
free_allowances: true
```

The file also takes [prices of your own](own-prices.md) for what has none.

Save it as `adjustments.yaml` and add it to the command with the fixture prices:

```sh
uv run stackweight estimate packages/core/tests/fixtures/stacks/terraform/aws_dating_app \
  --prices aws-fixture.jsonl.gz \
  --usage packages/core/tests/fixtures/usage/aws_dating_app.yaml \
  --adjustments adjustments.yaml
```

The lines and totals become:

```text
adjustment.aws                                    AWS credit                                          fixed             100 USD      -100.00
adjustment.aws                                    adjustment:discount                                 fixed        329.7702 USD       -32.98
...
aws_instance.api[0]                               instance_hours                                      fixed            744 hour        33.48
...
aws_instance.api[0]                               adjustment:savings_plan                             fixed            372 hour        -4.52
...
Total: 196.79 USD per month
Range: 186.26 to 214.35 USD per month
In EUR: 177.11 (167.63 to 192.91), converted at 0.9 on 2026-12-01
```

Each adjustment is a line item of its own, so the estimate shows what was taken off. The
range scales usage-based quantities by `range_low` and `range_high`.

| Key | Meaning |
| --- | --- |
| `month_hours` | Hours the stack runs in the month, 1 to 744. The default is 730, the average month. |
| `commitments` | Savings plans or reserved capacity, at most one of each `kind` per provider. |
| `discount_pct` | Percentage off per provider, taken after commitments. |
| `credits_usd` | Dollars of credit per provider in the month, taken last and never more than the bill. |
| `free_allowances` | Take off what every account gets free each month. On by default. |
| `worked_out_usage` | [Work out usage figures nobody gave](#figures-nobody-gave). On by default. |
| `range_low`, `range_high` | Usage multipliers of the low and high end of the range. |
| `display` | A second currency at a rate you give. |

### Commitments

`coverage_pct` is the share of the eligible compute hours the commitment covers. There are
two ways to say what it saves:

- **From the price list.** Leave `discount_pct` out. Stackweight looks for the committed rate
  of the same machine, with the `term_years` and `payment` given (`no_upfront`,
  `partial_upfront` or `all_upfront`). This works for AWS Reserved Instances (EC2, RDS,
  ElastiCache and others), AWS Compute Savings Plans on shared machines and Fargate, Azure
  reservations and savings plans, and Google Cloud's resource-based commitments, when the
  snapshot holds those rows. The server pulls the Savings Plans rates by itself; for a price file
  of your own add `--service AWSComputeSavingsPlan` to `stackweight prices fetch aws`. When the
  rows are not there, the line says `commitment_price_not_found` and nothing is guessed. Give
  `discount_pct` then.
- **From you.** Give `discount_pct`, the percentage the commitment takes off. Use this for the
  other AWS Savings Plans (one instance family, databases, SageMaker) and for Google Cloud's
  flexible commitments. The
  [Savings Plans page](https://aws.amazon.com/savingsplans/compute-pricing/) and the
  provider's console show the rate for your machine: `100 x (1 - committed rate / on-demand
  rate)`.

A commitment is paid for in every hour of its term, used or not. When nights, weekends or a
smaller fleet leave part of it idle, say how much is used with `used_pct` (100 unless set). The
provider's console shows the figure as the utilization of the plan or reservation. The unused
hours are then added to the bill at the committed rate. A plan that takes 27% off but is only
70% used costs more than it saves, and its line is above zero.

```yaml
commitments:
  - {provider: aws, kind: reserved, coverage_pct: 80, term_years: 1, used_pct: 90}
```

### Credits

A new AWS account gets up to 200 dollars of credit, a new Google Cloud account 300 dollars, and
startup or support programmes give more. Say how much of it falls in the month under
`credits_usd`. Stackweight does not guess, because a credit stops when it is used up or its
date passes.

### Free allowances

`free_allowances` (on by default) takes off what every account gets free each month, such
as CloudFront's first 1 TB and 10 million requests, the first 100 GB of internet egress and
the first million SQS requests. Each allowance is taken off once for the whole stack and
shows as its own negative line, `AWS free allowance: CloudFront 1 TB data out`, on
`adjustment.aws`. Set it to `false` when the cloud account already uses the allowances for
something else. The list, with each provider's source page, is in the catalog's
`free_allowances.yaml` files ([Catalog format](../reference/catalog.md#free-allowances)).

Volume tiers are also worked out for the stack as a whole, as providers bill them: two
instances that each send 6 TB to the internet are priced on 12 TB, so the second tier
applies. Such line items carry `tier_pool` with the summed quantity.

### Hours in the month

A month is 730 hours, the average of a year, so the yearly total is right. To compare with one
bill, set `month_hours` to that month's hours: 744 for 31 days, 720 for 30, 672 for February.
To price a stack that is switched off at night, give the hours it runs. Everything billed by the
hour follows the setting. Usage figures, stored data and monthly fees stay as they are.

### Currency

The display currency converts the totals at the rate you give; Stackweight does not look
exchange rates up.

## Figures it works out and figures it assumes

The estimate reads what the code says, then fills in what the provider does when the code says
nothing. An assumed value is marked as assumed with its reason; change it with a usage figure or
an override.

| Case | What is used |
| --- | --- |
| An argument is left out | The provider's documented default, with the page it comes from |
| `t3` and `t4g` instances without a CPU figure | No surplus CPU credits. Load definitions give the real figure when a script or action carries CPU work, or set `cpu_credit_vcpu_hours_per_month` |
| An old engine or Kubernetes version | Extended support is charged from the day it starts, compared with the day of the price snapshot |
| A NAT gateway without load definitions | Set `other_bytes_processed_per_month` for the data that goes through it |
| Google Cloud machines that run all month | The sustained use discount Google applies by itself, as its own line |
| An image read through `google_compute_image` | The operating system and licence of its `family` |

## Cheaper ways to run the same thing

Under "Could save" the estimate lists settings and plans that cost less for the same work. It
prices the resource again with each one, so the saving is worked out from the same price
snapshot. None of them changes the total.

| Offer | When |
| --- | --- |
| Valkey instead of Redis OSS | An ElastiCache cache on the Redis OSS engine |
| gp3 instead of gp2 | A gp2 volume or root volume of up to 1,000 GB |
| A version in standard support | An EKS cluster, database or search domain that pays extended support |
| A CloudFront flat-rate plan | The distribution's use fits a plan that costs less |
| An S3 gateway endpoint | S3 traffic goes through a NAT gateway |

## Reading the result

Each line of the table is one cost component of one resource, with its category:

| Category | Meaning |
| --- | --- |
| `fixed` | Billed for existing: machine hours, a load balancer, disk size |
| `usage` | Billed for what is used. These are the lines that need [usage figures](#usage-figures) |
| `hidden` | Costs that no resource in the code stands for: public IPv4 addresses, load balancer capacity units, root volumes, a managed password |

Lines on `adjustment.<provider>` take something off: free allowances, discounts and credits. A dash
means that the line has no price, and it is not in the total.

"Range" is the total with the usage-based lines at 0.7 and 1.5 times their quantity. When it equals
the total, no usage is priced.

Every resource ends up in one state:

| State | Meaning |
| --- | --- |
| `priced` | It has a price, for every charge or for some of them |
| `priced_with_assumptions` | Priced, but at least one input is an assumed value, not code |
| `free` | The catalog lists the type as free, or its cost is carried by its parent (a database standby, a root volume) |
| `unpriced` | Nothing it costs could be priced; the reason says why |
| `excluded` | Left out of the estimate |

A resource with a price for one charge and none for another, such as the hours of an endpoint without
its data, is priced in part: the coverage line counts it as "only in part", and the charge without a price is
under "Not priced".
Coverage is `(priced + priced_with_assumptions + free) / (total - excluded)`, and a priced resource
counts only for the share of its lines that have a price. So a total that leaves something out never
has a coverage of 1. The table rounds the percentage, and "Not in the total" says how many lines are missing.

### What the reasons mean

| Reason | What to do |
| --- | --- |
| `unknown_input: usage figure K is not set for A` | Add the key to the [usage file](#usage-figures) |
| `unknown_input: variable has no value: X` | Give the variable, as the guide of the format says |
| `region_unknown` | Give the region: a variable, in the provider's settings, or with `--region eu-west-1` |
| `price_not_found: S {...} in R` | Fetch service S for region R. See [Which services to name](#which-services-to-name) |
| `commitment_price_not_found` | Give the commitment's `discount_pct` |
| `not_published` | The provider publishes no such price. The message says what you can do |
| `no_cost_model` | This version cannot price the type. [Catalog coverage](../catalog/coverage.md) lists what it can, and [Contributing to the catalog](../catalog/CONTRIBUTING-CATALOG.md) says how to add one |
| `invalid_quantity`, `expression_failed`, `price_tiers` | Something is wrong with the input or the catalog. Please report it with the message |

`stackweight evaluate` lists the same reasons. In its JSON they are in `estimate.line_items`.

### In JSON

`--format json` holds the whole estimate, and `--out FILE` writes it to a file. Totals come by
category, provider and service, here read with [jq](https://jqlang.org/):

```console
$ uv run stackweight estimate ./infra --prices aws.jsonl.gz --format json --out estimate.json
$ jq '.totals' estimate.json
```

For the shop of the Terraform guide that is:

```json
{
  "by_category": {
    "fixed": "89.9340000000",
    "hidden": "5.2800000000",
    "usage": "0"
  },
  "by_provider": {
    "aws": "95.2140000000"
  },
  "by_service": {
    "AmazonEC2": "32.1440000000",
    "AmazonRDS": "63.0700000000"
  },
  "total_usd": "95.2140000000"
}
```

Every entry of `line_items` has its `quantity`, `unit_price_usd` and `monthly_usd`, the `price_skus`
and the `snapshot_id` the price came from, and `input_sources`, which says for each input whether it
came from the code, a default, an assumption or a usage figure. `coverage.unpriced_reasons` counts the reasons,
and `coverage.charges_without_price` the charges without a price on resources that are priced otherwise.
`coverage.left_out` names what the code asks for that could not be read or is not known, such as a
module in another folder, with `what`, `count`, `reason`, `file` and `line`.

The same stack, usage and snapshots always give the same JSON, byte for byte.

See the [command-line reference](../reference/cli.md#stackweight-estimate) for every option
and exit code.

## Next

- [Evaluate load and bottlenecks](load.md): let the load give the usage figures, and see what is full
  first.
- [Compare two versions](compare.md): what a change costs, before it is merged.
- [How cloud prices are built](../reference/pricing-model.md): every charge the estimate knows, with its
  source.
