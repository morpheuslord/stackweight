# Scan from your terminal

`stackweight` reads your infrastructure code where it is, tells you what it costs and how many users it holds, and
keeps every version, the way git keeps your code. Terraform, Ansible, CloudFormation, CDK, ARM, Bicep and
Kubernetes are found by themselves. One command reads all of them together, also when they run on different clouds.

It works on your machine alone. With a server, your team sees the same history in the web app. Only results are
sent, never your code. [What is sent](#what-is-sent) has the details.

This page follows one shop from the first scan to a build that stops a costly change. The shop is in the
repository, with made-up prices, so you can type along and get the same figures. Only dates and ids differ.

## Your first push in five minutes

This gets the command from a clone, because the shop is in it, and makes a folder to try things in. There are
[other ways to get the command](#get-the-command). The shop runs on AWS, with an archive on Azure:

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
. .venv/bin/activate
FIXTURES=$PWD/packages/core/tests/fixtures

mkdir ../try-stackweight
cd ../try-stackweight
cp -r $FIXTURES/systems/photo_shop shop
rm -r shop/staging shop/load.yaml
for cloud in aws azure; do
  stackweight prices import $FIXTURES/pricing/snapshots/photo_shop_$cloud.rows.jsonl \
    --out $cloud.jsonl.gz --source "made-up prices"
done
stackweight prices import $FIXTURES/pricing/snapshots/gcp_kubernetes.rows.jsonl \
  --out gcp.jsonl.gz --source "sample prices"
cd shop
```

For your own code, go to its folder and start here. Make the folder a project:

```console
$ stackweight init
New project shop, kept in /home/ana/try-stackweight/shop/.stackweight
Next: stackweight scan
```

**With a server** you would sign in and connect the folder instead. A project is made when there is none of that name. The
server then has the prices, so leave out `--prices` in what follows, and a push says `Sent as` in place of `Saved as`:

```console
$ stackweight login https://sw.example.com
The page https://sw.example.com/activate is open.
Type this code there:   BRWT-X27B
Signed in as ana.
$ stackweight remote https://sw.example.com
New project shop, kept in /home/ana/try-stackweight/shop/.stackweight
Made the project acme/shop on the server.
Connected to Acme/shop.
```

Look at what is there. A scan records nothing. The price files are remembered, so you give them once:

```console
$ stackweight scan --prices ../aws.jsonl.gz --prices ../azure.jsonl.gz --prices ../gcp.jsonl.gz
shop, 3 deployments read together
  base      Terraform   AWS     ./infra       5   new
  archive   Terraform   Azure   ./archive     2   new
  photos    Terraform   AWS     ./photos      2   new

  Linked   photos uses events, in base

  Price   $550 a month

Nothing is saved yet. 8 things to fill in: how many people use it, how busy the busiest hour is, how busy api is and 5 more.   Next: stackweight define
```

The code can't say how many people use the shop. `define` asks. Press Enter to take what is in the
brackets:

```console
$ stackweight define
How many people use it? [1,000]
  200k
How many times busier than average is the busiest hour? [3]

How does work reach api?
  1  From people who use it
  2  On a schedule
  3  It has no work
[1] 1
How many requests does each person send to api in a day? [50]
  20
What does api use? One or more:
  1  shop-primary
  2  media
  3  photos
[1] 1,2
How does work reach resize?
  1  From events, when api is used
  2  From people who use it
  3  On a schedule
  4  It has no work
[1] 1
How many times does resize run for each request to api? [0.1]

What does resize use? One or more:
  1  shop-primary
  2  media
  3  photos
[nothing] 2,3
How much is kept in media now, such as 200GB? [leave open]
  4TB
How much is kept in photos now, such as 200GB? [leave open]
  3TB

A request to api now goes on like this, for 200,000 users:
  api            base       139 /s      -
  shop-primary   base       139 /s      -
  media          base      27.8 /s     1%
  events         base      13.9 /s      -
  resize         photos    13.9 /s     0%
  photos         archive   13.9 /s      -

The times and sizes of use_api and run_resize are starting figures. Set your own, in .stackweight/load.

Nothing is over its limit.   Next: stackweight push
```

[Fill in what the code can't tell](define.md) explains the questions. Now record it:

```console
$ stackweight push -m "The shop as it is"
  ok   3 deployments, 9 resources, nothing counted twice
  ok   prices found for AWS and Azure
  ok   load reaches every deployment
  ?    api-1, api-2, photos and 2 more have a part with no price, which the total leaves out

  Price   $1,373 a month
  Holds   576,000 users

Saved as #1 on main.
```

`ok` is checked and right. `?` is something to know about, and nothing to stop for. A part without a price is
named and left out of the total, never counted as $0.

Commit the new `.stackweight` folder to git, so that your team and your builds use the same settings:

```sh
git add .stackweight
git commit -m "Add Stackweight"
```

## Every day

Change your code as always. Here the shop gets a third API server: write `count = 3` in `infra/main.tf`. `status` says at
once what is different, without reading or pricing anything:

```console
$ stackweight status
shop, on main, at #1 The shop as it is

Changed since #1:
  changed   base   infra/main.tf

Next: stackweight scan
```

`scan` reads it all again and compares it with the last push. `diff` says why the price moved:

```console
$ stackweight scan
shop, 3 deployments read together
  base      Terraform   AWS     ./infra       6   1 added
  archive   Terraform   Azure   ./archive     2   no change
  photos    Terraform   AWS     ./photos      2   no change

  Linked   photos uses events, in base
  Clouds   archive to photos crosses from Azure to AWS, +4 ms, not priced
  Clouds   photos to archive crosses from AWS to Azure, +4 ms, $249 a month

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users

Nothing is saved yet.   Next: stackweight push
```

```console
$ stackweight diff
base: changed. archive, photos: same

  + api-3           +$117   m6i.large server in ap-south-1
  ↳ 2 api servers    −$42   because api-3 is new. Internet egress: 1,133 to 755 GB a month

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users
```

`+` is new, `-` is gone, `~` is changed, and `↳` follows from something else. Here the third server costs more, and
the other two send less data because of it.

Record it when you like what you see. On `main`, `push` shows the checks and asks where the scan goes:

```console
$ stackweight push -m "A third API server"
  ok   3 deployments, 10 resources, nothing counted twice
  ok   prices found for AWS and Azure
  ok   load reaches every deployment
  ?    api-1, api-2, api-3 and 3 more have a part with no price, which the total leaves out

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users

Save all 3 as
  1  the next commit on main, after #1
  2  a new scan, with a history of its own
[1] 1
Saved as #2 on main.
Skip the question with --commit or --new-scan.
```

The next commit is the usual answer. A new scan starts a history of its own, for a system that has nothing to do with
this one.

`log` lists the scans. `show` tells everything about one:

```console
$ stackweight log
  #2   A third API server (HEAD -> main)   Ana   2026-12-25 20:24   $1,449   +$76   864,000 users
  #1   The shop as it is                   Ana   2026-12-25 20:23   $1,373          576,000 users
```

```console
$ stackweight show
#2  A third API server
Ana, 2026-12-25 20:24, after #1

  base      Terraform   infra       6
  archive   Terraform   archive     2
  photos    Terraform   photos      2

base: changed. archive, photos: same

  + api-3           +$117   m6i.large server in ap-south-1
  ↳ 2 api servers    −$42   because api-3 is new. Internet egress: 1,133 to 755 GB a month

  Price   $1,373 to $1,449    +$76
  Holds   576,000 to 864,000 users
```

With a server, `show` also has the address of the scan's page.

### When one can't be read

A push is all or nothing, so the history never holds half a system. Write `count = 4` for a sale, and put a line with
one `}` too many at the end of `photos/main.tf`:

```console
$ stackweight push -m "Room for the sale"
  ok   base, archive
  no   photos   photos/main.tf, line 25: unexpected input

Nothing was saved, because one of the 3 couldn't be read.
Fix it and push again, or keep the last good version of photos:
  stackweight push --keep photos
```

```console
$ stackweight push --keep photos -m "Room for the sale"
  ?    api-1, api-2, api-3 and 4 more have a part with no price, which the total leaves out
  Price   $1,449 to $1,525    +$76
  Holds   864,000 to 1,152,000 users
Saved as #3 on main. photos is still from #2, and says so everywhere.
```

Take the extra `}` out again.

### Look back

| To see | Command |
| --- | --- |
| Why two scans differ | `stackweight diff 1 2` |
| Your files against a scan | `stackweight diff 1` |
| Only the deployments | `stackweight diff 1 2 --stat` |
| Two versions of the load | `stackweight diff load@1 load@2` |
| Who last changed a resource | `stackweight blame api-1` |

```console
$ stackweight blame api-1
infra:aws_instance.api[0] in base, infra/main.tf line 6

  tags                {"Name": "shop-api-1"}                        #1   Ana   2026-12-25 20:23   $138 a month
  root_block_device   [{"volume_size": 30, "volume_type": "gp3"}]   #1   Ana   2026-12-25 20:23   $138 a month
  instance_type       m6i.large                                     #1   Ana   2026-12-25 20:23   $138 a month
  ami                 ami-0f5ee92e2d63afc18                         #1   Ana   2026-12-25 20:23   $138 a month
