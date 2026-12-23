# Pricing gaps

This page lists where Stackweight's estimate can differ from what a provider would bill. It
was written for 1.0.0.dev5; each gap now says whether it is fixed and in which way. Each gap
has a severity (how far it can move a typical estimate) and a fix. The
[pricing model](pricing-model.md) page explains the charges themselves.

Severity:

- **High**: can move a typical estimate by 5% or more.
- **Medium**: 1% to 5%, or more for some stack shapes.
- **Low**: under 1% for most stacks.

## Worked check: the realistic shop stack

The `aws_realistic` stack (`packages/core/tests/fixtures/stacks/terraform/aws_realistic`)
with `packages/core/tests/fixtures/definitions/aws_realistic.yaml`, evaluated against the
1.0.0.dev5 AWS snapshot filtered to ap-south-1:

```console
$ stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_realistic \
    --prices aws-ap-south-1.jsonl.gz \
    --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml --format json
```

The hand check recomputes each quantity from the definition (50,000 daily users, 730 hours a
month) and prices it with AWS's published on-demand rates for ap-south-1, applying the
always-free allowances an existing account gets. It comes to **$2,636.22**.

With 1.0.0.dev5 Stackweight gave **$2,633.81**: the totals agreed only because two gaps of
similar size cancelled out (CloudFront's origin transfer missing, +$115; the always-free
allowances not applied, -$128). With the fixes on this page Stackweight gives
**$2,772.03** a month (range $2,316.80 to $3,461.75) for month 1 of the stack. Line by line
it now matches the hand check except for two things outside this page: the always-free
allowances (gap 1, -$128 in the hand check) and two figures the definitions changed on
purpose (the bucket grows by its uploads, and backups and archived logs are derived instead
of given by hand).

| Line | dev5 | Now | Hand check | Why it moved |
| --- | ---: | ---: | ---: | --- |
| CloudFront | $1,219.13 | $1,334.34 | $1,210.72 | +$115.21: the 720 GB of uploads and request bodies sent to the origin at $0.160 (gap 2). The hand check also takes off the free 1 TB and 10 million requests (-$124, gap 1). |
| RDS primary (Multi-AZ) | $427.48 | $422.18 | $427.48 | +$0.40 for the Secrets Manager secret of `manage_master_user_password` (gap 11). -$5.70: backups are derived (gap 4): 200 GB plus 7 days of about 0.7 GB of writes is well inside the free allowance of the region's 400 GB of database storage, so $0 instead of the 60 GB the definitions used to give. |
| RDS read replica | $210.89 | $210.89 | $210.89 | |
| ElastiCache | $113.15 | $113.15 | $113.15 | |
| 4 API instances | $339.08 | $348.08 | $347.89 | +$5.91: the zone-b instances' legs to the zone-a NAT gateway for S3 and log traffic (gap 5). +$3.11: database and cache calls carry assumed bytes (gap 6); the database and cache sit in one of two zones AWS picks, so half of it crosses zones. |
| 2 worker instances | $164.72 | $170.33 | $170.09 | +$5.57: worker 1's leg to the NAT gateway for its S3 reads (gap 5); +$0.01 database calls (gap 6). |
| ALB | $45.50 | $45.51 | $45.50 | Capacity units hour by hour (gap 9): 2,595.7 LCU-hours instead of 2,594.1. |
| NAT gateway (hours) | $40.88 | $40.88 | $40.88 | |
| API log group | $40.21 | $40.03 | $36.86 | Archived storage derived (gap 4): 59.3 GB a month kept 30 days at an assumed 15% compression, 8.8 GB instead of the 15 GB given. The hand check takes off the free 5 GB (gap 1). |
| S3 | $27.88 | $41.80 | $27.88 | +$13.92: month 1 holds the starting 900 GB plus the month's 557 GB of originals and thumbnails (gap 4). The hand check priced the starting figure only. |
| Elastic IP | $3.65 | $3.65 | $3.65 | |
| SQS (both queues) | $0.81 | $0.81 | $0.41 | The first million requests are free (gap 1). |
| Worker log group | $0.41 | $0.38 | $0.41 | Archived storage derived (gap 4). |
| **Total** | **$2,633.81** | **$2,772.03** | **$2,636.22** | |

