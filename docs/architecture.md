# Architecture

Stackweight is one repository with three parts that share one version number.

| Part | Path | What it does | Status |
|---|---|---|---|
| Core engine | `packages/core` | Ingestion, parsers, resource graph, expressions, catalog, estimate and load engines, CLI and agent. Published to PyPI as `stackweight`. | Ingestion, Terraform and Ansible parsers, models, expressions, catalog, resource graph, price fetchers and estimate engine built; load engine in progress |
| Server | `apps/server` | FastAPI API, authentication, RBAC, PostgreSQL, Redis, background jobs | Planned |
| Web app | `apps/web` | Next.js workspace with the infrastructure diagram and charts | Built on mock data |

## Data flow (planned end state)

1. A stack arrives as a zip upload or from the scan agent, which parses locally and sends
   only the parsed result.
2. The safe extractor writes only files the parsers use. The stack detector finds Terraform
   and Ansible roots.
3. The parsers produce a `ParsedStack`: resources, edges, unknowns and warnings, with the
   source of every attribute.
4. The catalog adds provider defaults and derived resources. The estimate engine prices each
   resource from dated price snapshots. The load engine turns business inputs into demand,
   utilisation and bottlenecks.
5. The web app shows the result on a diagram, and every change to a resource or input is
   re-evaluated as a scenario.

## Design rules

- Nothing from a stack is executed. Expressions are evaluated by Stackweight's own
  evaluators; definitions and cost models use CEL with size and cost limits.
- A value that cannot be known is `Unknown` with a reason, never a silent guess.
- No price, capacity or benchmark number is hard-coded in production code; each comes from
  a source with a URL.

Architecture decisions are recorded in the ADRs listed in the navigation.
