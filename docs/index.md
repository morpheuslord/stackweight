<p align="center">
  <img src="assets/logo-wordmark.svg" alt="Stackweight" width="420">
</p>

# Stackweight

[![CI](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/ci.yml)
[![CodeQL](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/morpheuslord/stackweight/actions/workflows/codeql.yml)
[![Docs](https://github.com/morpheuslord/stackweight/actions/workflows/pages.yml/badge.svg?branch=main)](https://morpheuslord.github.io/stackweight/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/morpheuslord/stackweight/badge)](https://scorecard.dev/viewer/?uri=github.com/morpheuslord/stackweight)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18398/badge)](https://www.bestpractices.dev/projects/18398)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/morpheuslord/stackweight/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![Conventional Commits](https://img.shields.io/badge/commits-conventional-informational)](https://www.conventionalcommits.org/)

Stackweight estimates what infrastructure code will cost per month on AWS, Azure, Google Cloud,
Cloudflare, Vercel and the hosted databases and services it uses, how much load each component carries for a given amount of business activity, and
which component saturates first. It reads infrastructure code without running it, and it
runs on your own hardware.

!!! note "Status"
    Stackweight 1.0.1 is the current release. These pages describe what is on the
    `main` branch today.

## What works today

- Safe ingestion of zipped stacks: path traversal, symlinks, encrypted entries, nested
  archives and zip bombs are refused.
- A Terraform parser that evaluates variables, locals, expressions, `count`, `for_each`,
  `dynamic` blocks and local or vendored modules without running Terraform, and an Ansible
  parser that reads playbooks, roles and inventories with Ansible's variable precedence
  and sandboxed templates.
- A [CloudFormation and SAM](getting-started/cloudformation.md) parser that evaluates
  parameters, conditions and functions and follows nested stacks, and a
  [CDK](getting-started/cdk.md) parser that reads what `cdk synth` writes.
- Parsers for [Azure ARM templates](getting-started/azure-arm.md) and
  [Bicep files](getting-started/bicep.md), with modules, loops, conditions and parameter files,
  that need no Azure tools and give the same figures as the same stack in Terraform.
- Values that no parser can know become explicit unknowns with a reason.
- Kubernetes manifests, Kustomize overlays and Helm charts, read without running any tool. Pods
  are packed onto the nodes of EKS, AKS, GKE or a cluster you run yourself, each priced by its
  own rules, and each workload gets its share of the cost: [Estimate Kubernetes](getting-started/kubernetes.md).
- A `ParsedStack` resource graph with a published JSON Schema.
- A catalog of cost models, defaults, derived resources and hidden-cost rules for AWS, Azure
  and Google Cloud, price snapshots fetched from the providers' public price lists, and
  `stackweight estimate` for monthly cost with line items, a range and a coverage score.
- Cloudflare, Vercel, Netlify, Supabase, Neon, MongoDB Atlas and Upstash resources, data
  lakes, and services outside the stack, priced from what each provider publishes:
  [Map everything outside the stack](getting-started/outside-services.md).
- An access map of who can reach each resource and what each role may do, and requests
  described step by step, with their time, traffic and cost.
- A load engine and benchmark library: demand per resource, utilisation, bottlenecks and
  saturation points for given business activity, and scenarios that run load and estimate
  together. `stackweight evaluate` runs them from the command line.
- Several deployments as one system, on any mix of clouds, with test copies apart:
  [Several deployments, one system](getting-started/deployments.md).
- `stackweight compare`: what changed between two versions, what each cause costs and what the
  system holds afterwards: [Compare two versions](getting-started/compare.md).
- Requests followed from hop to hop through queues, functions and clouds:
  [Follow a request](getting-started/request-flow.md).
- A sandboxed expression engine (CEL) for cost models and load definitions.
- The server: accounts with TOTP and single sign-on, organisations, teams, projects,
  role-based access, agent keys, scan uploads parsed and priced by background workers,
  scenarios and evaluations with load results, bottlenecks and sweeps, definitions and
  benchmarks, and prices stored in PostgreSQL.
- A scan agent that parses on your machine and sends only the parsed result, also as
  standalone executables.
- The web app: sign-in, settings, uploads, the scan workspace, scenarios, the definitions
  editor and benchmarks against the server, or every screen on sample data in mock mode.
- A Docker Compose deployment for one machine, with an optional Caddy for HTTPS.

## Where to go next

- [Install and try it](getting-started/install.md)
- [Estimate monthly cost](getting-started/estimate.md)
- [Evaluate load and bottlenecks](getting-started/load.md)
- [Load over time: what a spike or a busy day does](getting-started/load.md#load-over-time)
- [Deploy with Docker Compose](deploy/homelab.md)
- [Architecture](architecture.md)
- [Security model](security-model.md)
- [Contributing](project/contributing.md)
