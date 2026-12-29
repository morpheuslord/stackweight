# A realistic example: a shop's traffic route

This page prices a complete system from its users: how to write the load of a real application, and what
the result looks like. Use it as a model for your own definition file.

The repository holds one mid-size web shop on AWS (ap-south-1) written four times, in Terraform,
Ansible, CloudFormation and the AWS CDK, with one load definition that fits all of them. It shows a
whole traffic route, from the viewer to the database and out to third-party services, and prices
every part of it from the load. The files are test fixtures, so tests keep the versions in step:

| What | Where |
| --- | --- |
| Terraform stack | `packages/core/tests/fixtures/stacks/terraform/aws_realistic` |
| Ansible stack (`amazon.aws`, `community.aws`) | `packages/core/tests/fixtures/stacks/ansible/aws_realistic` |
| CloudFormation template | `packages/core/tests/fixtures/stacks/cloudformation/aws_realistic` |
| CDK app (synthesised) | `packages/core/tests/fixtures/stacks/cdk/aws_realistic` |
| Load definition | `packages/core/tests/fixtures/definitions/aws_realistic.yaml` |
| Parity tests | `packages/core/tests/parsers/test_ansible_terraform_parity.py`, `packages/core/tests/parsers/test_cloudformation_terraform_parity.py` |

## Try it

