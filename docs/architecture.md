# Architecture

Stackweight is one repository with three parts that share one version number, and the
files that build and deploy them.

| Part | Path | What it does | What is in it |
| --- | --- | --- | --- |
| Core engine | `packages/core` | Ingestion, parsers, resource graph, expressions, catalog, estimate and load engines, CLI and scan agent. Published to PyPI as `stackweight`. | Parsers for Terraform, Ansible, CloudFormation (with SAM), CDK, ARM, Bicep and Kubernetes, models, expressions, catalog, price fetchers and snapshots, estimate engine, load engine with load over time and a benchmark library, scenarios, comparisons, and the scan agent with standalone executables. |
| Server | `apps/server` | FastAPI API, authentication, RBAC, PostgreSQL, Redis, background jobs | Sign-in with TOTP and OpenID Connect, organisations, teams, projects, RBAC, agent keys, audit log, scans read by Dramatiq workers, their history with branches and comparisons, deployments, scenarios and evaluations, load definitions, benchmarks, price storage with scheduled refreshes, mail, and optional AI explanations. |
| Web app | `apps/web` | Next.js workspace with the infrastructure diagram and charts | Account, organisation and project screens, uploads, the scan workspace, scenarios, history and instance administration, all on the server's API. A mock mode runs without a server; see [Use the web app](getting-started/web.md). |
| Deployment | `docker`, `deploy` | Container images, published with every release | A [Docker Compose stack](deploy/homelab.md) for one machine, and one for [Komodo](deploy/komodo.md). |

## Data flow

1. A stack arrives as a zip upload or from the scan agent, which parses locally and sends
   only the parsed result.
2. The safe extractor writes only files the parsers use. The stack detector finds the roots of
   each format: Terraform modules, playbooks, templates, CDK apps, Bicep files, Kustomize
   overlays, charts and manifests.
3. The parsers produce a `ParsedStack`: resources, edges, unknowns and warnings, with the
   source of every attribute. The parsers for template formats share one engine that turns
   their types into canonical types from [mapping files](reference/catalog.md#mapping-files).
4. The catalog adds provider defaults and derived resources. Kubernetes objects are joined to
   their cluster, and their pods decide how many nodes it has. The estimate engine prices each
   resource from dated price snapshots. The load engine turns business inputs into demand,
   utilisation and bottlenecks.
5. The web app shows the result on a diagram, and every change to a resource or input is
   re-evaluated as a scenario.

The command line runs steps 2 to 4 on your machine and prints the result. In the server they run in these
processes:

| Process | What it does |
| --- | --- |
| API | Answers the web app and the agent, takes uploads, and works out unsaved scenarios in a pool of evaluation processes |
| Worker | Parses uploads, evaluates each scan and saved scenario, and compares versions. No internet access |
| Pricing worker | Downloads price lists and imports snapshots. Reads no uploaded code |
| Scheduler | Queues the price refreshes, and at its start what an upgrade leaves to do |

They share PostgreSQL, which holds everything that lasts, Redis, which holds sessions, rate limits, the
job queue and progress events, and a folder where uploads wait for the worker.

## History

A project's scans form a history like that of a version control system.

- `branches` names lines of scans, and `scan_parents` links each scan to the one before it (two for a
  merge). A scan joins its branch when its stack is accepted, with the branch's row locked, so two
  that arrive together follow one another. One that cannot be read never joins.
- `content_id` is a hash of the stack, the load definition, the parents, the message, the author and
  the time. Its first 7 characters are the short id.
- `scan_tags` names versions; `live` marks the one that runs for real.
- `scans.total_usd` and `holds_users` stay as they were worked out for that version. When prices,
  Stackweight, the load definition or the deployment settings change, jobs evaluate only the scans
  people watch again (the newest of each open branch and the live one), and `history_events` records
  what moved.
- `scan_changes` holds comparisons under a hash of both evaluations, the mode, the deployment
  settings and the engine. Nothing ever has to be invalidated: another input is another key. The
  `compare_scan` job compares each new scan with the one before, `compute_change` works out the pairs
  somebody asks for.
- `deployment_settings` holds what people decided about the deployments. It is applied when a scan is
  evaluated and is part of the evaluation's input hash; stored stacks are never rewritten.
- The arithmetic is in the core package (`stackweight.history`), which the command line uses too. The
  server calls it through one module, `stackweight_server.history.engine`.

Upgrading from 1.0.1 puts the existing scans on `main` in number order. The `refresh_history` job,
queued when the scheduler starts, then compares the newest 500 of them.

## Design rules

- Nothing from a stack is executed. Expressions are evaluated by Stackweight's own
  evaluators; definitions and cost models use CEL with size and cost limits.
- A value that cannot be known is `Unknown` with a reason, never a silent guess.
- No price, capacity or benchmark number is hard-coded in production code; each comes from
  a source with a URL.

Architecture decisions are recorded in the ADRs listed in the navigation.