Next to the total the estimate now offers two cheaper ways to pay, not counted in it
(gaps 8 and 11): the **CloudFront Premium flat-rate plan** at $1,000 a month instead of
$1,334.34 of pay-as-you-go lines (saving $334.34), and an **S3 gateway endpoint** that takes
$60.92 of NAT processing off the gateway (plus the cross-zone legs to it).

Checks asked for by the owner of the stack:

- **Multi-AZ standby**: priced once, inside the primary's line, through the Multi-AZ rate.
  Nothing is dropped and nothing is counted twice.
- **EBS root volumes ($20.06) and public IPv4 ($7.30)**: counted once. They are part of the
  instance and load balancer lines and also listed under Hidden costs, which is a view of
  the same lines, not an addition. The derived root volume nodes show as free because the
  instance carries their cost.
- **Internet egress shows $0** because viewers are served by CloudFront, whose data out is
  on its own line, and origin fetches from the ALB and S3 to CloudFront are free, as AWS
  states. The only internet egress is 2.7 GB of mail and payment calls ($0.29, which the
  free 100 GB would cover).
- **Cross-zone** is now $14.58: $11.47 for the legs to the NAT gateway in the other zone and
  $3.11 for database and cache calls. ALB to targets in another zone is rightly free.
- **Tiers**: every quantity here falls in the first tier (CloudFront's first tier runs to
  10 TB).

**Tax** stays outside the engine: an account billed in India pays 18% GST on top.

**After the account-wide step (gaps 1 and 3, unreleased).** The same command gives
**$2,506.00** (range $2,092.20 to $3,151.24). Six free allowance lines take off $127.81:
CloudFront 1 TB data out $111.62 and 10 million requests $12.00, CloudWatch Logs 5 GB
ingested $3.35 and 5 GB stored $0.15, SQS's first million requests $0.40, and the 2.7 GB of
internet egress $0.29 (inside the free 100 GB). No quantity here crosses a tier boundary, so
the account-wide tiers change nothing for this stack. With CloudFront's charge for data sent
to the origin (gap 2, about +$115) and the cross-zone leg through the NAT gateway (gap 5,
about +$11.47) added, the estimate comes to about $2,632, 0.1% under the hand check; what is
left is the estimated cross-zone database and cache traffic (gap 6) and the managed secret
(gap 11). The hand check leaves out the free 5 GB of log storage ($0.15), which AWS lists as
its own allowance.

## Gaps

### 1. Always-free allowances are not applied (High for small and CDN-heavy stacks)

