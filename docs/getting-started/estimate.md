# Estimate a stack's monthly cost

`stackweight estimate` prices a stack with the catalog's cost models and a price snapshot
file per provider. It works offline: prices come only from the snapshot files you give it,
and a price is never taken from another region.

The steps are:

1. Get a price snapshot for each provider the stack uses (`stackweight prices`).
2. Optionally write a usage file with monthly figures (stored bytes, requests, data out).
3. Run `stackweight estimate` on the stack directory, a zip, or a `ParsedStack` file.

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

The table lists one line item per cost component, then the totals:

```text
RESOURCE                                          COMPONENT                                           CATEGORY         QUANTITY  MONTHLY USD
adjustment.aws                                    AWS free allowance: CloudFront 1 TB data out        usage              200 GB       -17.00
...
aws_cloudfront_distribution.media                 data_out                                            usage              200 GB        17.00
...
aws_nat_gateway.a                                 hours                                               fixed            730 hour        35.04
...
module.logs.aws_cloudwatch_log_group.this["alb"]  ingestion                                           usage                   -            -
module.logs.aws_cloudwatch_log_group.this["api"]  ingestion                                           usage               30 GB        15.00
...

Total: 338.10 USD per month
Range: 326.43 to 357.56 USD per month
Coverage: 97% of resources (7 priced, 3 with assumptions, 26 free, 1 not priced, 0 excluded)
Could save 8.00 USD per month: CloudFront Pro flat-rate plan for aws_cloudfront_distribution.media (15.00 instead of 23.00; not in the total)
Not priced:
  module.logs.aws_cloudwatch_log_group.this["alb"]: unknown_input: usage figure log_bytes_ingested_per_month is not set for module.logs.aws_cloudwatch_log_group.this["alb"]
  aws_db_instance.main (aws.rds_managed_secret): price_not_found: AWSSecretsManager {productFamily=Secret} in eu-west-1
Prices: aws aws-20261225T100949Z-f31ed8416e6f
```

The `alb` log group has no usage figure in the fixture on purpose, so it shows how a
missing figure is reported. The secret has no price because the made-up price file does not
hold one. "Could save" lists [cheaper settings and plans](#cheaper-ways-to-run-the-same-thing). Add `--format json` for the full estimate with the price SKU,
snapshot id and input sources of every line item.

## Price snapshots

A snapshot file is gzip-compressed JSON Lines: a header line (provider, source, creation
time, row count, SHA-256 of the rows) and one price row per line. `stackweight estimate`
checks the hash and row count before it uses any price. Give one file per provider.

### Fetch public list prices

```sh
uv run stackweight prices fetch aws --service AmazonEC2 --service AmazonS3 \
  --region eu-west-1 --out aws.jsonl.gz
```

`fetch` reads the provider's public price list over HTTPS: the AWS Price List Bulk API,
the Azure Retail Prices API or the GCP Cloud Billing Catalog API. GCP needs an API key in
the `GCP_PRICING_API_KEY` environment variable. Name every service the stack's cost models
use, as the provider names it (`AmazonEC2`, `Virtual Machines`, `Compute Engine`); the
[catalog coverage page](../catalog/coverage.md) lists the cost models. Leave out
`--region` to keep every region. AWS publishes one file per service and region, so a
large service such as `AmazonEC2` takes a while to download.

The snapshot is written to a temporary file and moved into place only when it is
complete. When nothing matches the services and regions given, no file is written and the
command exits with code 1.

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

prints the provider, row count, source, creation time, snapshot id, services and regions,
or the reason the file cannot be used.

## Usage figures

Usage-based components (storage, requests, data out) need monthly figures. Put them in a
YAML or JSON file keyed by resource address and usage key:

```yaml
aws_s3_bucket.media:
  stored_bytes: 500 GiB          # keys about bytes also take size literals
  get_requests_per_month: 2000000
aws_lb.api:
  new_connections_per_s: 20
```

The usage keys a type reads are listed in its cost model in the catalog. When a figure is
missing, the component is not priced and the "Not priced" list names the key to add. A
figure for an address that is not in the stack prints a warning.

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

With the stack above (`--adjustments adjustments.yaml`), the lines and totals become:

```text
adjustment.aws                                    AWS credit                                          fixed             100 USD      -100.00
adjustment.aws                                    adjustment:discount                                 fixed        329.7702 USD       -32.98
...
aws_instance.api[0]                               instance_hours                                      fixed            744 hour        33.48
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
| `range_low`, `range_high` | Usage multipliers of the low and high end of the range. |
| `display` | A second currency at a rate you give. |

### Commitments

`coverage_pct` is the share of the eligible compute hours the commitment covers. There are
two ways to say what it saves:

- **From the price list.** Leave `discount_pct` out. Stackweight looks for the committed rate
  of the same machine, with the `term_years` and `payment` given (`no_upfront`,
  `partial_upfront` or `all_upfront`). This works for AWS Reserved Instances (EC2, RDS,
  ElastiCache and others), Azure reservations, and Google Cloud's resource-based
  commitments, when the snapshot holds those rows. When it does not, the line says
  `commitment_price_not_found`; nothing is guessed.
- **From you.** Give `discount_pct`, the percentage the commitment takes off. Use this for an
  AWS Savings Plan, whose rate files are too large to keep in a snapshot (more than 300 MB
  for each region), and for Google Cloud's flexible commitments. The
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

Every resource ends up in one state:

| State | Meaning |
|---|---|
| `priced` | Every cost component has a price |
| `priced_with_assumptions` | Priced, but at least one input is an assumed value, not code |
| `free` | The catalog lists the type as free, or its cost is carried by its parent (a database standby, a root volume) |
| `unpriced` | A component could not be priced; the reason says why |
| `excluded` | Left out of the estimate |

Hidden-cost rules (public IPv4 addresses, load balancer capacity units, root volumes) add
line items in the `hidden` category without changing the resource's state. Coverage is
`(priced + priced_with_assumptions + free) / (total - excluded)`.

The same stack, usage and snapshots always give the same JSON, byte for byte.

See the [command-line reference](../reference/cli.md#stackweight-estimate) for every option
and exit code.
