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

**Know what your infrastructure costs, how much load it carries and what breaks first, before
you deploy it.**

Stackweight reads Terraform, Ansible, CloudFormation, CDK, Azure ARM, Bicep and Kubernetes
code, Helm and Kustomize included, without running it, and maps the app from the client to the last service it calls: AWS, Azure, Google Cloud, Cloudflare, Vercel, Netlify,
hosted databases such as Supabase, Neon, MongoDB Atlas and Upstash, and outside APIs. It
prices every resource from the providers' own published prices, turns business numbers such as
users and requests into load on each component, names the one that saturates first, and says
who can reach what. It runs on your own hardware.

```sh
pip install stackweight
stackweight prices fetch aws --service AmazonEC2 --service AmazonRDS --region eu-west-1 --out aws.jsonl.gz
stackweight estimate ./my-terraform --prices aws.jsonl.gz
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-load-dark.png">
  <img src="https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-load-light.png" alt="The scan workspace: load drivers on the left, the stack drawn as nested provider, region, network, zone and subnet frames with a capacity meter on each resource, and the inspector for db primary at 208 percent of its write capacity on the right." width="100%">
</picture>

## Why Stackweight

| Question | What you get |
| --- | --- |
| What will this cost? | A line for every cost, with its quantity, unit price, SKU and where each input came from. Hidden costs such as public IPv4 addresses, NAT processing and cross-zone traffic have their own lines. |
| Will it hold? | Load on every resource for the users and requests you expect, measured against a benchmark library that cites its sources. |
| What breaks first? | A ranked list of bottlenecks and the point, as a multiple of today's load, where each one saturates. |
| What does one request do? | Each request step by step: the CPU work, the data it pulls and sends, the services it waits for, its time and its cost per million. |
| Who can reach it? | An access map from the stack's own rules: open to anyone, only through Cloudflare or CloudFront, or its own network. Steps that a rule would block are marked. |
| What if we change it? | Scenarios: edit sizes, counts and load on the diagram and compare cost and load side by side. |
| Can I trust it? | A price or value it cannot know is shown as unknown with the reason. It is never counted as zero. |

[Documentation](https://morpheuslord.github.io/stackweight/) ·
[Install](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/install.md) ·
[Deploy the web app](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/homelab.md) ·
[Changelog](https://github.com/morpheuslord/stackweight/blob/main/CHANGELOG.md)

## What it does

- **Safe ingestion.** A zip extractor that rejects path traversal, symlinks, encrypted
  entries, nested archives and zip bombs (entry count, streamed size and compression ratio
  limits), and a stack detector that finds the roots of each format and mixed stacks.
- **Safe YAML loading.** An alias-limited loader that refuses billion-laughs documents and
  Python object tags, and turns Ansible Vault values into explicit unknowns.
- **Terraform parsing.** `.tf`, `.tf.json` and override files; variables with Terraform's
  precedence (defaults, `terraform.tfvars`, `*.auto.tfvars`, var files, overrides); locals,
  expressions, splats, `for` expressions and a built-in function subset; `count`, `for_each`
  and `dynamic` blocks; local modules and modules vendored through `.terraform/modules`;
  provider regions and aliases. Nothing is executed. A value the parser cannot know becomes
  an `Unknown` with a reason instead of a guess, and an unknown instance count shows up as a
  single `name[*]` placeholder that a user can fill in later.
- **Ansible parsing.** Playbooks with imports, roles with defaults, vars and dependencies,
  blocks, static task includes, INI and YAML inventories, `group_vars` and `host_vars`, with
  Ansible's variable precedence. Templates render in a Jinja sandbox with no lookups and with
  size and time limits. Cloud modules from `amazon.aws`, `community.aws`,
  `azure.azcollection` and `google.cloud` map to the same resource types as Terraform; loops,
  `when` conditions, `state: absent` and instance counts are handled, and other tasks count
  as configuration tasks.
- **CloudFormation, SAM and CDK parsing.** YAML and JSON templates with parameters, conditions,
  mappings and functions; nested stacks, stack sets, exports and imports; SAM resources
  expanded with their events and policies; and the `cdk.out` that `cdk synth` writes, stages
  included. More than 300 AWS types map to the same resource types as Terraform. No macro and
  no app code is run.
- **ARM and Bicep parsing.** Azure templates and Bicep files with parameters and parameter files,
  variables, loops, conditions, every function that does not ask Azure, nested and linked
  templates, local modules and `existing` resources. About 300 Azure types map to the same
  resource types as Terraform. The Bicep and Azure tools are not needed and nothing is
  downloaded.
- **Kubernetes.** Manifests, Kustomize overlays and Helm charts, read without `kubectl`,
  `kustomize` or `helm`. Pods are packed onto the nodes of their cluster by what they ask
  for: Amazon EKS, Azure AKS, Google GKE, or one you run yourself on cloud machines or your own
  hardware, each priced by its own rules. Autoscalers, Karpenter, EKS Auto Mode, Fargate and
  Autopilot are followed, and each workload gets its share of the cost. Under load, the report names what is met first: the
  pods' limits, the autoscaler's maximum, the node pool or the database behind them. See
  [Estimate Kubernetes](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/kubernetes.md).
- **`stackweight parse`.** Parses a directory or a zip holding any of these formats, or
  several, into one `ParsedStack` file. Addresses of each format have their own prefix, so
  they never collide.
- **Catalog.** Cost models, provider defaults, derived resources (database standbys, load
  balancer nodes, root volumes), edge rules and hidden-cost rules such as public IPv4
  addresses, load balancer capacity units and NAT data processing, for AWS, Azure and
  Google Cloud, each citing the provider pages it was written from. Azure VM sizes and
  Compute Engine machine types carry their vCPU and memory figures from the providers'
  size pages, since their price lists have none. `stackweight catalog validate` checks it
  and `stackweight catalog coverage` reports what it covers.
- **Beyond the clouds.** Cloudflare (zones, R2, Workers, KV, D1, Queues), Vercel, Netlify,
  Supabase, Neon, MongoDB Atlas and Upstash resources are drawn and priced next to the
  clouds', with plan fees and included usage counted once per account. Data lakes and streams
  (Athena, Glue, Redshift, Kinesis, BigQuery, Synapse, Event Hubs and others) have cost
  models too. Services the app calls but the code does not declare are found from the
  addresses in its settings; name them in the load definitions to give them a price and a
  limit. Snowflake, Databricks and Redis Cloud publish no price list, so they show as unknown
  until you give one. Traffic between platforms is charged on both sides and added up per
  direction. See [Map everything outside the
  stack](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/outside-services.md).
- **Access map.** `stackweight access` reads security groups, firewall rules, bucket
  policies, IAM and role assignments, and lists who can reach each resource and what each
  role may do. `--fail-on-findings` fails a build when, for example, a load balancer behind
  Cloudflare also accepts traffic from anyone.
- **Requests.** An action in the load definitions can spell out its request: compute, reads
  and writes, calls and the reply. Stackweight works out its time, traffic, load and cost,
  and checks each step against the stack's rules.
- **Price snapshots.** `stackweight prices fetch` reads the AWS, Azure and GCP public price
  lists, and the pricing pages of the other platforms, into dated snapshot files checked by row count and SHA-256; `prices import` builds
  one from your own rows and `prices verify` checks one.
- **`stackweight estimate`.** Prices a stack directory, zip or `ParsedStack` file with the
  snapshots: line items with quantity, unit price, SKU, snapshot id and the source of every
  input, monthly usage figures from a file, discounts and commitments as their own line
  items, a low and high range, and a coverage score. Every resource ends up priced, priced
  on a visible assumption, free, or unpriced with a reason. Output is a table or JSON that
  is identical for identical inputs.
- **Resource graph model.** Every parse produces a `ParsedStack`: resources with the source
  of every attribute (code, variable, default, assumed, unknown...), reference edges,
  fillable unknowns and warnings. It has a published JSON Schema.
- **Expression engine.** A CEL wrapper with source length, nesting and cost limits, no I/O
  functions, and unknown propagation. Cost models and load definitions use it.
- **Load engine.** Load definitions (drivers, actions, operations, relations) turn business
  activity into demand per resource, utilisation against a benchmark library with cited
  sources, bottleneck ranking and saturation points, with the working behind each figure.
  Scenarios apply overrides and fills and run load and estimate together.
  `stackweight benchmarks validate` checks the library. The server runs the load engine for
  every scenario evaluation of a project that has a definition set; see
  [load definitions](https://github.com/morpheuslord/stackweight/blob/main/docs/definitions.md).
- **`stackweight evaluate`.** Runs a scenario file (or the baseline) with a load definition
  file and prints the total cost, the top bottlenecks with peak use and saturation scale,
  unserved demand and the resource dimensions that cannot be assessed, with an optional
  sweep from 0.1x to 5x load. JSON output is the full evaluation and is identical for
  identical inputs. See [Evaluate load and
  bottlenecks](https://morpheuslord.github.io/stackweight/getting-started/load/).
- **`stackweight load`.** Response times at average and peak load, and a load over time (a day, a
  spike, a launch or your own figures from a CSV) played through the stack: autoscaling with its
  delays, queues, burst credits, connection pools, retries, cold starts and emptied caches. It
  says what breaks first, when and why, which changes would hold, and what the time costs. See
  [Load over time](https://morpheuslord.github.io/stackweight/getting-started/load/#load-over-time)
  and [how close it comes to a real system](https://morpheuslord.github.io/stackweight/reference/accuracy/#load).
- **Server.** A FastAPI API with email and password sign-in, TOTP, single sign-on through
  OpenID Connect, organisations, teams, invitations, projects, role-based access, agent
  keys and an audit log. Scans arrive as zip uploads or as parsed stacks from an agent key;
  Dramatiq workers parse and evaluate them and report progress as server-sent events.
  Scenarios, evaluations with load results, bottlenecks and sweeps, comparisons and CSV or JSON exports have
  endpoints. Prices are stored in PostgreSQL and refreshed on a schedule. See the
  [HTTP API reference](https://github.com/morpheuslord/stackweight/blob/main/docs/reference/api.md).
- **Scan agent.** `stackweight agent scan` parses a stack on your machine and sends only
  the parsed result to a server with an agent key; standalone executables are built for
  Linux and Windows (no prebuilt macOS executable for now; `pip install stackweight` works there). See the [agent guide](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/agent.md).
- **Units.** Size and duration literals (`2KiB`, `500ms`) and the 730-hour month.
- **Web app.** Sign-in with TOTP and single sign-on, invitations, account and organisation
  settings (members, invitations, teams, audit log), projects with their latest baseline
  estimate, project settings (access grants, agent keys, upload retention, discounts and
  commitments), instance administration (prices, users, organisations),
  scans and uploads, the scan workspace (infrastructure diagram with nested zones and
  security group hulls, load, cost, bottleneck, division and access lenses, each request step by step, inspector, drivers
  panel, charts dock, scenarios), the coverage and unknowns drawer, the definitions editor
  and the benchmarks screen all run against the server. Mock mode runs every screen on
  fixture data without a server. CI runs the Playwright specs in mock mode and against the
  compose stack, with an agent smoke test (`tools/ci/compose-e2e.sh`).

## Screens

The web app in mock mode (`NEXT_PUBLIC_STACKWEIGHT_MOCK=1`), at 1440 by 900. Every screen
has a light and a dark theme; the images follow your GitHub theme where they can.

| | |
| --- | --- |
| ![Bottlenecks lens: resources fade except the ones that saturate first, ranked.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/workspace-bottlenecks-light.png) | ![Charts dock: which driver loads which resource, capacity used per dimension, and load and cost as users grow.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/charts-light.png) |
| Bottlenecks lens, ranked by the driver scale at which each resource saturates | Charts: division of load, capacity per dimension, load and cost as users grow |
| ![Coverage drawer listing variables without a value, usage not provided and items not priced, each with a field to fill.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/coverage-light.png) | ![Definitions editor: drivers and actions as a form beside the same file as a YAML script with schema checks.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/definitions-dark.png) |
| Coverage and unknowns: what the estimate could not price, and where to fill it in | Definitions: the business model as a form and as a checked YAML script |
| ![Project home with the monthly estimate, coverage, first bottleneck, hidden costs, upload and agent setup.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/project-home-light.png) | ![Benchmarks: the capacity library with a source for every figure, and an import form for pgbench, sysbench, k6 and JMeter output.](https://raw.githubusercontent.com/morpheuslord/stackweight/main/docs/assets/screenshots/benchmarks-light.png) |
| Project home: estimate, uploads and the agent | Benchmarks: every capacity figure with its source |

More screens, in both themes, are in [docs/assets/screenshots](https://github.com/morpheuslord/stackweight/tree/main/docs/assets/screenshots).

## Try it

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
uv run stackweight --version
uv run stackweight schema export parsed_stack.schema.json
```

