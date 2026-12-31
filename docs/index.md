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

**See what your infrastructure does under load before you deploy it: how much it carries, what
breaks first, what would fix it, and what all of that costs.**

Stackweight reads infrastructure code without running it and follows what your users do through every
load balancer, server, queue and database. It names the part that fills up first, plays a spike or a
busy day through the stack, and prices the month from that same load. It runs on your own hardware.

![A scan under load: what the users do on the left, the stack in the middle with a meter on every resource, and on the right the primary database at 208 percent of the writes it can take.](assets/screenshots/workspace-load-light.png)

!!! note "Status"
    These pages describe 1.0.2, and what the test release 1.1.0.dev2 adds to it. The
    [changelog](project/changelog.md) says what is new in each.

## Start here

| You want to | Read |
| --- | --- |
| Try it in five minutes, offline | [Install and try it](getting-started/install.md) |
| Know what breaks first, and when | [Evaluate load and bottlenecks](getting-started/load.md) |
| See what a spike or a busy day does | [Load over time](getting-started/load.md#load-over-time) |
| See if autoscaling is fast enough | [Autoscaling and load distribution](getting-started/scaling.md) |
| Describe what your users do | [Load definitions](definitions.md) |
| Scan from your terminal, the way git works | [Scan from your terminal](getting-started/agent.md) |
| Let it ask what the code can't say | [Fill in what the code can't tell](getting-started/define.md) |
| Stop a costly change before it is merged | [Comment on pull requests](getting-started/pull-requests.md) |
| Make sure every resource has its tags | [Tags that resources must have](getting-started/pull-requests.md#tags-that-resources-must-have) |
| Hear of it when the price or the load moves | [Alerts](getting-started/alerts.md) |
| Price a stack without a load | [Estimate monthly cost](getting-started/estimate.md) |
| See a whole shop worked through | [A realistic example](getting-started/realistic-example.md) |
| Run the web app for yourself or a team | [Docker Compose](deploy/homelab.md) or [Komodo](deploy/komodo.md) |
| Find your way around the web app | [Use the web app](getting-started/web.md) |

## Read your code

Nothing is run, no cloud is asked, and none of these tools has to be installed. What cannot be known
from the code becomes an unknown with a reason, never a guess and never zero.

- [Terraform](getting-started/terraform.md): variables, locals, expressions, `count`, `for_each`,
  `dynamic` blocks, and local or vendored modules.
- [Ansible](getting-started/ansible.md): playbooks, roles and inventories with Ansible's variable
  precedence, and templates in a sandbox.
- [CloudFormation and SAM](getting-started/cloudformation.md): parameters, conditions, functions and
  nested stacks.
- [AWS CDK](getting-started/cdk.md): what `cdk synth` writes, with every stage.
- [Azure ARM](getting-started/azure-arm.md) and [Bicep](getting-started/bicep.md): modules, loops,
  conditions and parameter files.
- [Kubernetes](getting-started/kubernetes.md): manifests, Kustomize overlays and Helm charts. Pods are
  packed onto the nodes of EKS, AKS, GKE or a cluster you run yourself, and each workload gets its
  share of the cost.
- [Several deployments, one system](getting-started/deployments.md): any mix of these, on any mix of
  clouds, with test copies apart.

## See what it does under load

- [Evaluate load and bottlenecks](getting-started/load.md): demand on every resource, how full each
  limit is, which one is full first, scenarios and sweeps.
- [Load over time](getting-started/load.md#load-over-time): response times, autoscaling with its
  delays, queues, credits, retries and cold starts. What breaks, when, why, and which change would
  hold.
- [Autoscaling and load distribution](getting-started/scaling.md): servers, pods, nodes, functions and databases
  that grow and shrink by the rules in your code, and which group and zone gets a request.
- [Follow a request](getting-started/request-flow.md): one action from hop to hop through queues,
  functions and clouds.
- [How load is worked out](reference/load-model.md): every formula and every figure used.

## Know what it costs, and why it changed

- [Estimate monthly cost](getting-started/estimate.md): price snapshots from the providers' public
  price lists, a line for every cost, hidden costs, discounts, a range and a coverage score.
- [Map everything outside the stack](getting-started/outside-services.md): Cloudflare, Vercel, Netlify,
  Supabase, Neon, MongoDB Atlas, Upstash, Twingate, Tailscale, data lakes, and services that your app only calls. Also who
  can reach each resource.
- [Compare two versions](getting-started/compare.md): what each edit costs and what the system holds
  afterwards, also as a comment for a pull request.
- [Catalog coverage](catalog/coverage.md), [what is missing](benchmarks/missing.md) and
  [pricing gaps](reference/pricing-gaps.md): what has a price, what has none, and what no estimate can know.

## Work on it together

- [The web app](getting-started/web.md): the stack as a diagram with live meters, scenarios, an editor
  for load definitions, and a library of capacity figures.
- [See what changed between scans](getting-started/history.md): every scan kept as a version, on
  branches you can compare and merge.
- [Scan from your terminal](getting-started/agent.md): `scan`, `push`, `diff`, `log`, `branch` and `merge`,
  on your machine alone or with a server, which gets only the result.
- [Comment on pull requests](getting-started/pull-requests.md): one comment with the price, the reasons and what the
  system then holds, on GitHub or GitLab, and a check that turns red over a limit or when tags are missing.
- [Alerts](getting-started/alerts.md): by mail, to Slack or to a webhook, when a budget is passed, the system holds too
  few users or a price goes up.
- [Sign in from a terminal](getting-started/sign-in.md): in the browser, with a short code, or with a key
  in a build.
- [Explain results with AI](getting-started/ai-explanations.md): optional, and off until you switch it
  on.
- [Your own test results as capacity figures](getting-started/web.md#benchmarks), from k6, JMeter,
  pgbench or sysbench.
- [Access control](rbac.md), [single sign-on](deploy/homelab.md#single-sign-on),
  [email](deploy/email.md), and [backups and upgrades](deploy/backups-and-upgrades.md).

## Look things up

- [Command line](reference/cli.md), [HTTP API](reference/api.md) and
  [Python API](reference/python-api.md)
- [Server configuration](reference/server-configuration.md)
- [Architecture](architecture.md) and [security model](security-model.md)
- [Benchmarks](benchmarks/index.md): how close the costs and the load results come, and where they are off
- [Roadmap](project/roadmap.md) and [contributing](project/contributing.md)
