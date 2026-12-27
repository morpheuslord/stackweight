# Compare two versions

`stackweight compare` answers three questions about a change: what does it cost, why, and what does
the system hold afterwards. Give it two versions, each a folder, a zip or a scan saved with
`stackweight parse`. For your own stack that is:

```sh
stackweight compare before after --prices aws.jsonl.gz --load load.yaml
```

When the code leaves the region open or a Kubernetes cluster unnamed, add `--region` or `--cluster`, as for
`estimate`. They count for both versions. `--with` adds a deployment that is
[kept somewhere else](deployments.md#read-everything-in-one-go).

`before` and `after` are two folders with the same code, for instance the main branch and yours. Git can
put the main branch beside your work with `git worktree add before main`. Without `--load` you get the
costs only, and what depends on usage has no price: [Evaluate load and bottlenecks](load.md#your-own-stack)
shows how to write the file.

## Try it

The example is the photo shop of [Several deployments](deployments.md), with the same two price
files, imported there. Run the commands from [a clone](install.md#from-a-clone). They make a second version
with a third API server and a bigger function:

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
   0.00  1 smaller change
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

`34% full` is at the peak, with every instance that the scaling of a part may add. `stackweight load` shows the
same peak with the instances that are there by then, which is more, and calls it `PEAK`.

Each line is one cause. Stackweight applies the edits one at a time and prices the whole system
again after each, so the lines always add up to the difference exactly. That also shows what nobody
edited: the third server takes a third of the replies from the other two, so they send out less.

The lines come in this order:

1. Costs an earlier version could not price and this one can.
2. Changes in the provider's prices, with `--prices-after`.
3. Changes in the load definition, with `--load-after`, one key at a time.
4. Edits in the code, each followed by what moved because of it.

"Not priced" means that no price is known, never that it is free. When a size or a setting without a known
price takes the place of one with a price, the first line says so and gives no difference, since losing a
price is not a saving: `cost not known: 2 resources have no price any more ($161 before, $4.65 without)`.
A limit on the cost then stops the build.

When a version has very many edits,
like ones are taken together; the lines still add up.

Resources are matched even when their address changed. A resource moved to a module, renamed, or
written again in another framework is the same one when its kind, its name in the cloud, its settings
and its neighbours say so. The last line then says how many have another address. The order of files,
of blocks such as disks, and of keys never matters.

The load part shows how many users each version holds before a limit is reached, what is full first,
and which edits helped or made it worse. It needs `--load`, and a count driver named for people, such as
`users`: see [Drivers](../definitions.md#drivers).

When an edit changes how something scales, such as its largest size, a rule or a plan, the lines under `Scaling:`
say what and what it can add at the peak: see [Autoscaling and load distribution](scaling.md#in-the-web-app).

`STATUS` in the last table is `added`, `removed`, `changed`, or `follows` when nobody edited the resource
and its cost moved because of another edit.

## A comment on a pull request

`--format markdown` writes a short text for a comment: the total, the largest causes, the load, and the rest
folded away. Names from the code are escaped, so they cannot add links or mentions. `--title` changes its
heading.

```sh
uv run stackweight compare $SHOP after --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --load $SHOP/load.yaml --copy staging \
  --format markdown --title "Cost and load" --out comment.md
```

The command writes the file and posts nothing. In a project, [`stackweight scan --comment`](pull-requests.md) does both. [In a pipeline](load.md#in-a-pipeline) has complete files for
GitHub Actions and GitLab CI that run it for every pull request.

```markdown
### Cost and load: $211 a month more ($4,633 to $4,844, 5%)

The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241.

| A month | What | Why | Deployment |
| ---: | --- | --- | --- |
| +$493 | api-3 added | m6i.large server in ap-south-1 | base |
| -$418 | 2 api servers send out less data | Internet egress: 13,609 to 9,072 GB a month | base |
| +$135 | resize given more memory | memory\_size: 1024 to 2048 | photos |
| $0.00 | 1 smaller change | | |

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

The code can be the same on both sides. This asks what twice the users would cost, and whether the system
holds them:

```sh
sed 's/value: 200000/value: 400000/' $SHOP/load.yaml > load-next-year.yaml

uv run stackweight compare $SHOP $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --load $SHOP/load.yaml --load-after load-next-year.yaml --copy staging
```

```text
$3,627 a month more ($4,633 to $8,260, 78%)
The largest rise is resize (+$2,024).

 A MONTH  WHAT                                                            WHY                        WHERE
+2024.17  resize sends out more data [photos]                             users: 200,000 to 400,000  photos/main.tf:10
+1132.71  2 api servers send out more data [base]                         users: 200,000 to 400,000  infra/main.tf:6
...
Load, baseline:
  Still holds 397,241 users.
  Breaks with 400,000 users: api, CPU, needs 101% of what it can take.
  Load definition: makes it worse. api, CPU, 50% to 101%
...
```

And this what the provider's new prices do, with the price file you fetched last month and a new one:

```sh
stackweight compare infra infra --prices aws-november.jsonl.gz \
  --prices-after aws-december.jsonl.gz --load load.yaml
```

`--scenario FILE` looks at both versions under a [scenario](load.md#scenarios), such as more users or a
discount.

## In a script

`--format json` gives every figure as text with all its digits, so nothing is lost in rounding. The
fields are listed in [Comparison format](../reference/comparison.md). The difference is in
`delta_usd`:

```sh
stackweight compare before after --prices aws.jsonl.gz --format json | jq -r .delta_usd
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

To stop a change that the load would break at any hour of a day, use
[`stackweight load --check`](load.md#in-a-pipeline).

## Next

- [Scan from your terminal](agent.md): keep every version, and compare any two
- [See what changed between scans](history.md): the same comparison for every scan in the web app
- [Several deployments, one system](deployments.md)
