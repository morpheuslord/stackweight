# Compare two versions

`stackweight compare` answers three questions about a change: what does it cost, why, and what does
the system hold afterwards. Give it two versions, each a folder, a zip or a scan saved with
`stackweight parse`.

## Try it

The example is the photo shop of [Several deployments](deployments.md), with the same two price
files. Make a second version with a third API server and a bigger function:

```sh
SHOP=packages/core/tests/fixtures/systems/photo_shop
cp -r $SHOP after
sed -i 's/count         = 2/count         = 3/' after/infra/main.tf
sed -i 's/= 1024/= 2048/' after/photos/main.tf

uv run stackweight compare $SHOP after --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --load $SHOP/load.yaml --copy staging
```

```text
$211 a month more ($4,633 to $4,844, 5%)
The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241.

A MONTH  WHAT                                     WHY                                          WHERE
+493.32  api-3 added [base]                       m6i.large server in ap-south-1               infra/main.tf:6
-417.59  2 api servers send out less data [base]  Internet egress: 13,609 to 9,072 GB a month  infra/main.tf:6
+135.46  resize given more memory [photos]        memory_size: 1024 to 2048                    photos/main.tf:10
  +0.00  1 smaller change
+211.19  together

Load, baseline:
  Holds 595,862 users, 397,241 before.
  Would break first: api, CPU, 34% full with 200,000 users at the peak.
  api-3 added: helps. api, CPU, 50% to 34%

STATUS   RESOURCE                           BEFORE   AFTER
added    infra:aws_instance.api[2]               -    $493
follows  infra:aws_instance.api[0]            $702    $493
follows  infra:aws_instance.api[1]            $702    $493
changed  photos:aws_lambda_function.resize  $2,224  $2,360

With a part that has no price: photos, shop-primary, api-1, api-2, api-3, resize
```

## How to read it

Each line is one cause. Stackweight applies the edits one at a time and prices the whole system
again after each, so the lines always add up to the difference exactly. That also shows what nobody
edited: the third server takes a third of the replies from the other two, so they send out less.

The lines come in this order:

1. Costs an earlier version could not price and this one can.
2. Changes in the provider's prices, with `--prices-after`.
3. Changes in the load definition, with `--load-after`, one key at a time.
4. Edits in the code, each followed by what moved because of it.

"Not priced" means that no price is known, never that it is free. When a version has very many edits,
like ones are taken together; the lines still add up.

Resources are matched even when their address changed. A resource moved to a module, renamed, or
written again in another framework is the same one when its kind, its name in the cloud, its settings
and its neighbours say so. The last line then says how many have another address. The order of files
never matters.

The load part shows how many users each version holds before a limit is reached, what is full first,
and which edits helped or made it worse. It needs `--load`.

## A comment on a pull request

`--format markdown` writes a short comment: the total, the largest causes, the load, and the rest
folded away. Names from the code are escaped, so they cannot add links or mentions.

```sh
uv run stackweight compare main-branch pull-request --prices aws.jsonl.gz \
  --load load.yaml --format markdown --title "Cost and load" --out comment.md
```

```markdown
### Cost and load: $211 a month more ($4,633 to $4,844, 5%)

The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241.

| A month | What | Why | Deployment |
| ---: | --- | --- | --- |
| +$493 | api-3 added | m6i.large server in ap-south-1 | base |
| -$418 | 2 api servers send out less data | Internet egress: 13,609 to 9,072 GB a month | base |
| +$135 | resize given more memory | memory\_size: 1024 to 2048 | photos |
| +$0.00 | 1 smaller change | | |

**Load, baseline.** Holds 595,862 users, 397,241 before. Would break first: api, CPU, 34% full with 200,000 users at the peak.
- api-3 added: helps. api, CPU, 50% to 34%

<details>
<summary>4 resources differ</summary>

- added: infra:aws\_instance.api\[2\] ($493)
- follows: infra:aws\_instance.api\[0\] ($702 to $493)
- follows: infra:aws\_instance.api\[1\] ($702 to $493)
- changed: photos:aws\_lambda\_function.resize ($2,224 to $2,360)

</details>

<details>
<summary>6 resources have a part with no known price</summary>

- photos
- shop-primary
- api-1
- api-2
- api-3
- resize

</details>
```

## Another load, other prices

```sh
# The same code with twice the users
uv run stackweight compare $SHOP $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --load load.yaml --load-after load-next-year.yaml

# The same code at last month's and at this month's prices
uv run stackweight compare $SHOP $SHOP --prices aws-november.jsonl.gz \
  --prices-after aws-december.jsonl.gz
```

## In a script

`--format json` prints every figure as text with all its digits, so nothing is lost in rounding. The
fields are listed in [Comparison format](../reference/comparison.md). The difference is in
`delta_usd`:

```sh
uv run stackweight compare before after --prices aws.jsonl.gz --format json | jq -r .delta_usd
```

The exit code is 0 when the comparison worked, whatever it says, and 1 when something could not be
read. To stop a build, give limits:

```console
$ uv run stackweight compare $SHOP after --prices aws.jsonl.gz --prices azure.jsonl.gz \
    --load $SHOP/load.yaml --copy staging --format markdown --out change.md --quiet \
    --fail-if "cost>+3%" --fail-if "users<1000"
wrote change.md: $211 a month more ($4,633 to $4,844, 5%)
note: the cost leaves out what has no price: photos, shop-primary, api-1, api-2, api-3 ...
limit passed: cost>+3%: $4,633 to $4,844, +4.6%
```

The exit code is then 5, and the comment is still written. This is how a limit is put:

| Limit | The build fails when |
| --- | --- |
| `cost>+10%` | The month costs over 10% more than before |
| `cost>+50` | It costs over $50 more than before |
| `cost>2500` | It costs over $2,500 in all |
| `users<1000` | It holds fewer than 1,000 users |
| `users<-5%` | It holds over 5% fewer users than before |

A sign makes it a change; without one it is the figure itself. A figure that can't be worked out fails its
limit, so a build never passes because the prices or the load are missing. All options are in the [command-line reference](../reference/cli.md#stackweight-compare).

## In a build, with a project

When the folder is a [project](agent.md), you don't need two copies of the code. `scan` compares the files of
the pull request with the newest scan. `--ci` never asks anything and prints JSON:

```console
$ stackweight scan --ci --markdown change.md --fail-if "cost>+1%" > scan.json
note: the cost leaves out what has no price: photos, api-1, api-2, api-3, resize ...
limit passed: cost>+1%: $4,633 to $4,709, +1.6%
$ echo $?
5
$ jq .limits_passed scan.json
[
  "cost>+1%: $4,633 to $4,709, +1.6%"
]
```

`change.md` is the same comment as above, ready to post on the pull request. It is written in any case, also when a
limit is passed or a file can't be read.

On the main branch, `stackweight push --ci` records the scan. It takes the same options. When a limit is
passed, nothing is recorded.

Give the job `STACKWEIGHT_AGENT_URL` and `STACKWEIGHT_AGENT_KEY`, as [Sign in from a
terminal](sign-in.md#in-ci) explains. The key needs **Read results**: without it there is nothing to compare
with, and a limit fails instead of passing by mistake. A job starts without the history, so the command gets the
newest scan by itself.
