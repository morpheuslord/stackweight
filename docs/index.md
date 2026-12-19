<p align="center">
  <img src="assets/logo-wordmark.svg" alt="Stackweight" width="420">
</p>

# Stackweight

[![CI](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml)
[![CodeQL](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml)
[![Docs](https://github.com/morpheuslord/stackweight/actions/workflows/pages.yml/badge.svg?branch=main)](https://morpheuslord.github.io/stackweight/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/morpheuslord/stackweight/badge)](https://scorecard.dev/viewer/?uri=github.com/morpheuslord/stackweight)
<!-- Replace PROJECT_ID with the id from https://www.bestpractices.dev once the project is registered:
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/PROJECT_ID/badge)](https://www.bestpractices.dev/projects/PROJECT_ID) -->
[![OpenSSF Best Practices](https://img.shields.io/badge/OpenSSF_Best_Practices-in_progress-lightgrey)](https://www.bestpractices.dev/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/morpheuslord/stackweight/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![Conventional Commits](https://img.shields.io/badge/commits-conventional-informational)](https://www.conventionalcommits.org/)

Stackweight estimates what a Terraform or Ansible stack will cost per month on AWS, Azure
and GCP, how much load each component carries for a given amount of business activity, and
which component saturates first. It reads infrastructure code without running it, and it
runs on your own hardware.

!!! note "Status"
    Stackweight is in early development and has no release yet. These pages describe what
    is on the `main` branch today. Features that are designed but not built are labelled
    as planned.

## What works today

- Safe ingestion of zipped stacks: path traversal, symlinks, encrypted entries, nested
  archives and zip bombs are refused.
- A Terraform parser that evaluates variables, locals, expressions, `count`, `for_each`,
  `dynamic` blocks and local or vendored modules without running Terraform. Values it cannot
  know become explicit unknowns with a reason.
- A `ParsedStack` resource graph with a published JSON Schema.
- A sandboxed expression engine (CEL) for cost models and load definitions.
- The web app's screens, running on sample data.

## Planned

Ansible parsing, the pricing catalog and estimate engine, the load engine, the server with
team access control, the scan agent, and a Docker Compose deployment for homelabs.

## Where to go next

- [Install and try it](getting-started/install.md)
- [Architecture](architecture.md)
- [Security model](security-model.md)
- [Contributing](project/contributing.md)