Parse a stack (a directory or a zip, of any format above) into `ParsedStack` JSON:

```sh
uv run stackweight parse packages/core/tests/fixtures/stacks/terraform/aws_dating_app --out stack.json
```

The same command takes an Ansible project, such as
`packages/core/tests/fixtures/stacks/ansible/aws_dating_app`, a CloudFormation or SAM template
([guide](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/cloudformation.md)) or a CDK app
([guide](https://github.com/morpheuslord/stackweight/blob/main/docs/getting-started/cdk.md)).

Estimate the parsed stack's monthly cost. The test fixtures include made-up prices for it
(every SKU starts with `FIXTURE-`), so this runs without network access:

```sh
uv run stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/aws_dating_app.rows.jsonl \
  --out aws-fixture.jsonl.gz --source "fixture: made-up prices"
uv run stackweight estimate stack.json --prices aws-fixture.jsonl.gz \
  --usage packages/core/tests/fixtures/usage/aws_dating_app.yaml
```

It prints one line per cost component and `Total: 341.45 USD per month`, with the range,
coverage and every item it could not price. `estimate` also takes the stack directory or a
zip directly, and `--format json` gives the full estimate.

Add load definitions to see which resources run out of capacity first:

```sh
uv run stackweight evaluate stack.json --prices aws-fixture.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/dating_app.yaml \
  --usage packages/core/tests/fixtures/usage/aws_dating_app.yaml
```

For real prices, fetch a snapshot from the provider's public price list first, for example
`uv run stackweight prices fetch aws --service AmazonEC2 --region eu-west-1 --out aws.jsonl.gz`.
See [Estimate monthly cost](https://morpheuslord.github.io/stackweight/getting-started/estimate/).

Or call a parser from Python:

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

stack = TerraformParser().parse(
    Path("packages/core/tests/fixtures/stacks/terraform/aws_dating_app"), ParseOptions()
)
print(stack.stack_kind, len(stack.resources), "resources,", len(stack.unknowns), "unknowns")
print(stack.to_canonical_json()[:200])
```

The web app in mock mode (Node.js 24 and pnpm 10):

```sh
cd apps/web
pnpm install --frozen-lockfile
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev
```

Sign in with any email and the password `correct horse battery staple`. See
[apps/web/README.md](https://github.com/morpheuslord/stackweight/blob/main/apps/web/README.md) for the rest.

## Deploy

A Docker Compose stack in `deploy/compose` runs the API, the background worker, the web app,
PostgreSQL, Redis and an optional Caddy for HTTPS on one machine:

```sh
cd deploy/compose
cp .env.example .env            # set PUBLIC_BASE_URL
./generate-secrets.sh
docker compose pull             # or: docker compose build
docker compose --profile tls up -d
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

The web app image calls the API on the same origin. Build it with
`--build-arg STACKWEIGHT_MOCK=1` for a demo on a sample stack that calls no API. See the
[Docker Compose guide](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/homelab.md), [running behind a reverse
proxy](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/reverse-proxy.md) and [backups and upgrades](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/backups-and-upgrades.md).

For a simpler homelab setup, `deploy/compose` has a sibling: `deploy/komodo/compose.yaml` is
one self-contained file for Komodo UI stacks or `docker compose up -d`. Passwords come from
`.env`, data lives in host folders, the app is open on the LAN, and a `cloudflared`
container publishes it through a Cloudflare Tunnel. See
[Komodo and Cloudflare Tunnel](https://github.com/morpheuslord/stackweight/blob/main/docs/deploy/komodo.md).

## Repository layout

| Path | What it is |
| --- | --- |
| `packages/core` | The `stackweight` Python package: ingestion, parsers, models, expressions, catalog, pricing, estimate and load engines, benchmarks, scenarios, CLI and scan agent |
| `apps/server` | The `stackweight-server` package: FastAPI API, authentication, access control, background jobs and price storage |
| `apps/web` | The Next.js web app ([design notes](https://github.com/morpheuslord/stackweight/blob/main/apps/web/DESIGN.md)) |
| `docker`, `deploy/compose`, `deploy/komodo` | Container images and the Docker Compose deployments |
| `docs/adr` | Architecture decision records |
| `docs/RELEASING.md` | How releases are cut |

## Releases

Every release publishes the [`stackweight` package on PyPI](https://pypi.org/project/stackweight/),
signed images for amd64 and arm64 on GHCR (`stackweight-server` and `stackweight-web`), scan
agent executables for Linux and Windows, CycloneDX SBOMs, price snapshots, the OpenAPI
document and the `ParsedStack` schema. All of them are signed and listed in `SHA256SUMS`; see
[verifying releases](https://github.com/morpheuslord/stackweight/blob/main/docs/verifying-releases.md).

## Documentation

The documentation site is at <https://morpheuslord.github.io/stackweight/> (built from
`docs/` on every push to `main`).

## Contributing and security

- [CONTRIBUTING.md](https://github.com/morpheuslord/stackweight/blob/main/CONTRIBUTING.md) covers the development setup, the rules every change
  follows and the commit conventions.
- Report vulnerabilities privately as described in [SECURITY.md](https://github.com/morpheuslord/stackweight/blob/main/SECURITY.md).
- Everyone taking part follows the [code of conduct](https://github.com/morpheuslord/stackweight/blob/main/CODE_OF_CONDUCT.md).
- Changes are listed in [CHANGELOG.md](https://github.com/morpheuslord/stackweight/blob/main/CHANGELOG.md).
- How the project is run: [GOVERNANCE.md](https://github.com/morpheuslord/stackweight/blob/main/GOVERNANCE.md).

## Licence

Apache License 2.0. See [LICENSE](https://github.com/morpheuslord/stackweight/blob/main/LICENSE) and [THIRD_PARTY_NOTICES.md](https://github.com/morpheuslord/stackweight/blob/main/THIRD_PARTY_NOTICES.md).
