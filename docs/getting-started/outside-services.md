# Map everything outside the stack

An app is more than the cloud its Terraform describes. A request can come in through
Cloudflare, be handled on AWS, read a database at Supabase and call a payment API before the
reply goes back. Each of those has a price, a limit and a rule about who may talk to it.
Stackweight reads the resources of all these platforms from the same Terraform code, and prices and
loads them together. This page follows one shop through all of it. The files are in the
repository, so run the commands from a [clone](install.md#from-a-clone):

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
uv run stackweight prices fetch aws --region ap-south-1 \
  --service AmazonEC2 --service AWSLambda --service AmazonS3 \
  --service AWSQueueService --service AmazonAthena --service AmazonVPC \
  --service AmazonCloudWatch --service AWSDataTransfer --out prices/aws.jsonl.gz
for platform in cloudflare vercel supabase mongodbatlas upstash; do
  uv run stackweight prices fetch "$platform" --out "prices/$platform.jsonl.gz"
done
```

AWS prices come from its price list. The other platforms publish their prices as pages, so
those are read from the pages, and no `--service` is needed. A price that is not there is left
unknown, with a warning. When a platform rewrites its page, `stackweight prices check-pages` lists
what can no longer be found:

```console
$ uv run stackweight prices check-pages supabase
Supabase: 19 prices read, 0 not found
```

These platforms can be read from code, next to AWS, Azure and Google Cloud:

| Platform | Prices |
| --- | --- |
| Cloudflare, Vercel, Netlify, Supabase, Neon, MongoDB Atlas, Upstash, Twingate, Tailscale | `stackweight prices fetch cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `twingate`, `tailscale` |
| Redis Cloud, Snowflake, Databricks | No price list that can be read. [Give them a price](#give-outside-services-a-price) yourself |

[Catalog coverage](../catalog/coverage.md) lists the resource types of each.

## See who can reach what

```bash
uv run stackweight access packages/core/tests/fixtures/stacks/terraform/outside_app
```

```text
Who can reach what:
RESOURCE                                 REACHED BY               ALLOWED IN
aws_instance.api[0]                      inside its network only  aws_security_group.edge on 8080
...
aws_lb.api                               Cloudflare only          Cloudflare's addresses on 443
aws_s3_bucket.lake                       nobody                   -
mongodbatlas_advanced_cluster.catalogue  not known                the project's access list is not in the code; nothing connects without one
supabase_project.main                    anyone on the internet   any address
...

What each role may do:
RESOURCE                    MAY DO                                              ON
aws_instance.api[0]         sqs:SendMessage                                     aws_sqs_queue.orders
...
aws_lambda_function.orders  s3:PutObject                                        aws_s3_bucket.lake
...

Findings:
  warning: supabase_project.main accepts connections from any address. Only its password stands between it and the internet.
  warning: upstash_redis_database.sessions accepts connections from any address. Only its password stands between it and the internet.
```

The load balancer reads "Cloudflare only", because its security group takes its addresses
from Cloudflare's published ranges. If someone adds a rule for `0.0.0.0/0`, the CDN and its
firewall can be walked around, and the command says so. The two warnings are about the default of
Supabase and Upstash, which accept connections from any address.

People who get in through Twingate, Tailscale or a Cloudflare tunnel are listed apart: see
[private access](private-access.md).

With `--fail-on-findings` the command ends with exit code 1 when there is a warning, to stop such a
change in CI. `--format json` gives the same map as data. The
[command-line reference](../reference/cli.md#stackweight-access) lists what is checked.

## Say what a request does

The load definition holds what users do and what each request then does. This is a part of the
shop's, shortened:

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

The host is how a service is found: an address in the stack's settings, such as a function's
environment, that has the same host becomes this service. `per_month` is a fixed fee, `per_call` is
paid for each call beyond the `included` ones, and `limits` is the rate the provider allows.
[Services](../definitions.md#services) has every field.

A service without a price stays unknown and is never counted as $0. In this shop that is the payment
API, whose fee depends on the amounts.

## Evaluate it

```bash
uv run stackweight evaluate packages/core/tests/fixtures/stacks/terraform/outside_app \
  --definitions packages/core/tests/fixtures/definitions/outside_app.yaml \
  --prices prices/aws.jsonl.gz --prices prices/cloudflare.jsonl.gz \
  --prices prices/vercel.jsonl.gz --prices prices/supabase.jsonl.gz \
  --prices prices/mongodbatlas.jsonl.gz --prices prices/upstash.jsonl.gz
```

```text
warning: definitions services.payments.price: no price is given, so its cost shows as unknown
Scenario: baseline
Total: 1542.57 USD per month
Range: 1272.99 to 1992.37 USD per month
Coverage: 98% of resources (14 priced, 4 with assumptions, 30 free, 1 not priced, 0 excluded)
...
Bottlenecks (7 of 7, the first to be full on top):
RANK  RESOURCE              DIMENSION           PEAK USE  SATURATION SCALE
   1  aws_instance.api[0]   cpu_ms_per_s            1.4%             71.4x
   2  aws_instance.api[1]   cpu_ms_per_s            1.4%             71.4x
   3  service.payments      service_call_per_s      0.0%                 -
...
```

These are the prices of December 2026. The one resource that is not priced is the payment API. Steps
that the stack's own rules would block are listed too; this shop has none.

The table has the total and the limits. The rest is in the JSON, which `--format json --out shop.json`
writes. The cost of each platform:

```console
$ jq '.estimate.totals.by_provider | map_values(tonumber | round)' shop.json
{
  "aws": 270,
  "cloudflare": 47,
  "mongodbatlas": 425,
  "outside": 30,
  "supabase": 30,
  "upstash": 25,
  "vercel": 716
}
```

| Field | Holds |
| --- | --- |
| `.load.requests` | Each action with its steps, time, bytes and `usd_per_million` |
| `.load.platforms` | What moves from one platform to another each month, and what that costs |
| `.load.limits` | Every limit and the multiple of today's load it holds until |
| `.access` | For each pair that talks, whether the network and the role allow it, and why not |

### Follow one request

`stackweight load --follow` shows one action through every platform it touches. This needs no prices,
but with them it shows the cost too. Take the same `--definitions` and `--prices` options as above:

```bash
uv run stackweight load packages/core/tests/fixtures/stacks/terraform/outside_app \
  --definitions packages/core/tests/fixtures/definitions/outside_app.yaml \
  --prices prices/aws.jsonl.gz --prices prices/cloudflare.jsonl.gz \
  --prices prices/vercel.jsonl.gz --prices prices/supabase.jsonl.gz \
  --prices prices/mongodbatlas.jsonl.gz --prices prices/upstash.jsonl.gz \
  --follow fulfil
```

```text
Fulfil: 0.0231 a second at the peak, $60 a month
WHERE            WHAT                                          CALLS   PER S    TIME  WAITED FOR  FULL  A MONTH
orders function  works 34 ms on it                                 1  0.0231   34 ms  yes           0%    $1.27
  payments       Charge the card: calls it and gets 5 KB back      1  0.0231  400 ms  yes           0%        -
  shop project   writes 4 KB to it                                 2  0.0463   16 ms  yes            -      $16
  mail           calls it and gets 1 KB back                       1  0.0231  150 ms  yes            -      $30
  lake bucket    stores a file of 5 KB                             1  0.0231   40 ms  yes           0%      $13
With a part that has no price: payments
```

[Follow a request](request-flow.md) explains the columns. In the [web app](web.md) the same results
are the diagram, the Requests view and the Access lens.

## What it cannot see

- Settings made by hand in a dashboard, such as a database's list of allowed addresses, are
  not in the code. They read "not known".
- The access map covers network rules and roles. It does not look at passwords, tokens or
  the app's own checks.

## Next

- [Load definitions](../definitions.md): every step, operation and service setting.
- [Evaluate load and bottlenecks](load.md): what a spike does, and what holds it.
- [Several deployments, one system](deployments.md): when the parts are in different code bases.