**Fixed (unreleased).** Each provider's `free_allowances.yaml` in the catalog lists the
always-free allowances with their scope, source page and the day it was read: for AWS
CloudFront (1 TB, 10 million requests), internet egress (100 GB), SQS and SNS (1 million
requests), CloudWatch Logs (5 GB ingested, 5 GB stored), Lambda (1 million requests,
400,000 GB-seconds), KMS (20,000 requests) and DynamoDB (25 GB, 25 read and write units, per
region); for Azure egress (100 GB), Functions (1 million executions, 400,000 GB-seconds) and
Log Analytics (5 GB); for Google Cloud Run (2 million requests, 180,000 vCPU-seconds, 360,000
GiB-seconds), Cloud Run functions (2 million invocations), Cloud Logging (50 GiB), Pub/Sub
(10 GiB) and Secret Manager (6 versions, 10,000 accesses). An account-level step after
pricing takes each off once and shows it as its own negative line. Where the price list
already carries the allowance as a free first tier (Azure, Google Cloud, SNS, DynamoDB),
that tier is replaced by the allowance, so it counts once per account instead of once per
line and region. The project setting "Apply free allowances" (on by default) turns it off.
Free tiers limited to a few US regions (Google Cloud's e2-micro and 5 GB of Cloud Storage),
CloudFront Functions and the new-account free tier or credits are not modelled.

The snapshot holds AWS's `Global` free rows (SQS's first million requests, CloudWatch's
5 GB), but the engine filters them out, and allowances that are not in the price list at all
(CloudFront's 1 TB and 10 million requests, the 100 GB internet egress allowance, Lambda's 1
million requests and 400,000 GB-seconds, KMS's 20,000 requests) are not modelled. A small
stack is overestimated by a large fraction; the shop above by $128.

**Fix**: add a `free_allowances.yaml` per provider (service, usage type pattern, amount per
month, scope: account, region or resource, source link) and an account-level step after
pricing that subtracts each allowance once from the matching lines, as a separate negative
line item so it stays visible. Make it a project setting (on by default; off for accounts
inside an organisation that already uses the allowance elsewhere).

### 2. CloudFront data sent to the origin is not priced (High for upload-heavy sites)

**Fixed.** `bytes_in_per_s` on a distribution maps to `bytes_to_origin_per_month`, priced by a `data_to_origin` component (`transferType: CloudFront to Origin`); Azure Front Door prices its edge-to-origin meter the same way. The component is left out when no bytes go to the origin.

`aws_cloudfront_distribution` prices data out to viewers and requests only. Request bodies
and uploads (POST and PUT) that CloudFront forwards to the origin are charged per GB
(`transferType: CloudFront to Origin`, $0.020 in the US to $0.160 in India). The shop's 720
GB of uploads and request bodies is $115 a month.

**Fix**: map `bytes_in_per_s` on a distribution to a new usage key `bytes_to_origin_per_month`
in `aws/usage_map.yaml`, and add a `data_to_origin` component filtering
`transferType: CloudFront to Origin`. The same applies to Azure Front Door's origin
transfer.

### 3. Tiers are applied per line, not per account (Medium, High at scale)

**Fixed (unreleased).** After pricing, line items on the same price (provider, region, SKU
and unit) are pooled; the tiers run once on the summed quantity and the cost is shared back
in proportion to quantity. Such items carry `tier_pool` (the summed quantity and the number
of items), and the cost range settles the pools again at its scaled quantities. A SKU is
already per region and, for CloudFront, per edge geography, and AWS internet egress from
every service in a region shares one SKU, so the pools follow the provider's tier scope.
Pools never span regions; only an allowance with account scope (AWS's 100 GB of free
egress) is shared across them.

`tiered_cost` runs on each line item's quantity. Providers apply volume tiers to the
account's total for a usage type: internet egress across every instance and service, S3
storage across buckets, CloudFront across distributions in one geography. With many small
lines every one starts at the most expensive tier, so large stacks are overestimated (for
example 50 TB of egress spread over 20 instances is billed at the first-tier rate instead of
dropping to $0.085). The free allowances in gap 1 sit at the bottom of those same tiers.

**Fix**: group priced components by provider, price SKU and region after pricing, run the
tiers once on the summed quantity, and share the result back across the lines in proportion
to their quantity. The settle step (`estimate/settle.py`) already re-runs tiers for the cost
range and is the natural place.

### 4. Stored data does not grow (High for stacks that keep what users upload)

**Fixed.** The load gives `stored_bytes_growth_per_month` where `bytes_stored` lands, and the estimate prices month N (scenario `load_inputs.month`, `evaluate --month`, a project setting; 1 by default) as the starting `stored_bytes` plus N months of growth. Log groups without a figure store ingestion x months kept (up to N) x an assumed 15%; RDS and Aurora backups without a figure are a full copy plus daily written data x retention, less the region's free allowance, shared by need.

S3, DynamoDB, log and backup storage use a fixed `stored_bytes` figure from the definition's
`usage` block. The load engine already computes `storage_bytes` growth per month from
`bytes_stored` operations, but no usage map turns it into a cost. The shop stores about 560
GB of new originals and thumbnails a month, so its S3 line is right for one month only:
after a year the bucket holds about 6.7 TB more and costs about $167 more a month.

**Fix**: map `storage_bytes` growth to the storage components and add a "month N" setting
(stored = starting figure + growth x N). For stores bounded by retention, derive the steady
state: log storage = ingested per month x retention in months x a compression ratio (an
assumed value, shown as such); backups = changed data x retention, minus the free allowance
of 100% of provisioned storage per region.

### 5. Cross-zone leg missing for flows through a NAT gateway to a regional service (Medium)

**Fixed.** `Router` adds the source-to-via leg for every relation with `via`, `to` or not.

`load/routing.py` adds a source-to-gateway flow for cross-zone pricing only when a relation
has `via` and no `to` (internet traffic). A relation with both, such as S3 or CloudWatch
Logs traffic through the NAT gateway, gets one flow from the instance to the service, and
`aws.cross_az_transfer` skips it because the target is a regional service. Instances in a
zone without a NAT gateway therefore pay no cross-zone charge on that traffic. The shop
misses $11.47 a month; a stack that pulls a lot from S3 through one NAT gateway misses $0.02
per GB.

**Fix**: in `Router`, when a relation has `via`, add the source-to-via leg whenever the zones
differ, whatever `to` is (the same code `_via_only` uses). Golden files for stacks with NAT
traffic will change.

### 6. Database, cache and service calls carry no bytes (Medium)

**Fixed.** `bytes_each` works on any counted operation, and database, cache and queue calls default to 2 KiB (reads) or 1 KiB, marked as assumed. When the provider picks a resource's zone, cross-zone transfer charges the expected share that crosses zones, also marked as assumed.

`db_read`, `db_write`, `cache_read` and `cache_write` are counts. With no byte size they make
no flow, so cross-zone transfer between app servers and a database or cache in another zone
is never priced, and NAT processing for calls to managed services is missed. For chatty
applications (large result sets, cache-heavy reads across two zones) this is tens to hundreds
of dollars a month.

**Fix**: let a relation give `bytes_each` (and `bytes_back`) for any operation, with catalog
defaults per operation (for example 1 KB per cache read, 2 KB per database read) shown as
assumed values, so cross-zone and NAT rules can price them.

### 7. Serverless compute-seconds are not derived from load (Medium)

**Fixed.** Functions get `avg_duration_ms` from their invocations' `latency_ms` (rounded up to 1 ms) or the `function_ms` routed to them; Cloud Run gets `instance_seconds_per_month` from its requests' time shared by an assumed quarter of `max_instance_request_concurrency`.

Lambda GB-seconds read `avg_duration_ms` and Cloud Run reads `instance_seconds_per_month`
from manual usage figures, even though actions declare `latency_ms` and `cpu_ms`. A
definition that routes work to a function prices its requests but not its duration.

**Fix**: map invocations and the action's `latency_ms` to `avg_duration_ms` (weighted by
rate), rounded up to 1 ms for Lambda, and to request-based instance seconds for Cloud Run
and Azure Functions, with a concurrency factor for Cloud Run.

