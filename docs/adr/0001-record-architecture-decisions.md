# ADR-0001: Record architecture decisions

- Status: accepted
- Date: 2026-12-19

## Context

Stackweight makes choices between libraries and designs that later contributors need to
understand. The reasons get lost if they only live in commit messages.

## Decision

Architecture decisions are recorded as numbered Markdown files in `docs/adr/`, one decision
per file, with status, date, context, decision and consequences. A decision that replaces an
older one links to it and the older one is marked superseded.

## Versions at start

Checked on 2026-12-19 against PyPI and npm:

| Tool or library | Version |
|---|---|
| Python | 3.13.18 locally; supported floor 3.12 |
| uv | 0.14.0 |
| ruff | 0.17.8 |
| mypy | 2.5.0 |
| pytest | 9.2.0 |
| FastAPI | 0.168.3 |
| Pydantic | 2.14.4 |
| SQLAlchemy | 2.1.10 |
| python-hcl2 | 8.3.0 |
| Typer | 0.29.5 |
| Next.js | 16.5.3 |
| pnpm | 12.30.1 (10.28.0 installed locally) |

## Consequences

Each phase that adds libraries checks their current versions and pins them in `uv.lock` or
`pnpm-lock.yaml`. Choices between alternatives get their own ADR.
