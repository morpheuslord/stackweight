# Parse a CDK app

An AWS CDK app is a program, and Stackweight never runs programs it is given. The CDK can write
the app's result to a folder, `cdk.out`, and that folder is what Stackweight reads. It holds one
CloudFormation template for each stack and a manifest that says where each stack goes.

## Prepare the app

1. In the app's folder, write `cdk.out`:

    ```sh
    npx cdk synth
    ```

    This runs your code on your own machine. It does not deploy anything.

2. Upload the app's folder, or only `cdk.out`, as a zip:

    ```sh
    zip -r shop.zip cdk.json cdk.out
    ```

    `cdk.out` is usually listed in `.gitignore`, so a zip downloaded from a Git host does not have
    it. If `cdk.json` sets another folder with `output`, that folder is used.

Run `cdk synth` again after you change the code. Stackweight reads the last result and cannot see
that the code is newer.

To keep versions on your machine, or to send the result to a server without uploading files, use the
[commands that work like git](agent.md) after `cdk synth`:

```sh
npx cdk synth
stackweight scan
stackweight push -m "What changed"
```

## Try it

The repository holds a CDK app of three stacks: a web shop with a load balancer, six servers, a
database with a replica, a cache, a queue and a CDN.

```console
$ stackweight parse packages/core/tests/fixtures/stacks/cdk/aws_realistic --out shop.json
wrote shop.json: 45 resources, 0 unknowns, 0 warnings
```

Price it. This uses made-up prices from the repository, so that you get the same figures. For real
ones, run `stackweight prices fetch aws --region ap-south-1 --out aws.jsonl.gz` instead (see
[Estimate monthly cost](estimate.md)).

```console
$ stackweight prices import \
    packages/core/tests/fixtures/pricing/snapshots/aws_realistic.rows.jsonl \
    --out prices.jsonl.gz --source "fixture: made-up prices"
wrote prices.jsonl.gz: 45 aws price rows
$ stackweight estimate packages/core/tests/fixtures/stacks/cdk/aws_realistic --prices prices.jsonl.gz
RESOURCE                                                      COMPONENT                                           CATEGORY        QUANTITY  MONTHLY USD
...
cdk.aws_db_instance.ShopData/Database                         instance_hours                                      fixed           730 hour       372.30
cdk.aws_db_instance.ShopData/Database                         storage                                             fixed       200 GB-month        52.00
cdk.aws_db_instance.ShopData/Database                         backup_storage                                      usage         0 GB-month         0.00
cdk.aws_db_instance.ShopData/Database                         secret_months                                       hidden    1 secret-month         0.40
cdk.aws_db_instance.ShopData/Replica                          instance_hours                                      fixed           730 hour       182.50
cdk.aws_db_instance.ShopData/Replica                          storage                                             fixed       200 GB-month        26.00
cdk.aws_eip.ShopNetwork/Vpc/PublicSubnet1/EIP                 address_hours                                       fixed           730 hour         3.65
cdk.aws_elasticache_cluster.ShopData/Cache                    node_hours                                          fixed           730 hour       116.80
cdk.aws_instance.ShopApp/Api/Server0                          instance_hours                                      fixed           730 hour        73.00
cdk.aws_instance.ShopApp/Api/Server0                          root_volume_storage                                 hidden       30 GB-month         2.73
cdk.aws_instance.ShopApp/Worker/Server0                       instance_hours                                      fixed           730 hour        62.05
cdk.aws_instance.ShopApp/Worker/Server0                       root_volume_storage                                 hidden       50 GB-month         4.55
cdk.aws_lb.ShopApp/Edge                                       application_hours                                   fixed           730 hour        17.52
cdk.aws_lb.ShopApp/Edge                                       application_lcu                                     hidden     14.6 LCU-hour         0.12
cdk.aws_lb.ShopApp/Edge                                       load_balancer_node_addresses                        hidden         1460 hour         7.30
cdk.aws_nat_gateway.ShopNetwork/Vpc/PublicSubnet1/NATGateway  hours                                               fixed           730 hour        40.88
...

Total: 1255.93 USD per month
Range: 1255.79 to 1256.16 USD per month
  of which worked out: $0.46, between $0.00 and $46.39
Coverage: 100% of resources (5 priced, 13 with assumptions, 36 free, 0 not priced, 0 excluded)
Could save 1.22 USD per month: CloudFront Free flat-rate plan for cdk.aws_cloudfront_distribution.ShopApp/Cdn (0.00 instead of 1.22; not in the total)
Worked out, as nobody gave the figure:
  bytes_out_per_month of cdk.aws_cloudfront_distribution.ShopApp/Cdn ($1.10): Assumed, light use: 10 GB a month
  log_bytes_ingested_per_month of 2 resources ($1.34): Assumed: 1 GB of logs a month, as nothing in the code says what writes here
  requests_per_month of 3 resources ($0.20): Assumed, light use: 100,000 requests a month
  stored_bytes of cdk.aws_s3_bucket.ShopData/Uploads ($0.25): Assumed, light use: 10 GB stored
  ...
Prices: aws aws-20261225T081215Z-005fb3e524e1
```