### 8. CloudFront flat-rate plans are not offered (Medium)

**Fixed.** The catalog's `aws/plans.yaml` holds the plans with their source; the estimate lists the cheapest plan the usage fits under `alternatives` with its saving, outside the totals.

Pay-as-you-go is the only CloudFront model. For many sites a flat-rate plan (Pro $15,
Business $200, Premium $1,000) is cheaper and has no overage charge; for the shop it is
about $210 a month less.

**Fix**: after pricing a distribution, compare its pay-as-you-go total with the plans whose
allowances cover its requests and data, and show the cheapest as an alternative line
(`alternatives` already exists on line items). Keep the plan figures in catalog data with
their source.

### 9. Load balancer capacity units are averaged over the month (Low to Medium)

**Fixed** for the hourly sum and new connections: each hour of the time profile takes its largest dimension (load figures follow the hour, figures given by hand stay fixed), and new connections default to one per ten requests. Not done: counting rule evaluations beyond the first ten from the listener rules.

`aws.lb_capacity_units` takes the largest dimension of the monthly average. AWS bills each
hour on that hour's largest dimension, so spiky traffic costs more than the average. The
definition already has a `time_profile`; under the shop's profile the difference is under
1%, but for a site with a sharp evening peak and a connection-heavy night it can be 10% to
30% of the LCU line. The connection figures are also static usage figures that do not move
with load, and rule evaluations should count only rules beyond the first ten.

**Fix**: compute LCUs per hour of the time profile (24 values) and sum them; derive
`new_connections_per_s` from request rate and a keep-alive ratio when the definition does not
give it.

### 10. DynamoDB request units count operations, not units (Medium for DynamoDB stacks)

**Fixed.** Request units follow item size (`bytes_each` or the 2 KiB / 1 KiB default) and the relation's `consistency` (`eventual`, `strong`, `transactional`).

`db_read_per_s` maps to read request units one to one. A read unit covers 4 KB (strongly
consistent) or 8 KB (eventually consistent, half a unit per 4 KB); a write unit covers 1 KB.
Large items or transactional writes (two units each) are underestimated.

