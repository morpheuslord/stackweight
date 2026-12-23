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
RESOURCE                                          COMPONENT                     CATEGORY         QUANTITY  MONTHLY USD
aws_cloudfront_distribution.media                 data_out                      usage              200 GB        17.00
...
aws_nat_gateway.a                                 hours                         fixed            730 hour        35.04
...
module.logs.aws_cloudwatch_log_group.this["alb"]  storage                       usage                   -            -
module.logs.aws_cloudwatch_log_group.this["api"]  storage                       usage         20 GB-month         0.60

Total: 341.45 USD per month
Range: 327.38 to 364.91 USD per month
Coverage: 97% of resources (7 priced, 3 with assumptions, 26 free, 1 not priced, 0 excluded)
Not priced:
  module.logs.aws_cloudwatch_log_group.this["alb"]: unknown_input: usage figure log_stored_bytes is not set for module.logs.aws_cloudwatch_log_group.this["alb"]
  aws_lb.api (aws.public_ipv4): unknown_input: known after apply: aws_subnet.public_a.id; known after apply: aws_subnet.public_b.id
Prices: aws aws-20261220T214510Z-f9b747dc0c9c
```

The `alb` log group has no usage figure in the fixture on purpose, so it shows how a
missing figure is reported. Add `--format json` for the full estimate with the price SKU,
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

`--adjustments FILE` takes discounts, commitments, the range multipliers and a display
currency, in YAML or JSON:

```yaml
discount_pct: {aws: 10}
commitments:
  - {provider: aws, kind: savings_plan, coverage_pct: 50, term_years: 1, payment: no_upfront}
range_low: 0.7
range_high: 1.5
display: {code: EUR, usd_rate: 0.9, rate_date: 2026-12-01}
free_allowances: true
```

Each adjustment is a line item of its own (`adjustment:discount`, for example), so the
estimate shows what was taken off. The range scales usage-based quantities by `range_low`
and `range_high`.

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

Months are 730 hours, the average of a year. A 31-day month bills about 2% more for hourly
charges and February about 8% less; the yearly total is right. The display currency converts the totals at the rate you give; Stackweight
does not look exchange rates up.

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