```

A load definition has versions of its own. This is from later in the same history, after `api_requests_per_user` in
`.stackweight/load` went from 20 to 15:

```console
$ stackweight diff load@3 load@4
  ~ api_requests_per_user   20 to 15
  Price   $1,724 to $1,547    −$177
  Holds   576,000 to 768,000 users
```

You can name a scan as in git: `2` or `#2`, a branch, a tag, `HEAD`, `HEAD~1`, a short id, or
`main..bicep` for two at once.

### Go back

`undo` makes the scan before the newest one again. `undo 3` or `restore 3` goes back to `#3`. It is a new
scan with the old content, so nothing is lost. This one is from later as well, after `#9`:

```console
$ stackweight undo
Back to #7, Merge bicep. It is #10 on main.
No scan is deleted, and neither your code nor what is running was touched.
```

It changes what Stackweight has recorded, and the load file when you didn't edit it. For your code, use git.

Give a scan a name with `stackweight tag v1 1`. `stackweight live 1` marks the one that is running for real. On a
server only a maintainer may say what is live: from a terminal signed in with
[`stackweight login --allow-changes`](sign-in.md#let-a-terminal-change-projects), or in the web app under **Mark as
live** in the scan's menu.

## Several deployments and clouds

Every folder that is deployed on its own is a deployment. The first one is the base. To add a stage, put its folder
into the repository and scan. Here is a service on Kubernetes beside a shop on AWS and Azure:

```yaml title="k8s/feed/feed.yaml"
apiVersion: apps/v1
kind: Deployment
metadata:
  name: feed
  namespace: shop
spec:
  replicas: 2
  selector:
    matchLabels: {app: feed}
  template:
    metadata:
      labels: {app: feed}
    spec:
      containers:
        - name: feed
          image: example/feed:1
          env:
            - {name: QUEUE_URL, value: "https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events"}
          resources:
            requests: {cpu: 250m, memory: 256Mi}
            limits: {cpu: "1", memory: 512Mi}
```

```console
$ stackweight scan
shop, 4 deployments read together
  base      Terraform    AWS                ./infra        7   no change
  archive   Terraform    Azure              ./archive      2   no change
  photos    Terraform    AWS                ./photos       2   no change
  feed      Kubernetes   no cluster named   ./k8s/feed     1   new

  Linked   feed uses events, in base
  Linked   photos uses events, in base
  Clouds   archive to photos crosses from Azure to AWS, +4 ms, not priced
  Clouds   photos to archive crosses from AWS to Azure, +4 ms, $249 a month

Nothing is saved yet. 3 things to fill in: what feed runs on, how busy feed is and what feed uses.   Next: stackweight define
```

Kubernetes files name no cloud, so `define` asks which one. The answer is Google Cloud, where the rest of the
shop isn't:

```console
$ stackweight define
What does feed run on?
  1  Amazon EKS
  2  Azure AKS
  3  Google GKE
  4  A cluster of our own
[1] 3
Which region is feed in? [us-central1]

What kind of machine are its nodes? [e2-standard-4]

How does work reach feed?
  From events, when api is used
How many times does feed run for each request to api? [0.1]

What does feed use? One or more:
  1  shop-primary
  2  media
  3  photos
[nothing] 1

A request to api now goes on like this, for 200,000 users:
  api            base       139 /s       -
  shop-primary   base       139 /s       -
  media          base      27.8 /s      1%
  events         base      13.9 /s       -
  feed           feed      13.9 /s     35%
  resize         photos    13.9 /s      0%
  photos         archive   13.9 /s       -

The times and sizes of run_feed are starting figures. Set your own, in .stackweight/load.

Nothing is over its limit.   Next: stackweight push
```

```console
$ stackweight push -m "Add the feed on Google Cloud" --commit
  ?    api-1, api-2, api-3 and 5 more have a part with no price, which the total leaves out
  Price   $1,525 to $1,724    +$199
  Holds   1,152,000 to 576,000 users
Saved as #4 on main.
```

Fewer users fit now, because the feed is full before the API is. `define --edit` changes the numbers it was given, and
more pods in the manifest let it hold more.

`Clouds` in a scan names the data that goes from one cloud to another, how long the way is and what it
costs. A base on one cloud and any number of stages on others are read, checked and pushed together.

- **It is in another repository.** Name it with its folder: `stackweight scan --with feed=../feed/k8s`. Or run
  `stackweight clone shop` in that repository. It then pushes its own part, and leaves the others as they are.
- **It is a test copy.** `stackweight define --copy staging` gives it a total of its own.
- **Two of them declare the same thing.** It is counted once. The scan says where, and `define --owner` changes it.
- **Some folders are no part of it.** `stackweight config ignore "examples,old"`, or name those that are:
  `stackweight scan infra k8s`.
- **It needs values.** `--var-file`, `--var`, `--workspace` and `--extra-var` work as for
  [`stackweight parse`](../reference/cli.md#stackweight-parse). Files and the workspace are remembered.

[Several deployments in one system](deployments.md) has more on copies, owners and links.

## Branches

Try something without touching `main`:

```console
$ stackweight branch cheaper
On branch cheaper, from scan #4.
```

Push there as often as you like, look at `stackweight diff main cheaper`, and merge it or delete it. Your git branch and
this one are separate. `switch main` goes back; your files stay as they are.

### Change a framework

A new deployment may go on `main`. A deployment that changes its framework needs a branch, so that both can be
compared first. Go back with `stackweight switch main`, delete `archive/main.tf` and write the same storage in Bicep:

```bicep title="archive/main.bicep"
resource photos 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'shopphotoarchive'
  location: 'centralindia'
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
}
```

```console
$ stackweight scan
archive was Terraform and is Bicep now. Nothing was saved.
Put it on a branch:   stackweight branch bicep
```

```console
$ stackweight branch bicep
On branch bicep, from scan #4. The other 3 deployments come along unchanged.
```

```console
$ stackweight push -m "Move the archive to Bicep"
  ?    photos has no price, so the total leaves it out
  ?    api-1, api-2, api-3 and 4 more have a part with no price, which the total leaves out
  ?    .stackweight/load names archive:azurerm_storage_account.photos, which is bicep.azurerm_storage_account.photos now
  ?    no load reaches archive
  Price   $1,724 to $1,350    −$374
Saved as #5 on bicep.
```

The load file still names the old address, so nothing uses the archive any more. The price fell for that reason
only. In `.stackweight/load`, put `bicep.azurerm_storage_account.photos` in place of
`archive:azurerm_storage_account.photos`, and push again:

```console
$ stackweight push -m "Point the load at the new archive"
  ?    api-1, api-2, api-3 and 5 more have a part with no price, which the total leaves out
  Price   $1,350 to $1,724    +$374
Saved as #6 on bicep.
```

```console
$ stackweight diff main bicep
archive: Terraform to Bicep. base, photos, feed: same

  - archive   +$0   Resource group in centralindia

  Price   $1,724 in both
  Holds   576,000 users in both
```

The same storage costs the same, whatever it is written in. Merge it:

```console
$ stackweight switch main
On branch main, at #4. Your code is left as it is.
```

```console
$ stackweight merge bicep
main takes archive and the load from bicep. Its Terraform history stays.
```

```console
$ stackweight log --graph
  *     #7   Merge bicep (HEAD -> main)                  Ana   2026-12-25 20:24   $1,724     +$0   576,000 users
  | *   #6   Point the load at the new archive (bicep)   Ana   2026-12-25 20:24   $1,724   +$374   576,000 users
  | *   #5   Move the archive to Bicep                   Ana   2026-12-25 20:24   $1,350   −$374   576,000 users
  *     #4   Add the feed on Google Cloud                Ana   2026-12-25 20:24   $1,724   +$199   576,000 users
  *     #3   Room for the sale                           Ana   2026-12-25 20:24   $1,525    +$76   1,152,000 users
  *     #2   A third API server                          Ana   2026-12-25 20:24   $1,449    +$76   864,000 users
  *     #1   The shop as it is                           Ana   2026-12-25 20:23   $1,373           576,000 users
```

### When both sides changed the same

A merge goes deployment by deployment. What only one side changed is taken. When both changed one, nothing is saved until
you choose. Here a branch `big` gave the function 2,048 MB (`#8`), and `main` gave it 1,536 (`#9`):

```console
$ stackweight merge big
error: both branches changed the same thing, so nothing was saved:
  photos was changed on both sides, in different ways
Say which side counts for each, then it goes on:
  stackweight merge --continue --ours photos     keeps main's
  stackweight merge --continue --theirs photos   takes big's
Or stop with stackweight merge --abort.
```

`stackweight merge --abort` forgets it. To follow the rest of this page, do that and run `stackweight undo`, which makes
`#7` again as `#10`. Give the function its 1,024 MB back, write 15 in place of 20 for `api_requests_per_user` in
`.stackweight/load`, and push:

```console
$ stackweight push -m "Fewer requests per person" --commit
  ?    api-1, api-2, api-3 and 5 more have a part with no price, which the total leaves out
  Price   $1,724 to $1,547    −$177
  Holds   576,000 to 768,000 users
Saved as #11 on main.
```

## With your team

Somebody else connects with `clone`, in their own checkout of the code. When `.stackweight` is in git, `pull` is
enough:

```console
$ stackweight clone shop
This folder is shop now, on main at #11.
Next: stackweight scan
```

When two people push, the second one hears of it, and nothing is overwritten:

```console
$ stackweight push -m "Room for the database" --commit
error: main has a newer scan, #12 by ben. Nothing was saved
Get it first with stackweight pull, then push again.
```

```console
$ stackweight pull
main is at #12 now: More memory for the resizer, by ben
Your code is left as it is. Get the newest code with git before you push.
```

A push records the files in your folder. Without their code it would take their change back. `fetch` only looks at what is new. Scans that you
made offline go on top of theirs.

## Without a connection

Work on a train. Scans are kept here and go with the next push, in order:

```console
$ stackweight push -m "Even more memory" --offline
  ok   4 deployments, 11 resources, nothing counted twice
  ok   load reaches every deployment
  ?    there is no price, because https://sw.example.com was not asked

  Holds   not known: the size of api-1, api-2, api-3 and api-4 comes with a price, which is missing

Save all 4 as
  1  the next commit on main, after #13
  2  a new scan, with a history of its own
[1]
Saved as f331536 on main. It goes to the server with the next push.
Skip the question with --commit or --new-scan.
```

```console
$ stackweight status
shop, on main, at f331536 Even more memory
1 scan to push.
No file changed since f331536.
```

```console
$ stackweight push
Sent as #14 on main.
Nothing changed since #14.
```

Prices come from the server, so there are none until then. The size of a server comes with its price. That is why
nothing is said about how many users it holds. The number `f331536` is the scan's own id; it gets its `#` on the server.

### Without a server

Nothing needs one. Give price files once; they are remembered:

```sh
stackweight prices fetch aws --service AmazonEC2 --service AmazonRDS --service AmazonS3 \
  --region ap-south-1 --out aws.jsonl.gz
stackweight scan --prices aws.jsonl.gz
```

[Estimate monthly cost](estimate.md) says more about price files. Later, `stackweight remote https://sw.example.com`
connects the folder, and the next push sends every scan you made, in order and on its branch.

## In a build

On GitHub and GitLab, [a ready-made action and template](pull-requests.md) do all of this in a few lines. Here is what they
do, for a build of your own.

On a pull request, `scan` compares its files with the newest scan and stops the build when a limit is passed. After the
merge, `push` records it. Here somebody asks for two more API servers, `count = 6`:

```console
$ stackweight scan --fail-if "cost>+3%" --markdown comment.md
shop, 4 deployments read together
  base      Terraform    AWS            ./infra        9   2 added
  archive   Bicep        Azure          ./archive      1   no change
  photos    Terraform    AWS            ./photos       2   no change
  feed      Kubernetes   Google Cloud   ./k8s/feed     1   no change

  Linked   feed uses events, in base
  Linked   photos uses events, in base
  Clouds   archive to photos crosses from Azure to AWS, +4 ms, not priced
  Clouds   photos to archive crosses from AWS to Azure, +4 ms, $187 a month
  Clouds   base to feed crosses from AWS to Google Cloud, +205 ms, $2.87 a month
  Clouds   feed to base crosses from Google Cloud to AWS, +205 ms, not priced

  Price   $1,547 to $1,699    +$152

Nothing is saved yet.   Next: stackweight push
note: the cost leaves out what has no price: api-1, api-2, api-3, api-4, api-5 ...
limit passed: cost>+3%: $1,547 to $1,699, +9.8%
```

The exit code is 5. `comment.md` has the reasons, ready for a comment or a job summary. In a build, `--comment` writes them on
the pull request. `--require-tag` also stops a change whose resources
[miss a tag](pull-requests.md#tags-that-resources-must-have). `--ci` prints JSON instead of the
text and never asks. [Limits](compare.md#in-a-build-with-a-project) are explained there.

The job needs an address and a key:

1. In the web app open **History**, then **Agent**, and make a key for the project. Allow it to **Read results**: without
   that there is nothing to compare with.
2. Keep it as a secret named `STACKWEIGHT_AGENT_KEY`.
3. Commit `.stackweight/project` and `.stackweight/load`. A build starts without the history and gets the newest scan by
   itself.

| Variable | Meaning |
| --- | --- |
| `STACKWEIGHT_AGENT_URL` | The server the key is for |
| `STACKWEIGHT_AGENT_KEY` | The key |
| `STACKWEIGHT_AGENT_KEY_FILE` | A file that holds the key, instead of `STACKWEIGHT_AGENT_KEY` |
| `STACKWEIGHT_AGENT_PROJECT` | The project's id, when there is no `.stackweight/project` |
| `STACKWEIGHT_AGENT_CA_BUNDLE` | PEM file of certificate authorities, for a server with a private one |

### GitHub Actions

```yaml
name: Stackweight

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

env:
  STACKWEIGHT_AGENT_URL: https://sw.example.com

jobs:
  stackweight:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - run: python -m pip install "stackweight==<version>"
      - name: Check the change
        if: github.event_name == 'pull_request'
        env:
          STACKWEIGHT_AGENT_KEY: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
        run: stackweight scan --fail-if "cost>+10%" --fail-if "users<100000" --markdown comment.md
      - name: Show why
        if: always() && github.event_name == 'pull_request'
        run: test ! -f comment.md || cat comment.md >> "$GITHUB_STEP_SUMMARY"
      - name: Record it
        if: github.event_name == 'push'
        env:
          STACKWEIGHT_AGENT_KEY: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
          MESSAGE: ${{ github.event.head_commit.message }}
        run: stackweight push --commit -m "$MESSAGE"
```

GitHub gives no secrets to a pull request from a fork, so the check fails there. Don't use `pull_request_target` to get
around it: code nobody has looked at would then run with your key.

### GitLab CI/CD

Add `STACKWEIGHT_AGENT_KEY` as a masked variable. Only protected branches see a protected variable, so leave that off
if merge requests are to be checked.

```yaml
.stackweight:
  image: python:3.13-slim
  variables:
    STACKWEIGHT_AGENT_URL: https://sw.example.com
  before_script:
    - python -m pip install "stackweight==<version>"

check:
  extends: .stackweight
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  script:
    - stackweight scan --fail-if "cost>+10%" --markdown comment.md
  artifacts:
    when: always
    paths: [comment.md]

record:
  extends: .stackweight
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  script:
    - stackweight push --commit -m "$CI_COMMIT_TITLE"
```

## Get the command

On a Mac, install it with [Homebrew](https://brew.sh):

```sh
brew install morpheuslord/stackweight-tap/stackweight
```

Anywhere, install the Python package (Python 3.12 or later):

```sh
python -m pip install stackweight
```

or download one file from the [GitHub releases](https://github.com/morpheuslord/stackweight/releases). It needs no
Python and has all the commands:

| Platform | File |
| --- | --- |
| Linux x86_64 | `stackweight-agent-linux-x86_64` |
| Linux arm64 | `stackweight-agent-linux-aarch64` |
| Windows x86_64 | `stackweight-agent-windows-x86_64.exe` |
| macOS on Apple silicon (M1 and later) | `stackweight-agent-macos-arm64` |
| macOS on Intel | `stackweight-agent-macos-x86_64` |

[Verifying releases](../verifying-releases.md#verify-an-agent-executable) shows how to check it. On Linux and macOS,
make it executable with `chmod +x`, and call it `stackweight`. macOS stops a file that came through a browser;
[On a Mac](../verifying-releases.md#on-a-mac) has the command for it.

The macOS files and Homebrew work from the first release after 1.0.2. With 1.0.2 and older, use `pip` on a Mac.

### Tab completion

It completes commands, options, branches, tags, scans and resources. Homebrew sets it up for you. Otherwise:

```sh
stackweight completion bash > ~/.local/share/bash-completion/completions/stackweight
stackweight completion zsh > "${fpath[1]}/_stackweight"
stackweight completion fish > ~/.config/fish/completions/stackweight.fish
```

## The .stackweight folder

It is found from any folder below it, like `.git`.

| File | What it is | In git |
| --- | --- | --- |
| `project` | Name, server, deployments and settings. `stackweight config` and `project` change it | yes |
| `load` | What your users do: the [load definition](../definitions.md) | yes |
| `overlaps` | Which deployment counts what two declare, once you said so | yes |
| `history/` | The scans on this machine | no; its `.gitignore` says so |

There is never a key in it. Everything can be edited by hand. `stackweight config` lists the settings:

```console
$ stackweight config
  name          shop                                                  What the project is called
  author        -                                                     Who scans made here are by
  load          -                                                     Where the load definition is, instead of .stackweight/load
  workspace     -                                                     The Terraform workspace
  environment   -                                                     The environment the code is read for, such as prod
  prices        ../aws.jsonl.gz, ../azure.jsonl.gz, ../gcp.jsonl.gz   Price snapshot files, separated by commas
  var_files     -                                                     Files with values, separated by commas
  ignore        -                                                     Folders that are no part of the system, separated by commas
  paths         -                                                     The only folders to read, separated by commas
  elsewhere     -                                                     Deployments whose code is in another folder, separated by commas
```

Two commands at the same time wait for each other. Every file is replaced in one go, so a crash or a full disk
leaves the last good version.

## What is sent

A scan with a server asks it for prices and sends the same as a push. The server works the figures out and forgets
them. A push is kept.

| Sent | Never sent |
| --- | --- |
| Resources, their settings and how they are linked | Your code, comments and templates |
| File names and line numbers | Variable files, state files and `.env` files |
| The load definition | Passwords, keys, tokens and scripts: they are [replaced by `***`](../reference/parsed-stack.md#what-is-hidden) |
| Your message, and the name of your deployments, branches and tags | Your key for any other server |

`--with-code` also sends the code files, but only when a maintainer allowed it for the project. Files that usually hold values
(`.tfvars`, `.tfstate`, `.env` and vaults) stay here even then, and so does a file with a password or key written in it: the
push names it. To see what is sent, write it to a file with
`stackweight parse . --out stack.json`.

- The address must use HTTPS. Plain HTTP works only for a server on your own machine, with `--allow-http`.
- Certificates are checked against the system's authorities, or those in the file given with `--ca-bundle`. `HTTPS_PROXY`
  and `NO_PROXY` are used.
- Redirects are not followed, so a key never goes to another address.
- A push that may have arrived is not sent twice.

## When something is wrong

| Message | What to do |
| --- | --- |
| `no infrastructure code found` | You are in another folder. Go to the one with your code, or name it with `--with NAME=PATH`. |
| `main has a newer scan` | Somebody else pushed. Run `stackweight pull`, get their code with git, and push again. |
| `was Terraform and is Bicep now` | A deployment changed its framework. Take the line that is shown: `stackweight branch bicep`. |
| `photos is gone` | Its folder isn't there any more. If it moved, name it: `--with photos=../photos`. |
| `can't be read` | The file and the line are shown. Fix it, or take the last good version with `push --keep NAME`. |
| `.stackweight/load names ..., which is not in the code` | The resource was renamed or removed. Change its name in the load file, or run `stackweight define`. |
| `no load reaches archive` | Nothing your users do gets there, so only its fixed costs count. `stackweight define --edit`, or edit the load file. |
| `the size of api-1 comes with a price, which is missing` | The price list doesn't have that machine. Refresh the prices, or add its region or service. |
| `you are not signed in` | `stackweight login`, or set `STACKWEIGHT_AGENT_URL` and `STACKWEIGHT_AGENT_KEY` in a build. |
| `This key can't read results` | The key may only send. Make one that may also **Read results**. |
| `there is no scan here to compare with` | A limit was given in a new project, or the server can't be reached. Push once from `main` first. |
| A certificate error | Give your authority's file with `stackweight remote URL --ca-bundle FILE`. |

| Exit code | When |
| --- | --- |
| 0 | Done |
| 1 | Something could not be read or saved; the reason is printed |
| 2 | Wrong use, or a setting that is not valid |
| 3 | The server could not be reached or refused |
| 5 | A `--fail-if` limit was passed |

## The earlier commands

`stackweight agent login`, `scan`, `status` and `scans` still work and did not change. `agent scan PATH` sends one folder as
a new scan and keeps nothing here. They are in the [command-line
reference](../reference/cli.md#stackweight-agent-scan). For new work use the commands on this page: they show the price
before anything is sent, and keep the history.
