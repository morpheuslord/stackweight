<!-- Written by tools/ci/pypi_readme.py from the README.md at the root. -->

<p align="center">
  <img src="https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/logo-wordmark.svg" alt="Stackweight" width="420">
</p>

<p align="center">

[![CI](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml)
[![CodeQL](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml)
[![Docs](https://github.com/morpheuslord/stackweight/actions/workflows/pages.yml/badge.svg?branch=main)](https://morpheuslord.github.io/stackweight/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/morpheuslord/stackweight/badge)](https://scorecard.dev/viewer/?uri=github.com/morpheuslord/stackweight)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18398/badge)](https://www.bestpractices.dev/projects/18398)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/morpheuslord/stackweight/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![Conventional Commits](https://img.shields.io/badge/commits-conventional-informational)](https://www.conventionalcommits.org/)

</p>

# Stackweight

**See what your infrastructure does under load before you deploy it: how much it carries, what
breaks first, what would fix it, and what all of that costs.**

Stackweight reads your infrastructure code without running it. Tell it what your users do, and it
follows every request through load balancers, servers, queues and databases, across clouds if need
be. It names the part that fills up first and how far your load can grow until then, plays a spike
or a busy day through the stack step by step, and prices the month from that same load. It runs on
your own hardware, and your code stays there.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-load-dark.png">
  <img src="https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-load-light.png" alt="A scan under load: what the users do on the left, the stack in the middle with a meter on every resource, and on the right the primary database at 208 percent of the writes it can take, full at 480 users." width="100%">
</picture>

[Documentation](https://morpheuslord.github.io/stackweight/) ·
[Quick start](#quick-start) ·
[Load definitions](https://github.com/morpheuslord/stackweight/blob/main/docs/definitions.md) ·
[Run the web app](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/homelab.md) ·
[Changelog](https://github.com/morpheuslord/stackweight/blob/main/CHANGELOG.md)

## What it tells you

| Question | Answer |
| --- | --- |
| Will it hold? | How full every CPU, disk, connection pool, port range and quota is at average and at peak load, with response times for each action (average, median, 95th and 99th percentile). |
| What breaks first? | Every limit in order, with the multiple of today's load at which it is full. |
| What does a spike do? | A day, a week, a launch, a spike or your own traffic figures, played through the stack: scaling that comes too late, queues that grow, credits that run out, requests that fail and are tried again. |
| Does autoscaling keep up? | The rules in the code, played through the same load: how many instances run at each hour, why each one was added, when it was ready, and what it cost. |
| Who answers a request? | The rules, weights and canary shares of load balancers, API gateways, CDNs and Ingresses, down to the instances and zones. |
| What would fix it? | Changes that were played through the same load again, each with its price for a month and whether it holds. |
| What does one tap set off? | One action followed from hop to hop through queues, functions and clouds, with the calls, the time and the cost of each. |
| What does it cost? | Every resource priced from the providers' published prices for the load you described, hidden costs such as NAT processing and cross-zone traffic included. |
| What did my change do? | Every scan kept as a version, on branches. Any two compared: what each edit costs, and how many users the system holds before and after. |
| Who can reach it? | The way in to every resource, from the stack's own rules, and the steps of a request that a rule would block. |

What Stackweight cannot know, it shows as unknown and says why. An unknown is never counted as zero.

### How this differs from an estimate of cost alone

| | An estimate of cost alone | Stackweight |
| --- | --- | --- |
| Starts from | The resources in the code | The resources, and what your users do |
| Usage figures (requests, traffic, storage operations) | You work them out and type them in | Follow from the load, and move when it moves |
| A smaller server | Is cheaper | Is cheaper, and is full at so many users |
| Autoscaling | A number of instances you pick | Grows and shrinks with the load, with the delays of the platform |
| A pull request | What the bill gains | What the bill gains, why, and what the system then holds |

## Quick start

You need [Git](https://git-scm.com/), Python 3.12 or newer and
[uv](https://docs.astral.sh/uv/getting-started/installation/). No cloud account is involved.

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
```

The repository holds the code of a small shop: a load balancer, API servers that scale with their
CPU, a queue with a worker, and a database. It comes with made-up prices, so this works offline:

```sh
FIXTURES=packages/core/tests/fixtures
uv run stackweight prices import $FIXTURES/pricing/snapshots/aws_realistic.rows.jsonl \
  --out shop-prices.jsonl.gz --source "made-up prices"
```

Now send it five times its usual load, for 40 minutes:

```sh
uv run stackweight load $FIXTURES/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz \
  --definitions $FIXTURES/definitions/aws_autoscaled.yaml \
  --profile spike:to=5,rise=2m,hold=40m
```

It prints response times, every limit, and this, shortened here:

```text
Requests: 983,500, 21,146 failed (2.2%)
Breaks first: aws_autoscaling_group.api: CPU is over capacity from 00:31 for 5.6 min, needing 204% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 3.5 min later and a new instance needs another 2 min to serve.

What holds together, 283.96 USD more per month:
  1. aws_instance.worker[0]: run 2 instances instead of 1, 62.78 USD more per month
  2. aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month

Cost of this time: 4.93 USD, 2.21 USD more than at the usual load
Without a profile: 1111.66 USD per month
```

Six servers could carry this load. The spike still fails a quarter of the requests for a few
minutes, because the servers arrive too late. An average, or a price, would not have shown it.

### Your own stack

Install the package (or keep using the clone with `uv run`; `load`, `compare` and the commands that
work like git need 1.0.2 or newer) and fetch the published prices of the services you use:

```sh
pip install stackweight        # on a Mac, from the release after 1.0.2: brew install morpheuslord/tap/stackweight
stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz \
  --service AmazonEC2 --service AmazonRDS --service AWSELB \
  --service AmazonVPC --service AWSDataTransfer
```

Describe the load in a file, here `load.yaml`. Twenty thousand users open 60 pages a day, and a
page takes 18 ms of CPU on a server and 4 ms in the database:

```yaml
version: 1

drivers:
  users: {kind: count, value: 20000}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
  peak_factor: {kind: count, value: 3}

actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      path: [aws_lb.web]
      at: "aws_instance.api[*]"
      reply: 30KB
      steps:
        - {do: compute, time: 18ms, label: Render the page}
        - {do: compute, to: aws_db_instance.main, time: 4ms, label: Queries}
```

Then ask:

```sh
stackweight evaluate ./infra --prices aws.jsonl.gz --definitions load.yaml
stackweight load ./infra --prices aws.jsonl.gz --definitions load.yaml --profile day:peak=3
stackweight compare ./before ./after --prices aws.jsonl.gz --load load.yaml
```

The names in the file are the addresses of your own resources. [Evaluate load and
bottlenecks](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/load.md) goes through it step by step, and
[Load definitions](https://github.com/morpheuslord/stackweight/blob/main/docs/definitions.md) lists everything the file can say. For the cost alone,
`stackweight estimate ./infra --prices aws.jsonl.gz` needs no load file.

### Keep every version, like git

`stackweight` also works like git, on your machine alone or with a server. One `scan` reads the base and every
other deployment together, whatever each is written in and whichever cloud it is on, and says what
your change does before anything is saved. Try it on the photo shop in the repository: servers on AWS, a
function, an archive on Azure, and a staging copy.

```sh
cp -r $FIXTURES/systems/photo_shop shop
for cloud in aws azure; do
  uv run stackweight prices import $FIXTURES/pricing/snapshots/photo_shop_$cloud.rows.jsonl \
    --out shop-$cloud.jsonl.gz --source "made-up prices"
done
cd shop
uv run stackweight init
mv load.yaml .stackweight/load                       # what its users do
uv run stackweight define --copy staging --yes       # a test copy, with a total of its own
uv run stackweight scan --prices ../shop-aws.jsonl.gz --prices ../shop-azure.jsonl.gz
uv run stackweight push -m "The shop as it is"
```

Now add a third API server and ask what that does:

```sh
sed -i 's/count         = 2/count         = 3/' infra/main.tf
uv run stackweight diff
```

```text
base: changed. archive, photos, staging: same

  + api-3              +$493   m6i.large server in ap-south-1
  ↳ 2 api servers      −$418   because api-3 is new. Internet egress: 13,609 to 9,072 GB a month
  ~ 1 smaller change     +$0

  Price   $4,633 to $4,709    +$76
  Holds   397,241 to 595,862 users
```

`push` records it, `log` lists every version, and `branch`, `merge`, `undo` and `blame` do what their names say.
[Scan from your terminal](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/agent.md) is the guide. `stackweight define` asks what the code
can't say, such as how many users there are, and [writes the load file](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/define.md) for you.

### In a build, and while it runs

- **On a pull request**, `stackweight scan --comment --fail-if "cost>+10%" --fail-if "users<100000"` writes one comment:
  what the change costs and why, how many users the system then holds, and what would break first. Past a limit the
  check turns red. [A GitHub Action and a GitLab template](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/pull-requests.md) do it in a few lines.
- **`--require-tag owner`** ends a build when a resource misses a tag, and `"env=prod|staging"` says which values are
  right. [Tags that resources must have](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/pull-requests.md#tags-that-resources-must-have) has the rules.
- **`stackweight load --check`** ends a build when something breaks under load or an answer takes longer than its goal.
- **[Alerts](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/alerts.md)** say by mail, in Slack or to a webhook when a project passes its budget, holds
  too few users, gets a new weakest part, or when a provider changes a price.

## What it reads

Nothing is run, no cloud is asked, and none of these tools has to be installed.

| Written in | What is read | Guide |
| --- | --- | --- |
| Terraform | Modules, variables, `count`, `for_each`, `dynamic` blocks | [Terraform](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/terraform.md) |
| Ansible | Playbooks, roles, inventories, the AWS, Azure and Google Cloud modules | [Ansible](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/ansible.md) |
| CloudFormation, AWS SAM | YAML and JSON templates, nested stacks, conditions, every function | [CloudFormation](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/cloudformation.md) |
| AWS CDK | The `cdk.out` that `cdk synth` writes, with every stage | [CDK](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/cdk.md) |
| Azure ARM | Templates, parameter files, nested and linked templates | [ARM](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/azure-arm.md) |
| Bicep | Files, modules, loops, parameter files | [Bicep](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/bicep.md) |
| Kubernetes | Manifests, Kustomize overlays and Helm charts, on Amazon EKS, Azure AKS, Google GKE or a cluster you run yourself | [Kubernetes](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/kubernetes.md) |

One system can mix them. A Terraform base, a CloudFormation stage and an archive on another cloud are
[read together](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/deployments.md), counted once and put under one load, and a
staging copy gets a total of its own.

Prices come from the public lists of AWS, Azure and Google Cloud, and from the pricing pages of
Cloudflare, Vercel, Netlify, Supabase, Neon, MongoDB Atlas, Upstash, Twingate and Tailscale. Google Cloud's list needs
a free API key. Services that your app only calls, such as a payment provider, can be
[given a price and a limit](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/outside-services.md).
[Catalog coverage](https://github.com/morpheuslord/stackweight/blob/main/docs/catalog/coverage.md) lists every resource type.

## The web app

The same engine behind a web app, for you or for a team, in a light and a dark theme. Move a slider,
such as the number of users, and every meter, price and bottleneck follows.

| | |
| --- | --- |
| ![A day played through the stack. It breaks when the database is asked for more writes than it can take, and the chart marks when.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-overtime-light.png) | ![One shared photo followed through every deployment and cloud, with the calls, the load and the price of each step.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/request-flow-light.png) |
| **Load over time.** What breaks during a day or a spike, when, and what helps | **Request flow.** Everything one action sets off, through queues and clouds |
| ![Two scans compared under load, with the corrections numbered on the diagram.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/compare-load-light.png) | ![The price of two scans compared, every edit with what it added or saved.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/compare-price-light.png) |
| **Load fixes.** Where the load was, and which correction helped how much | **What changed.** Every step from the old price to the new one |
| ![The history of a project: a line of prices over the scans and one row for each scan.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/history-light.png) | ![The deployments of one system, each with its framework, cloud and price.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/deployments-light.png) |
| **History.** Every scan kept as a version, on branches you can compare and merge | **Deployments.** Several frameworks and clouds as one system |

It also has scenarios, an editor for load definitions, alerts, an access map, a library of capacity figures with
their sources, organisations, teams and roles, single sign-on, and an audit log. The pictures show the
sample project of the app's demo mode. [Use the web app](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/web.md) and
[See what changed between scans](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/history.md) explain every screen.

### Run it

One machine with Docker is enough. A checkout of this repository and five commands start the API, the
workers, the web app, PostgreSQL, Redis and Caddy for HTTPS:

```sh
cd deploy/compose
cp .env.example .env            # set PUBLIC_BASE_URL
./generate-secrets.sh
docker compose --profile tls up -d
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

- [Docker Compose](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/homelab.md), with every setting and what the machine needs
- [Komodo and Cloudflare Tunnel](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/komodo.md): one file, passwords in `.env`
- [Behind your own reverse proxy](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/reverse-proxy.md)
- [Backups and upgrades](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/backups-and-upgrades.md)

Upload a zip, or work from your terminal. `stackweight login` and `stackweight remote` connect a folder to your
server, and `stackweight push` reads the code where it is and
[sends only the result](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/agent.md#what-is-sent). Your team sees the same history.

## Safe with your code

- Files are parsed, never executed. Uploads go through an extractor that refuses paths outside the
  archive, links and zip bombs, and the service that reads them has no route to the internet.
- On your machine, `stackweight` goes online only to download price lists, or to talk to the server you connected.
  A scan and a push send it the [parsed result](https://github.com/morpheuslord/stackweight/blob/main/docs/reference/parsed-stack.md), not your files. Passwords, keys
  and scripts in it are [replaced by `***`](https://github.com/morpheuslord/stackweight/blob/main/docs/reference/parsed-stack.md#what-is-hidden) first.
- Every release is signed and comes with SBOMs: [verify a release](https://github.com/morpheuslord/stackweight/blob/main/docs/verifying-releases.md).

The [security model](https://github.com/morpheuslord/stackweight/blob/main/docs/security-model.md) has the details. Report a vulnerability privately, as
[SECURITY.md](https://github.com/morpheuslord/stackweight/blob/main/SECURITY.md) says.

## Contributing

[ROADMAP.md](https://github.com/morpheuslord/stackweight/blob/main/ROADMAP.md) lists what comes next.
[CONTRIBUTING.md](https://github.com/morpheuslord/stackweight/blob/main/CONTRIBUTING.md) covers the development setup and the rules every change follows, and
[Architecture](https://github.com/morpheuslord/stackweight/blob/main/docs/architecture.md) how the parts fit together:

| Path | What it is |
| --- | --- |
| `packages/core` | The `stackweight` package: parsers, catalog, prices, load and cost engines, command line and agent |
| `apps/server` | The `stackweight-server` package: API, sign-in, access control, background jobs |
| `apps/web` | The Next.js web app |
| `deploy`, `docker` | The Docker Compose deployments and the container images |
| `docs` | The documentation site |

Everyone taking part follows the [code of conduct](https://github.com/morpheuslord/stackweight/blob/main/CODE_OF_CONDUCT.md), and
[GOVERNANCE.md](https://github.com/morpheuslord/stackweight/blob/main/GOVERNANCE.md) says how the project is run.

## Licence

Apache License 2.0. See [LICENSE](https://github.com/morpheuslord/stackweight/blob/main/LICENSE) and [THIRD_PARTY_NOTICES.md](https://github.com/morpheuslord/stackweight/blob/main/THIRD_PARTY_NOTICES.md).
