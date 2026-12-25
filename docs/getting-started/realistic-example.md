# A realistic example: a shop's traffic route

The repository holds one mid-size web shop on AWS (ap-south-1) written four times, in Terraform,
Ansible, CloudFormation and the AWS CDK, with one load definition that fits all of them. It shows a whole traffic route,
from the viewer to the database and out to third-party services, and prices every part of
it from the load. The files are test fixtures, so tests keep the versions in step:

| What | Where |
|---|---|
| Terraform stack | `packages/core/tests/fixtures/stacks/terraform/aws_realistic` |
| Ansible stack (`amazon.aws`, `community.aws`) | `packages/core/tests/fixtures/stacks/ansible/aws_realistic` |
| CloudFormation template | `packages/core/tests/fixtures/stacks/cloudformation/aws_realistic` |
| CDK app (synthesised) | `packages/core/tests/fixtures/stacks/cdk/aws_realistic` |
| Load definition | `packages/core/tests/fixtures/definitions/aws_realistic.yaml` |
| Parity tests | `packages/core/tests/parsers/test_ansible_terraform_parity.py`, `packages/core/tests/parsers/test_cloudformation_terraform_parity.py` |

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
- Usage figures the load cannot measure (bytes stored in S3 and the log groups, backups,
  the load balancer's connections) are given in the definition's `usage` section.

## Try it

```console
$ uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/aws_realistic \
    --prices aws.jsonl.gz \
    --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml
```

Run the same command with one of the other directories: the totals, bottlenecks and load flow
are the same. In the web app, zip any of the directories, upload it as a scan, add the definition file
on the definitions screen and open the Load flow view.

## What to expect

With the made-up fixture prices in the repository and the definition, every version costs
2,652.83 USD per month (1,255.47 without the definition, when the usage-priced parts stay
unpriced). With the AWS list prices of December 2026 for ap-south-1 the figure is about
2,630 USD per month, most of it CloudFront data out (about 8.7 TB), the database pair and
the API servers. Every line item is priced; only the load balancer's connection figures and
stored bytes come from the `usage` section rather than the load.

The first bottleneck is the API servers' CPU at about 30% at peak, and it reaches 100% at
about 3.4 times today's users; the workers' CPU is next at about 4%.
