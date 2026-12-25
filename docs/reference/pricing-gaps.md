# Pricing gaps

Where an estimate can still differ from the bill, what was closed and how, and what you can do
about the rest. This page describes Stackweight 1.0.2. The [pricing model](pricing-model.md)
explains the charges themselves, and [Accuracy](accuracy.md) shows how close the estimates come
to the providers' own examples.

An amount that is not known is never shown as zero. It shows as not priced, with the reason and
what to add.

## What is still open

| Gap | Effect on a typical bill | What you can do |
| --- | --- | --- |
| Taxes (GST, VAT, sales tax) | 0% to 27% on top; 18% for accounts billed in India | Add it to the total yourself. The estimate is before tax, as the providers' pages are |
| Support plans | From a few dollars to 10% of the bill | Add the plan under `services` in the [load definitions](../definitions.md) |
| AWS Savings Plans rates | Up to 72% off compute | Give the plan's `discount_pct` ([Commitments](../getting-started/estimate.md#commitments)). Reserved Instances are read from the price list |
| Spot prices on AWS | Up to 90% off | They change all day and are not in the price list. Price the on-demand machine, or give your average |
| Services sold on a contract (Looker, Apigee on a contract, Media CDN) | The whole service | Add your fee under `services` |
| Azure services outside the project's snapshot | Not priced until your snapshot holds them | Fetch them: `stackweight prices fetch azure --service "Container Registry" --region eastus --out azure.jsonl.gz` |
| Azure Database for MySQL past standard support | An extra charge per vCore | Microsoft lists no meter for it yet. The estimate names the version and leaves the charge as not priced |
| Google Cloud SQL, third year of extended support | Twice the extended support rate | The price list carries no separate price for it. The first rate is used |
| The free `e2-micro` machine and 5 GB of Cloud Storage in three US regions | Under 10 dollars a month | Exclude the resource in a scenario |
| New-account free tiers of 12 months | Small for a running system | Give what is left as [credits](../getting-started/estimate.md#credits) |
| Usage nobody described | Any | Write [load definitions](../definitions.md) or a usage file. Every missing figure is listed by name |

## Charges people miss

These charges are easy to overlook, because nothing in the code names them. Each one is in the
estimate, as a line of its own or on the resource that causes it.

| Charge | What happens |
| --- | --- |
| Public IPv4 addresses | AWS charges 0.005 dollars an hour for each one, also on load balancers, NAT gateways and idle ones. Azure and Google Cloud charge too |
| Extended support | An old version pays from the day standard support ends. EKS goes from 0.10 to 0.60 dollars an hour. RDS, Aurora, DocumentDB, ElastiCache, OpenSearch, Azure Database for PostgreSQL and Cloud SQL charge for each vCPU, node or hour. The dates are in the catalog and are compared with the day of the price snapshot |
| NAT gateways | Data through the gateway costs as much as the gateway itself after about 730 GB. Traffic to S3 counts unless there is a gateway endpoint |
| Traffic between zones | AWS and Google Cloud charge for it, also on the way to a NAT gateway in another zone |
| Load balancer capacity units | Each hour is billed on its largest dimension, so a peak costs more than the average suggests |
| CloudFront uploads | Data sent to the origin is billed, up to 0.160 dollars per GB from India |
| Surplus CPU credits | `t3` and `t4g` machines run in unlimited mode unless told otherwise and pay above their baseline |
| Azure disks | Billed by size step: 130 GB costs as much as 256 GB |
| Application Gateway | A minimum number of instances reserves capacity units, used or not. One instance reserves ten |
| Cosmos DB | A container without a throughput gets 400 RU/s, billed every hour |
| SQL Server and Windows licences | Billed by vCPU. Cloud SQL bills at least four |
| Route 53 Profiles, firewall endpoints, VPC encryption controls | From 0.15 to 0.75 dollars an hour: 110 to 550 dollars a month for one line of code |
| Dedicated hosts | The whole machine is billed, whatever runs on it |
| Minimum storage times | 30 to 365 days for the colder storage classes. Give the early deleted figure of the bucket or account for what is deleted sooner |

## Changes that have a date

| Date | Change | In the catalog |
| --- | --- | --- |
| 1 January 2027 | Cloud SQL for MySQL 8.0 starts to pay for extended support | Yes, by date |
| 1 February 2027 | Azure Database for PostgreSQL 14 starts to pay for extended support | Yes, by date |
| 1 February 2027 | AWS WAF changes its prices: an hourly price for each protected resource instead of the fees for web ACLs and rules | No. Until then today's prices are right; the model has to change on that day |
| 1 March 2027 | RDS and Aurora PostgreSQL 14 start to pay for extended support | Yes, by date |
| 27 March 2027 | EKS 1.35 leaves standard support | Yes, by date |

A charge with a date follows the day of the price snapshot, not today's date, so an old scan does
not change by itself.

## The fourteen gaps of 1.0.0

1.0.0 shipped with a list of fourteen known gaps. This is what became of them.

| Gap | State | How it works now |
| --- | --- | --- |
| 1. Always-free allowances | Closed | More than 50 allowances of the three clouds, each taken off once per account, region or resource as its own line. 1.0.2 adds Step Functions, alarms, dashboards, canaries, CodeArtifact, CodePipeline, X-Ray, Cognito, Cosmos DB's free tier and most of Google Cloud's |
| 2. CloudFront data to the origin | Closed | Priced per edge location; the same for Front Door |
| 3. Volume tiers per line | Closed | Tiers run on the account's total for a price |
| 4. Stored data that grows | Closed | Month N is billed on its average: the starting figure plus the growth up to the middle of the month. Logs and backups follow their retention |
| 5. Cross-zone leg to a NAT gateway | Closed | Charged for every route through a gateway in another zone |
| 6. Bytes of database and cache calls | Closed | 2 KiB for a read and 1 KiB for a write unless given, shown as assumed |
| 7. Serverless compute time | Closed | Worked out from the request's time and rate |
| 8. CloudFront flat-rate plans | Closed | Offered when one is cheaper |
| 9. Load balancer capacity units | Closed | Hour by hour. 1.0.2 counts the rules of the listeners and bills evaluations beyond the first ten |
| 10. DynamoDB request units | Closed | By item size and consistency |
| 11. Small implied charges | Closed | Managed secrets, backup allowance, alarms, log class, S3 endpoint. 1.0.2 offers Valkey instead of Redis OSS, gp3 instead of gp2, and versions in standard support |
| 12. 730 hours in every month | Closed in 1.0.2 | `month_hours` in the adjustments file, or Hours in the month in the project settings |
| 13. Where the viewers are | Closed | Shares per place; a CDN is priced by edge location |
| 14. Commitments and credits | Closed but for tax | 1.0.2 reads Google Cloud's committed rates, applies its sustained use discount, takes a percentage for any commitment the price list does not hold, and takes off credits. Tax stays outside |

## Corrections in 1.0.2

Checking against the providers' examples found prices that were wrong, not just missing. If you
compare with an earlier estimate, these can move it:

- **Azure disks** were charged for a transaction instead of the disk: a P10 came to 0.91 dollars a
  month instead of 19.71. **Azure SQL Database** general purpose came out about six times too high.
  Load balancers, NAT gateways, Front Door, DNS and PostgreSQL storage used wrong rows too.
- **Google Cloud** prices were looked up under names the price list does not use, so most machines
  were not priced. Machine groups and node pools now count every node.
- **AWS WAF** web ACLs were free, **Valkey** caches cost a fifth of their price, and io2 volumes,
  Route 53 zones and SQL Server and Oracle databases used the wrong rate.
- **Extended support** for RDS was never charged, and EKS paid 0.50 instead of 0.60 dollars an hour.

## Worked check: the realistic shop stack

The `aws_realistic` stack in `packages/core/tests/fixtures/stacks/terraform/`, with its load
definitions, priced with the AWS prices of 24 December 2026 for `ap-south-1`:

```console
$ uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_realistic \
    --prices aws-ap-south-1.jsonl.gz \
    --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml --format json
```

The hand check recomputes each quantity from the definitions (50,000 daily users, 730 hours) and
prices it with the published on-demand rates. The estimate is **$2,644.22** a month, the hand check
**$2,636.22**: 0.3% apart.

| Line | Estimate | Hand check | Why they differ |
| --- | ---: | ---: | --- |
| CloudFront | $1,210.72 | $1,210.72 | After the free 1 TB and 10 million requests |
| RDS primary (Multi-AZ) | $422.18 | $427.48 | The estimate finds the backups inside the free allowance. The hand check took 60 GB as given. The managed secret adds $0.40 |
| RDS read replica | $210.89 | $210.89 | |
| ElastiCache | $113.15 | $113.15 | |
| 4 API instances | $348.08 | $347.89 | Traffic to the database and cache across zones, on assumed sizes |
| 2 worker instances | $170.33 | $170.09 | The same |
| Load balancer | $45.51 | $45.50 | Capacity units hour by hour |
| NAT gateway (hours) | $40.88 | $40.88 | |
| API log group | $36.53 | $36.86 | The hand check leaves out the free 5 GB of storage, and takes the archive as given |
| S3 | $41.80 | $27.88 | The estimate adds the month's uploads to the 900 GB at the start |
| Elastic IP | $3.65 | $3.65 | |
| SQS | $0.41 | $0.41 | |
| Worker log group | $0.38 | $0.41 | Archive worked out from retention |
| Free internet egress | -$0.29 | | The mail and payment calls fit the free 100 GB, taken off as a line of its own |

Next to the total it offers three ways to pay less: the CloudFront Premium plan (saves $334.34), an
S3 gateway endpoint ($60.92) and Valkey instead of Redis OSS ($22.63).

Things worth knowing about this stack:

- The standby of a Multi-AZ database is priced once, inside the primary's line.
- Root volumes and public addresses are part of the instance and load balancer lines. "Hidden
  costs" is a view of the same lines, not an addition.
- Internet egress is close to zero, because CloudFront serves the viewers and fetching from an AWS
  origin is free.