The rows of the other servers, the CDN, the logs, the bucket and the queues are left out here. What
depends on the traffic is priced for [a light use](estimate.md#figures-nobody-gave) until the next step gives it.

## Put a load on it

A [load definition](../definitions.md) says what the users do and which resources do the work.
Save this as `load.yaml`. It names the resources by the paths of their constructs, as under
[Addresses](#addresses); `Server*` stands for the four API servers:

```yaml title="load.yaml"
version: 1
drivers:
  users: {kind: count, value: 50000}
  pages: {kind: rate, value: 60, per: users, every: day}
  peak_factor: {kind: count, value: 2.5}

actions:
  view_page:
    rate: "drivers.users * drivers.pages"
    request:
      path: [cdk.aws_cloudfront_distribution.ShopApp/Cdn, cdk.aws_lb.ShopApp/Edge]
      at: "cdk.aws_instance.ShopApp/Api/Server*"
      reply: 25KB
      steps:
        - {do: cache_read, to: cdk.aws_elasticache_cluster.ShopData/Cache}
        - {do: db_read, to: cdk.aws_db_instance.ShopData/Replica, times: 2, wait: 3ms}
        - {do: compute, time: 20ms}
```

```console
$ stackweight evaluate packages/core/tests/fixtures/stacks/cdk/aws_realistic \
    --prices prices.jsonl.gz --definitions load.yaml
Scenario: baseline
Total: 1478.90 USD per month
Range: 1374.48 to 1652.94 USD per month
Coverage: 90% of resources (6 priced, 7 with assumptions, 36 free, 5 not priced, 0 excluded)
Not in the total: 1 charge has no price, on resources that are priced otherwise
Could save 143.20 USD per month: CloudFront Business flat-rate plan for cdk.aws_cloudfront_distribution.ShopApp/Cdn (200.00 instead of 343.20; not in the total)
Not priced:
  ...

Bottlenecks (10 of 10, the first to be full on top):
RANK  RESOURCE                                     DIMENSION          PEAK USE  SATURATION SCALE
   1  cdk.aws_instance.ShopApp/Api/Server0         cpu_ms_per_s          21.7%             4.61x
   2  cdk.aws_instance.ShopApp/Api/Server1         cpu_ms_per_s          21.7%             4.61x
   3  cdk.aws_instance.ShopApp/Api/Server2         cpu_ms_per_s          21.7%             4.61x
   4  cdk.aws_instance.ShopApp/Api/Server3         cpu_ms_per_s          21.7%             4.61x
   5  cdk.aws_instance.ShopApp/Api/Server0         network_bps            0.6%              180x
...
   9  cdk.aws_cloudfront_distribution.ShopApp/Cdn  api_request_per_s      0.0%                 -
  10  cdk.aws_cloudfront_distribution.ShopApp/Cdn  network_bps            0.0%                 -
Saturation scale: the multiple of today's drivers at which peak use reaches 100%.

Unserved demand: none
Not assessable: 8 resource dimensions
  4  no benchmark for aws_instance on api_request_per_s
  1  no benchmark for aws_db_instance on db_read_per_s
  1  no benchmark for aws_elasticache_cluster on cache_read_per_s
  1  no benchmark for aws_lb on api_request_per_s
  1  no benchmark for aws_lb on network_bps

Prices: aws aws-20261225T163315Z-005fb3e524e1
```

The servers' CPU is full first, at 4.61 times today's users. `stackweight load` shows the response
times and plays a rush through the stack, here 15 times the average for 20 minutes:

```console
$ stackweight load packages/core/tests/fixtures/stacks/cdk/aws_realistic \
    --prices prices.jsonl.gz --definitions load.yaml --profile spike:to=15,rise=2m,hold=20m
...
Profile: spike, 87 min in steps of 4 s, peak 15x the average at 00:32
Requests: 866,670, 154,670 failed (17.8%)
Breaks first: cdk.aws_instance.ShopApp/Api/Server0 and 3 like it: CPU is over capacity from 00:31 for 22 min, needing 130% at the worst. Nothing adds instances.

...
What happens:
  00:31  BREAKS  cdk.aws_instance.ShopApp/Api/Server0 and 3 like it: CPU is over capacity from 00:31 for 22 min, needing 130% at the worst. Nothing adds instances.
                 try: cdk.aws_instance.ShopApp/Api/Server0 and 3 like it: run 8 instances instead of 4, 302.92 USD more per month: holds
  00:32  BREAKS  view_page: up to 37% of requests fail from 00:32 for 23 min.

What holds together, 302.92 USD more per month:
  1. cdk.aws_instance.ShopApp/Api/Server0 and 3 like it: run 8 instances instead of 4, 302.92 USD more per month

Cost of this time: 5.55 USD, 2.61 USD more than at the usual load
Without a profile: 1478.90 USD per month
...
```

`Server0 and 3 like it` are the four API servers. They are alike and share the work, so they are looked
at as one group. [Evaluate load and bottlenecks](load.md#load-over-time) explains the output and the
other profiles.

This small definition has only page views. The repository also holds a full one, with logins, orders,
uploads and the queue. Its targets are types and tags in place of addresses, so the same file fits the
shop in Terraform, Ansible, CloudFormation and the CDK, and gives 2,645.88 USD a month for each. See
[A realistic example](realistic-example.md):

```sh
stackweight evaluate packages/core/tests/fixtures/stacks/cdk/aws_realistic --prices prices.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/aws_realistic.yaml
```

## See what a change does

Keep the last result, change the code, write the new one and compare the two. Here the four API
servers become `c6i.large`:

```console
$ cp -r cdk.out cdk.before
$ npx cdk synth
$ stackweight compare cdk.before cdk.out --prices prices.jsonl.gz --load load.yaml
$44 a month less ($1,479 to $1,435, 3%)
The largest saving is ShopApp/Api/Server3 (-$11).

A MONTH  WHAT                              WHY                                    WHERE
 -10.95  ShopApp/Api/Server3 made smaller  instance_type: m6i.large to c6i.large  ShopApp.template.json:117
 -10.95  ShopApp/Api/Server2 made smaller  instance_type: m6i.large to c6i.large  ShopApp.template.json:79
 -10.95  ShopApp/Api/Server1 made smaller  instance_type: m6i.large to c6i.large  ShopApp.template.json:41
 -10.95  ShopApp/Api/Server0 made smaller  instance_type: m6i.large to c6i.large  ShopApp.template.json:3
 -43.80  together

Load, baseline:
  Still holds 230,400 users.
  Would break first: ShopApp/Api/Server0 and 3 like it, CPU, 22% full with 50,000 users at the peak.
  ...

STATUS   RESOURCE                              BEFORE  AFTER
changed  cdk.aws_instance.ShopApp/Api/Server0     $76    $65
changed  cdk.aws_instance.ShopApp/Api/Server1     $76    $65
changed  cdk.aws_instance.ShopApp/Api/Server2     $76    $65
changed  cdk.aws_instance.ShopApp/Api/Server3     $76    $65

With a part that has no price: ShopApp/Api/Logs, ShopApp/Worker/Logs, ShopApp/Edge, ShopData/Uploads, ShopData/Jobs, ShopData/JobsDeadLetters
```

`cdk.before` is not read as part of the app; delete it when you no longer need it. More is in
[Compare two versions](compare.md).

## What is read

| Part of `cdk.out` | What Stackweight does |
| --- | --- |
| `manifest.json` | Gives the stacks, their names, parameters, account and region |
| Stages (`assembly-Prod` and so on) | Every stage is read, however deep. `Beta` and `Prod` are counted together, as both are deployed. To see one alone, see [Stages](#stages) |
| Stack templates | Read as [CloudFormation](cloudformation.md), with the same functions, mappings and limits |
| Nested stacks | Found through the asset files and read with their parameters |
| References between stacks | An export and the import of it are linked, so the diagram shows one graph |
| Function code, images and other assets | Not read. They are not needed in the zip |

The app's own code, `node_modules` and the templates that `cdk.out` does not name are ignored. Two
apps in one upload are both read. A CDK app may be in the same upload as any other
format.

### Stages

Each stage has a folder of its own in `cdk.out`. Name it to read that stage alone, or upload only
that folder:

```sh
stackweight estimate cdk.out/assembly-Prod --prices aws.jsonl.gz
```

When one stage is there for testing, count it apart. It stays out of the total and gets its own
(see [Live, or a copy](deployments.md#live-or-a-copy)):

```sh
stackweight estimate cdk.out/assembly-Prod --with beta=cdk.out/assembly-Beta --copy beta \
  --prices aws.jsonl.gz
```

## Region and account

`env` in the app decides them:

```typescript
new ShopStack(app, "Shop", { env: { account: "111122223333", region: "eu-west-1" } });
```

A stack without `env` can go to any region. Its region is then unknown and nothing in it is priced
until you give one: `--var AWS::Region=eu-west-1` on the command line, or the Unknowns list in the
web app. That value is only used for stacks without a region of their own.

Values of `CfnParameter` are given like CloudFormation parameters, with `--var Name=value` or a
file named with `--var-file`. Context values (`-c key=value`) are read by your code, so pass them to
`cdk synth`.

## Addresses

An address is the word `cdk`, the canonical type and the path of the construct in your app:

| Construct | Address |
| --- | --- |
| `Server0` in the construct `Api` of the stack `ShopApp` | `cdk.aws_instance.ShopApp/Api/Server0` |
| The bucket of `Reports`, a nested stack in the stage `Prod` | `cdk.aws_s3_bucket.Prod/Shop/Reports/Bucket` |
| The first subnet's NAT gateway of a `Vpc` | `cdk.aws_nat_gateway.ShopNetwork/Vpc/PublicSubnet1/NATGateway` |

The `Resource` that the CDK puts at the end of its own paths is left out. The paths need the
metadata that `cdk synth` writes by default. With `--no-path-metadata`, the logical id is used
instead.

To list every address of your app:

```sh
stackweight parse . --out app.json
jq -r '.resources[].address' app.json
```

An L2 construct often makes more than you wrote: roles, log retention functions, custom resource
handlers. They are in the diagram and priced, since they are deployed.

## What stays unknown, and what to do

Everything on the [CloudFormation page](cloudformation.md#what-stays-unknown-and-what-to-do)
applies, also how to read the warnings. The most important is `cdk_not_synthesised`: without `cdk.out`
there is nothing to read. These warnings are only for the CDK:

| Warning | Meaning |
| --- | --- |
| `cdk_not_synthesised` | There is a `cdk.json` and no `cdk.out`. Nothing of the app was read. Run `npx cdk synth`, then read or upload the folder again. `estimate`, `evaluate`, `load` and `compare` end with exit code 1 when there is nothing else to price |
| `cdk_context_missing` | `cdk synth` ran without the lookups it needed (a VPC, a hosted zone, an AMI) and wrote stand-in values such as `vpc-12345`. Run it again with AWS credentials, so that `cdk.context.json` is filled |
| `cdk_manifest_unreadable` | A JSON file of `cdk.out` is broken or larger than 5 MiB. The stacks it names are not read |
| `template_missing` | The manifest names a template that is not in the upload |
