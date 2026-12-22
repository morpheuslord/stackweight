<p align="center">
  <img src="docs/assets/logo-wordmark.svg" alt="Stackweight" width="420">
</p>

<p align="center">

[![CI](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml)
[![CodeQL](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml)
[![Docs](https://github.com/morpheuslord/stackweight/actions/workflows/pages.yml/badge.svg?branch=main)](https://morpheuslord.github.io/stackweight/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/morpheuslord/stackweight/badge)](https://scorecard.dev/viewer/?uri=github.com/morpheuslord/stackweight)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18398/badge)](https://www.bestpractices.dev/projects/18398)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![Conventional Commits](https://img.shields.io/badge/commits-conventional-informational)](https://www.conventionalcommits.org/)

</p>

# Stackweight

Stackweight estimates what a Terraform or Ansible stack will cost per month on AWS, Azure
and GCP, how much load each component carries for a given amount of business activity, and
which component saturates first. It reads your infrastructure code without running it and
runs on your own hardware.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/workspace-load-dark.png">
  <img src="docs/assets/screenshots/workspace-load-light.png" alt="The scan workspace: load drivers on the left, the stack drawn as nested provider, region, network, zone and subnet frames with a capacity meter on each resource, and the inspector for db primary at 208 percent of its write capacity on the right." width="100%">
</picture>

> **Status: early development (1.0.0.dev2, a development release).** This README
> describes what is on `main` today. Anything not yet built is listed under
> [Planned](#planned).

## What works today

- **Safe ingestion.** A zip extractor that rejects path traversal, symlinks, encrypted
  entries, nested archives and zip bombs (entry count, streamed size and compression ratio
  limits), and a stack detector that finds Terraform roots, Ansible roots and mixed stacks.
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
- **`stackweight parse`.** Parses a directory or a zip holding Terraform, Ansible or both
  into one `ParsedStack` file, with Ansible addresses under an `ansible.` prefix so they
  never collide with Terraform ones.
- **Catalog.** Cost models, provider defaults, derived resources (database standbys, load
  balancer nodes, root volumes), edge rules and hidden-cost rules such as public IPv4
  addresses, load balancer capacity units and NAT data processing, for AWS, Azure and
  Google Cloud, each citing the provider pages it was written from. Azure VM sizes and
  Compute Engine machine types carry their vCPU and memory figures from the providers'
  size pages, since their price lists have none. `stackweight catalog validate` checks it
  and `stackweight catalog coverage` reports what it covers.
- **Price snapshots.** `stackweight prices fetch` reads the AWS, Azure and GCP public price
  lists into dated snapshot files checked by row count and SHA-256; `prices import` builds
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
  [load definitions](docs/definitions.md).
- **`stackweight evaluate`.** Runs a scenario file (or the baseline) with a load definition
  file and prints the total cost, the top bottlenecks with peak use and saturation scale,
  unserved demand and the resource dimensions that cannot be assessed, with an optional
  sweep from 0.1x to 5x load. JSON output is the full evaluation and is identical for
  identical inputs. See [Evaluate load and
  bottlenecks](https://morpheuslord.github.io/stackweight/getting-started/load/).
- **Server.** A FastAPI API with email and password sign-in, TOTP, single sign-on through
  OpenID Connect, organisations, teams, invitations, projects, role-based access, agent
  keys and an audit log. Scans arrive as zip uploads or as parsed stacks from an agent key;
  Dramatiq workers parse and evaluate them and report progress as server-sent events.
  Scenarios, evaluations with load results, bottlenecks and sweeps, comparisons and CSV or JSON exports have
  endpoints. Prices are stored in PostgreSQL and refreshed on a schedule. See the
  [HTTP API reference](docs/reference/api.md).
- **Scan agent.** `stackweight agent scan` parses a stack on your machine and sends only
  the parsed result to a server with an agent key; standalone executables are built for
  Linux and Windows (no prebuilt macOS executable for now; `pip install stackweight` works there). See the [agent guide](docs/getting-started/agent.md).
- **Units.** Size and duration literals (`2KiB`, `500ms`) and the 730-hour month.
- **Web app.** Sign-in with TOTP and single sign-on, invitations, account and organisation
  settings (members, invitations, teams, audit log), projects with their latest baseline
  estimate, project settings (access grants, agent keys, upload retention, discounts and
  commitments), instance administration (prices, users, organisations),
  scans and uploads, the scan workspace (infrastructure diagram with nested zones and
  security group hulls, load, cost, bottleneck and division lenses, inspector, drivers
  panel, charts dock, scenarios), the coverage and unknowns drawer, the definitions editor
  and the benchmarks screen all run against the server. Mock mode runs every screen on
  fixture data without a server. CI runs the Playwright specs in mock mode and against the
  compose stack, with an agent smoke test (`tools/ci/compose-e2e.sh`).

## Screens

The web app in mock mode (`NEXT_PUBLIC_STACKWEIGHT_MOCK=1`), at 1440 by 900. Every screen
has a light and a dark theme; the images follow your GitHub theme where they can.

| | |
| --- | --- |
| ![Bottlenecks lens: resources fade except the ones that saturate first, ranked.](docs/assets/screenshots/workspace-bottlenecks-light.png) | ![Charts dock: which driver loads which resource, capacity used per dimension, and load and cost as users grow.](docs/assets/screenshots/charts-light.png) |
| Bottlenecks lens, ranked by the driver scale at which each resource saturates | Charts: division of load, capacity per dimension, load and cost as users grow |
| ![Coverage drawer listing variables without a value, usage not provided and items not priced, each with a field to fill.](docs/assets/screenshots/coverage-light.png) | ![Definitions editor: drivers and actions as a form beside the same file as a YAML script with schema checks.](docs/assets/screenshots/definitions-dark.png) |
| Coverage and unknowns: what the estimate could not price, and where to fill it in | Definitions: the business model as a form and as a checked YAML script |
| ![Project home with the monthly estimate, coverage, first bottleneck, hidden costs, upload and agent setup.](docs/assets/screenshots/project-home-light.png) | ![Benchmarks: the capacity library with a source for every figure, and an import form for pgbench, sysbench, k6 and JMeter output.](docs/assets/screenshots/benchmarks-light.png) |
| Project home: estimate, uploads and the agent | Benchmarks: every capacity figure with its source |

More screens, in both themes, are in [docs/assets/screenshots](docs/assets/screenshots).

## Try it

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
uv run stackweight --version
uv run stackweight schema export parsed_stack.schema.json
```

Parse a stack (a directory or a zip; Terraform, Ansible or both) into `ParsedStack` JSON:

```sh
uv run stackweight parse packages/core/tests/fixtures/stacks/terraform/aws_dating_app --out stack.json
```

The same command takes an Ansible project, such as
`packages/core/tests/fixtures/stacks/ansible/aws_dating_app`.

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
[apps/web/README.md](apps/web/README.md) for the rest.

## Deploy

A Docker Compose stack in `deploy/compose` runs the API, the background worker, the web app,
PostgreSQL, Redis and an optional Caddy for HTTPS on one machine. Images are built from the
repository until the first release:

```sh
cd deploy/compose
cp .env.example .env            # set PUBLIC_BASE_URL
./generate-secrets.sh
docker compose build
docker compose --profile tls up -d
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

The web app image calls the API on the same origin. Build it with
`--build-arg STACKWEIGHT_MOCK=1` for a demo on a sample stack that calls no API. See the
[Docker Compose guide](docs/deploy/homelab.md), [running behind a reverse
proxy](docs/deploy/reverse-proxy.md) and [backups and upgrades](docs/deploy/backups-and-upgrades.md).

For a simpler homelab setup, `deploy/compose` has a sibling: `deploy/komodo/compose.yaml` is
one self-contained file for Komodo UI stacks or `docker compose up -d`. Passwords come from
`.env`, data lives in host folders, the app is open on the LAN, and an optional `cloudflared`
container publishes it through a Cloudflare Tunnel. See
[Komodo and Cloudflare Tunnel](docs/deploy/komodo.md).

## Repository layout

| Path | What it is |
| --- | --- |
| `packages/core` | The `stackweight` Python package: ingestion, parsers, models, expressions, catalog, pricing, estimate and load engines, benchmarks, scenarios, CLI and scan agent |
| `apps/server` | The `stackweight-server` package: FastAPI API, authentication, access control, background jobs and price storage |
| `apps/web` | The Next.js web app ([design notes](apps/web/DESIGN.md)) |
| `docker`, `deploy/compose`, `deploy/komodo` | Container images and the Docker Compose deployments |
| `docs/adr` | Architecture decision records |
| `docs/RELEASING.md` | How releases are cut |

## Planned

These are designed but not built yet:

- The first release. The release workflow is in place: it publishes the PyPI package, signed
  multi-architecture images on GHCR (scanned with Trivy before they are pushed), the agent
  executables, CycloneDX SBOMs, price snapshots, the OpenAPI document and the `ParsedStack`
  schema, all signed and listed in `SHA256SUMS`
  ([verifying releases](docs/verifying-releases.md)). Nothing has been published yet.
- Assumed zone names for more regions. The catalog lists them only where a provider page
  states them in full: `aws_availability_zones` for us-east-2 and `google_compute_zones` for
  africa-south1 today, plus `aws_region`. Other data sources are unknown with a reason.

## Documentation

The documentation site is at <https://morpheuslord.github.io/stackweight/> (built from
`docs/` on every push to `main`).

## Contributing and security

- [CONTRIBUTING.md](CONTRIBUTING.md) covers the development setup, the rules every change
  follows and the commit conventions.
- Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
- Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).
- Changes are listed in [CHANGELOG.md](CHANGELOG.md).
- How the project is run: [GOVERNANCE.md](GOVERNANCE.md).

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
