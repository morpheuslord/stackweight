# Architecture

Stackweight is one repository with three parts that share one version number, and the
files that build and deploy them.

| Part | Path | What it does | Status |
|---|---|---|---|
| Core engine | `packages/core` | Ingestion, parsers, resource graph, expressions, catalog, estimate and load engines, CLI and scan agent. Published to PyPI as `stackweight`. | Built: ingestion, Terraform, Ansible, CloudFormation (with SAM), CDK, ARM, Bicep and Kubernetes parsers, models, expressions, catalog, price fetchers and snapshots, estimate engine, load engine and benchmark library, scenarios, and the scan agent with standalone executables. |
| Server | `apps/server` | FastAPI API, authentication, RBAC, PostgreSQL, Redis, background jobs | Built: sign-in with TOTP and OpenID Connect, organisations, teams, projects, RBAC, agent keys, audit log, scan ingestion with Dramatiq workers, scenarios and evaluations with load results and sweeps, definitions, benchmarks, catalog options, price storage and scheduled refreshes. |
| Web app | `apps/web` | Next.js workspace with the infrastructure diagram and charts | Sign-in, account, organisation and project screens, uploads, the scan workspace and scenarios use the server; see the web guide for screens that still run on mock data. |
| Deployment | `docker`, `deploy/compose` | Container images and a Docker Compose stack for one machine | Built; images are published with every release. |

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

On `main` today, steps 1 to 4 run in the server for zip uploads and agent submissions, with
the estimate engine only; the load engine runs through the Python API. The web app shows
step 5 on sample data.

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