**Fix**: read an item size from the relation (`bytes_each`) and a consistency setting, and
compute units as `ceil(size / 4 KB)` per read and `ceil(size / 1 KB)` per write, doubled for
transactions.

### 11. Small charges implied by configuration (Low)

**Fixed** for the RDS-managed secret, the backup allowance (gap 4), CloudWatch metric and composite alarms, the Infrequent Access log class, and an S3 gateway endpoint offered as an alternative. Not done: a Valkey alternative for ElastiCache.

- `manage_master_user_password = true` on RDS creates a Secrets Manager secret ($0.40 a month
  plus calls).
- RDS backup storage is a manual figure; the free allowance (100% of provisioned storage in
  the region) is not derived.
- Interface VPC endpoints are priced per hour per zone only when declared; the S3 gateway
  endpoint saving above is not suggested.
- CloudWatch Logs ingestion assumes the Standard class; Infrequent Access costs half.
- ElastiCache prices Redis OSS nodes; Valkey nodes of the same size cost less, which is worth
  showing as an alternative.

**Fix**: one hidden-cost rule for managed secrets; derive the RDS backup allowance from the
region's total `allocated_storage`; add alternatives for log class and cache engine.

### 12. 730 hours in every month (Low)

Hourly charges use 730 hours. Real months are 672 to 744 hours, so a single month's bill
differs by up to 8%. The yearly total is right.

**Documented (unreleased)**, not made a setting. The 730 is written into about seventy
catalog quantities and into the load engine's seconds per month, and monthly usage figures
from definitions are already per month, so a calendar month setting would have to rescale
hourly and per-second charges but not those figures. The estimate guide and the pricing
model page say what a 28, 30 or 31-day month changes.

**Fix**: offer a calendar month setting for people who compare with one bill, once
quantities read the month length from one place.

### 13. Edge geography follows the stack's region (Low to High)

**Fixed.** Definitions, scenarios and project settings can give `viewers` (shares per place); CloudFront prices data out, requests and origin transfer per edge geography. Snapshots now hold every geography's edge rows in each region.

CloudFront and Front Door prices depend on where viewers are, not where the origin is. The
catalog prices a distribution with the edge geography of the stack's region (India for
ap-south-1). If most viewers are in North America or Europe, data out costs $0.085 a GB
instead of $0.109.

**Fix**: a definition setting for the viewer mix by geography (shares that add up to 1), and
one data out component per geography.

### 14. Commitments and discounts (Low, informational)

AWS Savings Plans rates are not in the snapshots, so only Reserved Instance terms can be
applied. Credits and the new-account free tier are out of scope. Taxes (GST, VAT, sales tax)
are out of scope too, though they add 18% for accounts billed in India.

A project can already set its own discount percentage per provider (an enterprise or
partner discount), shown as a line of its own after commitments and labelled as the
project's figure in the settings. A discount per service family is not offered: providers
negotiate them per contract, so the figure would have to come from the user line by line.

**Fix**: fetch the Savings Plans price list (`AWSComputeSavingsPlan`) into the snapshot; add
an optional tax percentage to project settings, shown as its own line.

## Azure and Google Cloud specifics

- **Azure inter-zone transfer** has no rule. Azure does not charge it at the time of writing;
  if that changes, add a flow rule like `aws.cross_az_transfer`.
- **Azure free allowances** (100 GB of egress, 5 GB of Log Analytics ingestion, Functions'
  1 million executions and 400,000 GB-seconds) are applied once per account (gap 1, fixed).
- **Azure managed disks** bill by size tier, not by GB: a 200 GB Premium SSD bills as a 256 GB
  P15. The cost model already rounds up to the tier. Transactions on Standard HDD and SSD
  disks (per 10,000) are not priced.
- **Google Cloud inter-zone transfer** is charged once, from the source zone, and
  `gcp.egress` prices it once: correct.
- **Google Cloud Logging** gives 50 GiB per project per month free; it is applied once per
  stack (gap 1, fixed). **Sustained use discounts** apply automatically to N1, N2 and similar
  families and are not applied, so Google estimates for always-on stacks run high.
- **Google Cloud NAT** uptime is charged per VM up to 32; the cost model reads a manual
  `vm_count` instead of counting the instances in the NAT's subnets.
