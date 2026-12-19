# Stackweight

Stackweight estimates what a Terraform or Ansible stack will cost per month on AWS, Azure
and GCP, how much load each component carries for a given amount of business activity, and
which component saturates first. It runs on your own hardware.

> Status: early development. This README describes what works today; planned features are
> labelled as planned.

## What works today

- The `stackweight` Python package with a `stackweight --version` command.

## Planned

- Terraform and Ansible parsing into one resource graph, without running either tool.
- Monthly cost estimates where every resource is priced, priced on a visible assumption,
  known free, or unpriced with a reason, including hidden costs such as cross-zone transfer
  and public IPv4 addresses.
- A load engine that turns business inputs (users, messages per second, uploads) into
  per-resource demand, utilisation and bottlenecks, with the working shown for every number.
- A web workspace centred on an infrastructure diagram, team access control, and a scan agent
  that parses locally and uploads only the parsed result.
- A Docker Compose deployment for homelabs and small servers.

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
