# Map everything outside the stack

An app is more than the cloud its Terraform describes. A request can come in through
Cloudflare, be handled on AWS, read a database at Supabase and call a payment API before the
reply goes back. Each of those has a price, a limit and a rule about who may talk to it.
This page follows one shop through all of it. The files are in the repository:

- the stack: `packages/core/tests/fixtures/stacks/terraform/outside_app`
- the load definition: `packages/core/tests/fixtures/definitions/outside_app.yaml`

## What it is made of

| Part | Where |
| --- | --- |
| Front end | A Vercel project |
| Way in | A Cloudflare zone in front of an AWS load balancer that only accepts Cloudflare |
| API | Two EC2 instances in private subnets |
| Orders | An SQS queue and a Lambda function |
| Databases | MongoDB Atlas (catalogue), Upstash Redis (sessions), Supabase Postgres (orders) |
| Data lake | An S3 bucket queried with Athena |
| Outside APIs | A payment API and a mail service |

Stackweight reads the resources of every platform in the same way. The two outside APIs are
not resources, but their addresses are in the function's environment, so they show up too.

## Get the prices

```bash
mkdir -p prices
stackweight prices fetch aws --region ap-south-1 \
  --service AmazonEC2 --service AWSLambda --service AmazonS3 \
  --service AWSQueueService --service AmazonAthena --service AmazonVPC \
  --service AmazonCloudWatch --service AWSDataTransfer --out prices/aws.jsonl.gz
for platform in cloudflare vercel supabase mongodbatlas upstash; do
  stackweight prices fetch "$platform" --out "prices/$platform.jsonl.gz"
done
```

AWS prices come from its price list. The other platforms publish their prices as pages, so
those are read from the pages. A price that is not there is left unknown.

## See who can reach what

```bash
stackweight access packages/core/tests/fixtures/stacks/terraform/outside_app
```

The load balancer reads "Cloudflare only", because its security group takes its addresses
from Cloudflare's published ranges. If someone adds a rule for `0.0.0.0/0`, the CDN and its
firewall can be walked around, and the command says so. Run it with `--fail-on-findings` in
CI to stop such a change. In this shop it warns that the Supabase and Upstash databases
accept connections from any address, which is their default.

## Say what a request does

```yaml
actions:
  order:
    rate: "drivers.orders * drivers.users"
    request:
      path: [cloudflare_zone.shop, {type: aws_lb}]
      at: "aws_instance.api[*]"
      body: 4KB
      reply: 1KB
      steps:
        - {do: compute, time: 20ms}
        - {do: queue_message, to: aws_sqs_queue.orders, send: 2KB}
```

That is enough to know the CPU work, the data in and out, the time, and which paths the
traffic takes. A step that calls something outside goes through the NAT gateway of its
subnet, and is charged for it, without a rule saying so.
[Load definitions](../definitions.md#requests) has every setting.

## Give outside services a price

```yaml
services:
  mail:
    kind: api
    host: api.resend.com
    label: Resend
    latency: 150ms
    price: {per_month: 20, per_call: "0.0009", included: {calls: 50000}}
    limits: {service_call_per_s: 10}
```

A service without a price stays unknown and is never counted as $0.

## Evaluate it

```bash
stackweight evaluate packages/core/tests/fixtures/stacks/terraform/outside_app \
  --definitions packages/core/tests/fixtures/definitions/outside_app.yaml \
  --prices prices/aws.jsonl.gz --prices prices/cloudflare.jsonl.gz \
  --prices prices/vercel.jsonl.gz --prices prices/supabase.jsonl.gz \
  --prices prices/mongodbatlas.jsonl.gz --prices prices/upstash.jsonl.gz
```

The result holds the monthly cost of every platform, the load on each resource and service
against its limit, what moves between platforms and what that costs, each request with its steps, time, bytes and cost per million, and the
steps the stack's own rules would block. In the [web app](web.md) the same results are the
diagram, the Requests view and the Access lens.

## What it cannot see

- Settings made by hand in a dashboard, such as a database's list of allowed addresses, are
  not in the code. They read "not known".
- Snowflake, Databricks and Redis Cloud publish no price list that can be read. Give their
  prices under `services`.
- The access map covers network rules and roles. It does not look at passwords, tokens or
  the app's own checks.
