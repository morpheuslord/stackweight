# Stackweight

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
