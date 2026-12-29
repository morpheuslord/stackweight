# Several deployments, one system

Few systems live in one folder. The network and the database may be Terraform, a team's functions
CloudFormation, the archive on another cloud, and beside them stands a copy for testing.
Stackweight reads them together: one command, one total, one load.

This page uses the photo shop in the repository, in `packages/core/tests/fixtures/systems/photo_shop`. Run the
commands from [a clone](install.md#from-a-clone):

| Folder | What it holds | Cloud |
| --- | --- | --- |
| `infra` | Two API servers, a database, the photo bucket and a queue | AWS |
| `photos` | A function that makes small sizes, started by the queue of `infra` | AWS |
| `archive` | A storage account with a second copy of every photo | Azure |
| `staging` | A smaller copy of `infra`, for testing | AWS |
| `load.yaml` | What the users do | |

Its prices are made up. Import them once:

```sh
for cloud in aws azure; do
  uv run stackweight prices import \
    packages/core/tests/fixtures/pricing/snapshots/photo_shop_$cloud.rows.jsonl \
    --out $cloud.jsonl.gz --source "fixture: made-up prices"
done
```

## Read everything in one go

Give the folder that holds them all. Every root inside it becomes a deployment, whatever it is
written in:

```sh
SHOP=packages/core/tests/fixtures/systems/photo_shop
uv run stackweight evaluate $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --definitions $SHOP/load.yaml --copy staging
```

```text
Scenario: baseline
Total: 4633.19 USD per month
Range: 3480.63 to 6544.81 USD per month
  of which worked out: $0.04, between $0.00 and $2.00
Coverage: 90% of resources (3 priced, 4 with assumptions, 4 of them only in part, 5 free, 0 not priced, 0 excluded)
Not in the total: 5 charges have no price, on resources that are priced otherwise
Deployments of the live system:
  base (Terraform): 2304.51 USD per month (3 resources have a part not priced)
  archive (Terraform): 118.99 USD per month
  photos (Terraform): 2224.13 USD per month (1 resource has a part not priced)
  not on one deployment: -14.43 USD per month
Copy staging (Terraform): 2161.93 USD per month, with the live system's load; holds 198,620 users (not in the total)
...
```

`parse`, `estimate`, `load` and `compare` read such a folder in the same way.

`load` lists what scales in all of them together, under `What scales`: see
[Autoscaling and load distribution](scaling.md).

"Not on one deployment" is what belongs to the account: here the free allowances, which AWS gives
once for everything.

A deployment kept in another place, a folder or a zip, is added with `--with`, as often as needed. A name
in front is optional:

```sh
stackweight estimate infra --with photos=../photo-functions --with ../archive.zip \
  --prices aws.jsonl.gz --prices azure.jsonl.gz
```

`parse`, `evaluate`, `load`, `compare` and `define` take `--with` too. `parse` writes everything into one
file. `compare` adds the deployment to both versions. `--with-after` adds one to the later version only: a new
one, or the later code of one given with `--with` under the same name:

```sh
stackweight compare infra infra-new --with photos=../photo-functions \
  --with-after photos=../photo-functions-new --prices aws.jsonl.gz --load load.yaml
```

Names come from the folders. The first deployment is called `base`; when two folders have the same
name, more of the path is used.

## Live, or a copy

A deployment is part of the live system unless you say otherwise. A test or staging system is a
copy: it stays out of the total and out of the load, and gets a total of its own.

- `--copy NAME` marks one, on `estimate`, `evaluate`, `load` and `compare`. Repeat it for more.
- A folder called `staging`, `test`, `dev`, `qa`, `preview` or the like is only pointed out. It counts
  until you mark it:

```text
note: staging counts as part of the live system. Its folder staging is called staging. If it is a test copy, add --copy staging
```

- A name that no deployment has ends with exit code 1 and a list of the names there are.

`evaluate` and `load` put the whole load of the live system on a copy, so its total answers "what
would this cost with real users" and its users "how many would it hold". `estimate` uses no load, so
it shows what the copy costs when nobody uses it. The load definition need not name the copy's
resources: each one is matched with the live resource it stands for. Work that nothing in the copy
does is left out, and listed as not served.

In JSON the live system is where it always was, and `copies` holds a list with the `name`, `copy_of`
and the same report for each copy.

## What joins the deployments

Stackweight looks for what one deployment uses of another, and draws it as a link. It never asks a
cloud account. It reads:

| How it is written | Example |
| --- | --- |
| Terraform state | `data.terraform_remote_state.infra.outputs.queue_arn` |
| A data source by name, id or tags | `data "aws_sqs_queue" "events" { name = "shop-events" }` |
| A parameter that keeps a name | `data "aws_ssm_parameter" "queue" { name = "/shop/events-queue" }` |
| A name or an ARN | `arn:aws:sqs:ap-south-1:123456789012:shop-events` |
| A host name | an app setting or a Kubernetes `ExternalName` with the address of a database |

In the shop, the event source of `photos` reads the queue that `infra` declares, so a photo that is
shared starts the function: see [Follow a request](request-flow.md).

`stackweight parse` writes the links, each with its reason:

```sh
uv run stackweight parse $SHOP --out shop.json
jq -c '.links[] | [.source, .target, .reason]' shop.json
```

```text
["photos:aws_lambda_event_source_mapping.events","infra:aws_sqs_queue.events","both name the queue shop-events"]
["photos:data.aws_sqs_queue.events","infra:aws_sqs_queue.events","both name the queue shop-events"]
```

A link that two resources could answer is not drawn, since a wrong one would move load to the wrong
place.

## Declared twice, counted once

When two deployments declare the same real thing, the same bucket name in the same account, say, it
is counted once, for the first deployment that has it. Two things that only look alike (the same name
in two accounts or two regions) count twice. The parsed stack lists each case under `overlaps` with
the reason. In the web app a maintainer can give it another owner, or say that it is two things
after all: see [The same thing in two deployments](history.md#the-same-thing-in-two-deployments).

## Addresses, and the load definition

The first deployment read from a single root keeps its addresses. With several, each address starts
with the folder: `photos:aws_lambda_function.resize`. In a load definition you can leave that out.
`aws_lambda_function.resize` then means the one in the first live deployment that has such a
resource, so a definition written for one deployment still fits when others join it. Write the full
address to name another.

## Several clouds

Traffic between clouds is paid on the side that sends it, and shows on that resource. The way there
also takes time, and Stackweight adds it to every call that leaves its region:

- between two Azure regions, the round trip Microsoft publishes;
- between other clouds' regions in the same two cities, that same figure, marked as assumed;
- for any other pair, a figure from the distance, marked as assumed.

A `wait` you give in the load definition is taken as measured, so nothing is added to it.

## Next

- [Scan from your terminal](agent.md): read all of them with one command, keep every version, and move one
  to another framework on a branch
- [Evaluate load and bottlenecks](load.md): response times, limits and what a spike does
- [Compare two versions](compare.md)
- [Follow a request](request-flow.md)
- [Load definitions](../definitions.md)