The commands are for a [clone of the repository](install.md#from-a-clone). Without network access, use
the made-up prices that come with it:

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_realistic.rows.jsonl \
  --out aws.jsonl.gz --source "made-up prices"
```

Or fetch the real list prices of ap-south-1. These are the ten services the shop uses. They took
half a minute and 17 MB:

```sh
uv run stackweight prices fetch aws --region ap-south-1 \
  --service AmazonEC2 --service AmazonRDS --service AmazonElastiCache \
  --service AmazonCloudFront --service AmazonS3 --service AWSQueueService \
  --service AmazonCloudWatch --service AmazonVPC --service AWSDataTransfer \
  --service AWSSecretsManager --out aws.jsonl.gz
```

Then evaluate the stack under its load:

```sh
uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_realistic \
  --prices aws.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml --top 5
```

With the AWS list prices of 25 December 2026:

```text
Scenario: baseline
Total: 2637.27 USD per month
Range: 2184.26 to 3347.92 USD per month
Coverage: 100% of resources (9 priced, 9 with assumptions, 34 free, 0 not priced, 0 excluded)
Could save 334.34 USD per month: CloudFront Premium flat-rate plan for aws_cloudfront_distribution.web (1000.00 instead of 1334.34; not in the total)
Could save 22.63 USD per month: Valkey instead of Redis OSS for aws_elasticache_cluster.cache (90.52 instead of 113.15; not in the total)
Could save 60.92 USD per month: S3 gateway endpoint for aws_nat_gateway.nat (0.00 instead of 60.92; not in the total)

Bottlenecks (5 of 17, the first to be full on top):
RANK  RESOURCE                DIMENSION     PEAK USE  SATURATION SCALE
   1  aws_instance.api[0]     cpu_ms_per_s     29.5%             3.39x
   2  aws_instance.api[1]     cpu_ms_per_s     29.5%             3.39x
   3  aws_instance.api[2]     cpu_ms_per_s     29.5%             3.39x
   4  aws_instance.api[3]     cpu_ms_per_s     29.5%             3.39x
   5  aws_instance.worker[0]  cpu_ms_per_s      4.1%             24.6x
...
```

Run the same command with one of the other directories: the totals, bottlenecks and load flow
are the same. Only the addresses differ, such as `cdk.aws_instance.ShopApp/Api/Server0`.

In the web app, zip any of the directories, upload it as a scan, add the definition file
on the definitions screen and open the Load flow view.

## The stack

- A VPC over two zones: public subnets for the load balancer and one NAT gateway (with its
  Elastic IP), private subnets for everything else, an internet gateway and route tables.
- CloudFront in front of an internet-facing application load balancer (HTTPS listener,
  target group) and, for `/media/*`, the S3 uploads bucket.
- Four `m6i.large` API servers and two `c6i.large` queue workers, alternating between the
  zones, with gp3 root volumes.
- ElastiCache for Redis (`cache.m6g.large`) and RDS for PostgreSQL 16: a Multi-AZ
  `db.m6i.large` primary with 200 GB of gp3 and a `db.m6i.large` read replica.
- An SQS jobs queue with a dead-letter queue, and CloudWatch log groups for the API and the
  workers.

The resources carry `role` tags (`api`, `worker`, `primary`, `replica`, `jobs`), which the
definition's selectors use.

## The traffic

The definition starts from 50,000 daily active users and per-user rates per day: 14 page
views, 45 API calls, 0.6 logins, 0.05 orders, 0.15 photo uploads and 30 image views. Every
operation takes the route it takes in production:

- Page views and API calls: CloudFront (uncached for the API) to the load balancer to the
  API servers. Static assets come from CloudFront's cache 97% of the time; misses go on to
  the load balancer and the servers.
- The API reads sessions from Redis, reads after a cache miss from the replica, and reads
  that must see the latest write (logins, checkout) from the primary. Writes land on the
  primary, its standby and the replica.
- Orders and uploads put an event on the queue; the workers (`runs_on`) take it, update the
  database, read the original photo from S3 and write three thumbnails.
- S3, CloudWatch Logs and the payment and mail providers are reached through the NAT
  gateway, as the stack has no VPC endpoints, so the NAT's processing charge shows up.
- A daily profile peaks at 21:00 IST (2.15 times the average), and `peak_factor` is 2.6.
- Usage figures the load cannot measure (the bytes already stored in S3, the load balancer's
  connections, the requests to the dead-letter queue) are given in the definition's `usage` section.

## What the result says

The first bottleneck is the API servers' CPU, at about 30% at peak. It reaches 100% at about 3.4
times today's users. The workers' CPU is next, at about 4%.

Where the 2,637 dollars go, from `estimate.totals.by_service` in the JSON output:

| Part | USD per month |
| --- | --- |
| CloudFront: about 8.7 TB to viewers, requests, uploads to the origin | 1,211 |
| RDS: the Multi-AZ primary and the replica | 633 |
| EC2: six servers, disks, the load balancer and the NAT gateway | 583 |
| ElastiCache | 113 |
| S3, CloudWatch Logs, SQS, data transfer, addresses and the database password | 98 |

Every line item is priced, almost all of it from the load. The rest is the `usage` section. Without
the definition, `stackweight estimate` gives about 1,255 dollars, because it takes
[a light use](estimate.md#figures-nobody-gave) for the parts priced by use. With the made-up
prices the two figures are 2,645.88 and 1,255.93.

The output ends with steps that the stack's own rules do not allow, such as
`aws_instance.api[0] -> aws_s3_bucket.uploads`. The example gives its servers no IAM role. In a real
stack such a line points at a missing permission.

## Change something

What does a spike of five times the usual traffic do?

```sh
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/aws_realistic \
  --prices aws.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml \
  --profile spike:to=5,rise=2m,hold=40m
```

```text
...
Profile: spike, 1.8 h in steps of 4 s, peak 5x the average at 00:32
Requests: 876,170, 0 failed (0.0%)
Breaks first: nothing breaks
...
Cost of this time: 11.67 USD, 5.22 USD more than at the usual load
Without a profile: 2637.27 USD per month
...
```

And half the API servers? Save this as `two-servers.yaml` and add `--scenario two-servers.yaml` to
the `evaluate` command:

```yaml
name: two API servers
overrides:
  aws_instance.api: {count: 2}
```

The total falls to 2,484.22 dollars and the servers are at 59.1% at peak, so they would be full at 1.69
times today's users.

## Next

- [Evaluate load and bottlenecks](load.md) explains the output and builds a definition file from the start.
- [Load definitions](../definitions.md) has every setting.
- [Map everything outside the stack](outside-services.md) is the same exercise for an app that uses
  several platforms.
