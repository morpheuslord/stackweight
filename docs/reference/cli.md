# Command-line reference

The `stackweight` command is installed with the `stackweight` Python package
([install it](../getting-started/install.md)). This page lists every command available in the
current version, with its options and exit codes. The guides show how to use them:

| To | Command | Guide |
| --- | --- | --- |
| Check that a stack can be read | [`parse`](#stackweight-parse) | The guide of its format, such as [Terraform](../getting-started/terraform.md) |
| Get prices | [`prices fetch`](#stackweight-prices-fetch), [`import`](#stackweight-prices-import), [`verify`](#stackweight-prices-verify), [`check`](#stackweight-prices-check), [`check-pages`](#stackweight-prices-check-pages) | [Price snapshots](../getting-started/estimate.md#price-snapshots) |
| Know what a stack costs | [`estimate`](#stackweight-estimate) | [Estimate monthly cost](../getting-started/estimate.md) |
| Know what it costs and holds under a load | [`evaluate`](#stackweight-evaluate) | [Evaluate load and bottlenecks](../getting-started/load.md) |
| See response times, limits and what a spike does | [`load`](#stackweight-load) | [Load over time](../getting-started/load.md#load-over-time) |
| See what a change does | [`compare`](#stackweight-compare) | [Compare two versions](../getting-started/compare.md) |
| See who can reach what | [`access`](#stackweight-access) | [Map everything outside the stack](../getting-started/outside-services.md#see-who-can-reach-what) |
| See what runs in the cloud over the code | [`security`](#stackweight-security) | [Look at the running cloud](../getting-started/security-map.md) |
| Use what your own load test measured | [`benchmarks import`](#stackweight-benchmarks-import) | [Your own measurements](../getting-started/load.md#your-own-measurements) |
| Give what the code can't tell | [`define`](#stackweight-define) | [Fill in what the code can't tell](../getting-started/define.md) |
| Keep the scans of a project with their history, here or on a server | [`scan`, `push`](#stackweight-scan-and-push), [`log`, `diff`](#stackweight-status-log-diff-show-and-blame), [`branch`, `merge`](#stackweight-branch-switch-merge-and-tag) and the commands after them | [Scan from your terminal](../getting-started/agent.md) |
| Comment on pull requests | [`scan --comment`](#stackweight-scan-and-push-in-a-build) | [Comment on pull requests](../getting-started/pull-requests.md) |
| Sign in to a server | [`login`](#stackweight-login-logout-and-whoami) | [Sign in from a terminal](../getting-started/sign-in.md) |
| Send one scan with a project id and an agent key | [`agent`](#stackweight-agent-login) | [The earlier commands](../getting-started/agent.md#the-earlier-commands) |
| Report a wrong price, or check a report or a fix | [`report`](#stackweight-report-price) | [Report a wrong price](../catalog/report-a-price.md) |
| Work on Stackweight itself | [`schema`](#stackweight-schema-export-path), [`catalog`](#stackweight-catalog-validate), [`benchmarks`](#stackweight-benchmarks-validate) | [Contributing to the catalog](../catalog/CONTRIBUTING-CATALOG.md) |

Each command also prints its options with `--help`.

## `stackweight`

```text
stackweight [--version] [--traceback] [--help] COMMAND [ARGS]...
```

| Option | Effect |
|---|---|
| `--version` | Prints `stackweight <version>` and exits with code 0 |
| `--traceback` | Shows the whole traceback of an unexpected error, for a bug report. `STACKWEIGHT_TRACEBACK=1` in the environment does the same |
| `--help` | Prints usage and exits with code 0 |

A file that cannot be read ends a command with one line that names it and says what is wrong, and exit code 1.
An error that Stackweight did not expect ends in one line too. It says what was being read and how to see the
traceback:

```text
error: stopped while reading the Terraform in live, with the values in prod.tfvars (AttributeError: ...). This is a bug in Stackweight: to report it, run the command again as stackweight --traceback ... and send what it prints to https://github.com/morpheuslord/stackweight/issues
```

Running `stackweight` with no command prints usage and exits with code 2.

## `stackweight schema export PATH`

Writes the `ParsedStack` JSON Schema (draft 2020-12, generated from the Pydantic models) to
`PATH`.

| Argument | Required | Meaning |
|---|---|---|
| `PATH` | yes | File to write. Parent directories are created; an existing file is replaced |

Output: the schema as JSON, and the line `wrote PATH` on standard output. Exit code 0 on
success.

## `stackweight schema export-definitions PATH`

Writes the JSON Schema of a definition file (draft 2020-12, generated from the
`DefinitionDoc` model) to `PATH`. Parent directories are created. The web script editor uses
the checked-in copy at `apps/web/lib/definitions/schema.json`, and a core test fails when that
copy is out of date:

```bash
uv run stackweight schema export-definitions apps/web/lib/definitions/schema.json
```

The schema checks shape only (field names, types, value ranges). Cross-field checks such as
driver references and operation names come from the server's validation.

Output: the schema as JSON, and the line `wrote PATH` on standard output. Exit code 0 on
success.

## `stackweight catalog validate`

```text
stackweight catalog validate [--dir DIRECTORY]
```

Loads every catalog file and checks it: each file matches the catalog schema, every CEL
expression compiles and reads only the names its context provides, rule ids are unique,
each type belongs to the provider folder it sits in, and every usage key has a usage
mapping or is listed in `manual_usage_keys.yaml`.

| Option | Meaning |
|---|---|
| `--dir DIRECTORY` | Check this catalog directory instead of the one shipped with the package |

Output: `catalog is valid:` with the number of cost models, free types and rules, and exit code 0.
Otherwise one line per problem on standard error, as `PATH: MESSAGE` with `PATH` relative to the
catalog directory, and exit code 1.

## `stackweight catalog coverage`

```text
stackweight catalog coverage [--out FILE] [--provider-schema FILE]... [--provider-version PROVIDER=VERSION]... [--dir DIRECTORY]
```

Writes a Markdown report of what the catalog covers: cost models per provider, free types,
hidden-cost rules, expansion rules, and the price filters not yet checked against a live
price list. The report is deterministic, so a checked-in copy can be compared in CI.

| Option | Meaning |
|---|---|
| `--out FILE` | Write the report to `FILE` instead of standard output |
| `--provider-schema FILE` | Output of `terraform providers schema -json`; adds a backlog of the resource types the catalog does not cover yet. Repeat for several files |
| `--provider-version PROVIDER=VERSION` | Records the provider version the schema came from (`aws`, `azure` or `gcp`) |
| `--dir DIRECTORY` | Report on this catalog directory instead of the shipped one |

Exit code 0 on success, 1 when a schema file cannot be read, 2 for a malformed option.

## `stackweight catalog missing`

```text
stackweight catalog missing [--out FILE] [--dir DIRECTORY]
```

Writes what has no price, for each cloud: resource types of the Terraform provider that the catalog does
not know, types whose price is not public, with the reason, charges that ask for a usage figure or are left
out until somebody gives it, and price filters that were never compared with a real price row. It is the
part about prices of the page [What is missing](../benchmarks/missing.md).

| Option | Meaning |
|---|---|
| `--out FILE` | Write to `FILE`. In a page that exists, only the part between the command's two marks changes |
| `--dir DIRECTORY` | Report on this catalog directory instead of the shipped one |

Exit code 0 on success, 1 when the page has no marks or the catalog has problems.

## `stackweight parse`

```text
stackweight parse PATH --out FILE [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--region [CLOUD=]REGION]... [--with [NAME=]PATH]...
```

Parses a stack and writes the result as [`ParsedStack`](parsed-stack.md) JSON. The stack may hold
one format or several, and the format of each part is found from the files:

| Format | Found by | Guide |
|---|---|---|
| Terraform | `.tf` and `.tf.json` files | [Terraform](../getting-started/terraform.md) |
| Ansible | Playbooks | [Ansible](../getting-started/ansible.md) |
| CloudFormation and SAM | YAML or JSON files with `AWSTemplateFormatVersion` or resources of an AWS type | [CloudFormation](../getting-started/cloudformation.md) |
| AWS CDK | `cdk.json`, or a `cdk.out` folder | [CDK](../getting-started/cdk.md) |
| Azure ARM | JSON files whose `$schema` is a deployment template's | [ARM templates](../getting-started/azure-arm.md) |
| Bicep | `.bicep` files that deploy something and that no other file uses | [Bicep](../getting-started/bicep.md) |
| Kubernetes | Manifests, folders with a `kustomization.yaml`, and Helm charts (`Chart.yaml`) | [Kubernetes](../getting-started/kubernetes.md) |

Nothing in the stack is run. Terraform, CloudFormation, ARM and Bicep are evaluated by Stackweight's own
evaluators, Ansible templates by a sandboxed Jinja environment with no lookups, Helm templates and
Kustomize overlays by Stackweight's own readers, and a CDK app is read from the `cdk.out` that
`cdk synth` wrote.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | A stack directory or a `.zip` archive. A zip is checked and extracted into a temporary directory that is removed afterwards. A Kustomize overlay's own directory is read with the bases it names beside it |
| `--out FILE` | yes | File to write the JSON to. Its directory must exist; an existing file is replaced |
| `--env NAME` | no | The environment to read the code for, such as `prod`: its value files, overlay, parameters, `samconfig.toml` section or inventory, in every format at once. An unknown name ends the command. See [Production, staging and the rest](../getting-started/environments.md) |
| `--var-file F`, `--values F`, `-f F` | no | Goes over the files of `--env`. Terraform variable file (`.tfvars`, `.tfvars.json`), a parameter file for CloudFormation, SAM and CDK (`.json`, `.yaml`, `samconfig.toml`) or for ARM and Bicep (`.json`, `.bicepparam`), or a Helm values file (`.yaml`, `.yml`). A path that exists from the current directory is used as given; otherwise it is looked up from each root inside the stack (Helm values files from the stack itself) and must stay inside it. Repeat for several files, applied in order. Each file goes only to the code it is for, by its name and what it holds, so a project with several formats can be given the files of all of them. One that is for none of them, or that cannot be read, is named in a warning |
| `--var KEY=VALUE` | no | Terraform variable, template parameter or Helm value (`image.tag=1.2`) that wins over every file. `AWS::Region`, `AWS::AccountId` and `AWS::StackName` can be given too, and for ARM and Bicep `location`, which also sets where the resource group is. In a stack of several formats, each takes the names it knows. A value starting with `[` or `{` is read as JSON; anything else is a string |
| `--workspace W` | no | Value of `terraform.workspace`; default `default` |
| `--extra-var KEY=VALUE` | no | Ansible extra var that wins over every other Ansible variable. Values are read the same way as `--var` |
| `--cluster [ROOT:]KEY=VALUE,...` | no | What Kubernetes objects run on when the stack has no cluster, or which of its clusters. Keys: `service` (`eks`, `aks`, `gke`, `self-managed`), `cloud` (`aws`, `azure`, `gcp`, or `own` for your hardware), `region`, `node_type` (or `fargate`, `autopilot`), `nodes`, `min_nodes`, `max_nodes`, `control_planes`, `node_cpu`, `node_memory_gib`, `node_monthly_usd`, `cluster` (an address). With `ROOT:` it is for one directory of manifests only; repeat for several. See [Kubernetes](../getting-started/kubernetes.md#say-what-the-pods-run-on) |
| `--region [CLOUD=]REGION` | no | Region of the resources whose code does not say it, such as those of `provider "aws" {}`. With more than one cloud, put the cloud in front (`aws=eu-west-1`) and repeat. A region that the code says stays |
| `--with [NAME=]PATH` | no | Another deployment of the same system, kept somewhere else, written into the same file. Repeat for more. See [Several deployments](../getting-started/deployments.md) |

Every root in the stack is parsed and merged into one graph. `stack_kind` is the format that was read (`terraform`, `ansible` and so on), or `mixed` for
more than one, and `frameworks` lists them all. Addresses never collide:

- a stack with one Terraform root keeps Terraform's addresses (`aws_instance.api[0]`);
  with several roots each address starts with the root's path and a colon
  (`envs/prod:aws_instance.api[0]`);
- Ansible addresses start with `ansible.` and follow
  `ansible.<playbook>.<task>.<type>[<index>]`, for example
  `ansible.site.create_subnets.aws_subnet[2]`; with several Ansible roots the root's path
  and a colon follow the prefix (`ansible.deploy/aws:site.create_vpc.aws_vpc`);
- CloudFormation and SAM addresses start with `cloudformation.` and hold the logical id
  (`cloudformation.aws_instance.Web`), with the nested stacks before the type
  (`cloudformation.App.aws_instance.Web`); with several templates the template's path and a
  colon follow the prefix (`cloudformation.app.yaml:aws_instance.Web`);
- CDK addresses start with `cdk.` and hold the construct's path
  (`cdk.aws_instance.ShopApp/Api/Server0`); with several apps the app's path and a colon
  follow the prefix;
- ARM and Bicep addresses start with `arm.` and `bicep.`, then name the modules, the type and
  the resource: `arm.azurerm_linux_virtual_machine.vm-web-0`,
  `bicep.module.web[0].azurerm_public_ip.address`. With several templates the file's path and a
  colon follow the prefix (`bicep.envs/prod/main.bicep:azurerm_virtual_network.vnet`);
- Kubernetes addresses are `kubernetes.<type>.<namespace>/<name>`, such as
  `kubernetes.kubernetes_deployment.shop/web`. With several overlays, charts or directories
  the root's path and a colon follow the prefix
  (`kubernetes.overlays/production:kubernetes_deployment.shop/web`).

Problems inside the stack do not stop the parse. Syntax errors, unreadable or
vault-encrypted files, unmapped cloud modules and types, and skipped archive entries become
`warnings`; values that cannot be known become `unknowns`, and the ones a variable or extra
var can fill are marked `fillable`.

Output: the JSON file, and a line such as
`wrote out.json: 31 resources, 5 unknowns, 1 warning` on standard output. The unknowns and warnings
themselves are in the file. With [jq](https://jqlang.org/):

```sh
jq -r '.unknowns[] | "\(.address // "the stack"): \(.reason)"' out.json
jq -r '.warnings[] | "\(.code): \(.message)"' out.json
```

| Exit code | When |
|---|---|
| 0 | The file was written |
| 1 | No infrastructure code was found, the zip was rejected (the reason is printed, for example `archive rejected: path_traversal`), `PATH` is a file that is not a zip, or the output could not be written |
| 2 | Usage error: `PATH` does not exist, `--out` is missing, an assignment has no `=` or holds invalid JSON, or an absolute `--var-file` does not exist |

## `stackweight access`

```text
stackweight access PATH [--format table|json] [--out FILE] [--fail-on-findings] [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]...
```

Shows who can reach each resource and what each role may do, from the security groups,
firewall rules, bucket policies and IAM policies in the stack. Nothing is asked of a cloud
account. A rule that cannot be read is shown as not known, never as open or closed.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | Stack directory, `.zip` archive, or ParsedStack JSON file |
| `--format FORMAT` | no | `table` (the default) or `json` |
| `--out FILE` | no | Write to this file instead of standard output |
| `--fail-on-findings` | no | Exit with 1 when a warning was found, for use in CI |
| `--catalog DIRECTORY` | no | Catalog directory to use instead of the one shipped with the package |
| `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | no | As for `stackweight parse`. Ignored, with a warning, when `PATH` is a `ParsedStack` file |

The table has up to four parts: who can reach each resource (anyone on the internet, only Cloudflare or
CloudFront, named addresses, only its own network, nobody, or not known) and where that is allowed;
the ways in that are [not open to the internet](../getting-started/private-access.md), with who gets in
through Twingate, Tailscale or a Cloudflare tunnel and to what; what each role may do and on what; and
the findings.
[Map everything outside the stack](../getting-started/outside-services.md#see-who-can-reach-what)
shows an example.

Warnings are given for a resource behind Cloudflare or CloudFront that also accepts traffic
from anyone, SSH or remote desktop open to the internet, a database that accepts connections
from any address, and a role that may do everything. Notes are given for a role with full
access to every resource of a service, and for a function in a network with no way out.

Exit code 0 on success; 1 when the stack cannot be used, the output cannot be written, or
`--fail-on-findings` is given and a warning was found; 2 for a usage error.

## `stackweight security`

```text
stackweight security [PATH] (--cloud FOLDER | --run) [--regions LIST] [--profile NAME] [--subscription ID] [--project-id ID] [--state FILE] [--save FILE] [--push] [--all] [--accept RESOURCE --reason TEXT [--until YYYY-MM-DD]] [--accepted FILE] [--format table|json] [--out FILE] [--fail-on now|soon|look|never] [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]...
```

Shows what runs in the cloud over the code: what the internet reaches, and what differs. This is an
optional step after a deployment, and the only command that needs access to an account, which
[cloudg](https://github.com/morpheuslord/cloudg) reads. No other command needs it.
[Look at the running cloud](../getting-started/security-map.md) shows how to read the result.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | no | Stack directory (this one by default), `.zip` archive, or ParsedStack JSON file |
| `--cloud FOLDER` | this or `--run` | The folder that cloudg wrote its reports to, or a file made with `--save` |
| `--run` | this or `--cloud` | Have cloudg read the account now, in the clouds and regions of the code. With `--cloud`, its files are kept there |
| `--regions LIST` | no | With `--run`: read these regions, or `all` |
| `--profile NAME`, `--subscription ID`, `--project-id ID` | no | With `--run`: the AWS profile, Azure subscription or Google Cloud project |
| `--logs FOLDER` | | Also have [GVA](https://github.com/morpheuslord/GPT_Vuln-analyzer) read logs of AWS from a folder or an `s3://` bucket: [who got in and who changed what](../getting-started/security-map.md#ask-the-logs-as-well) |
| `--logs-days N` | `7` | With `--logs`: read this many days back, at most 30 |
| `--state FILE` | no | Terraform state, as `terraform state pull` prints it. It says which running resource is which, and what was applied. Only identifiers, the settings that the map compares, firewall rules and policy names are read from it |
| `--save FILE` | no | Also write what the map needs of the running cloud to this file, without secrets |
| `--push` | no | Also send that to the project on the server, which keeps it in place of the one before. With `--env`, it is kept for [that environment](../getting-started/security-map.md#one-map-for-each-environment). The security map has to be on for the project |
| `--format FORMAT` | no | `table` (the default) or `json` |
| `--out FILE` | no | Write to this file instead of standard output |
| `--all` | no | Also list every difference, way and finding that the problems sum up |
| `--accept RESOURCE` | no | [Leave the problem](../getting-started/security-map.md#leave-a-problem-as-it-is) with this resource as it is: it goes on the list of accepted problems and is not counted. Needs `--reason` |
| `--reason TEXT`, `--until YYYY-MM-DD` | no | With `--accept`: why it may stay, and the last day on which it may |
| `--accepted FILE` | no | The list of accepted problems; `security-accepted.yaml` next to the code unless given |
| `--fail-on WHAT` | no | Exit with 1 when there is a problem to fix `now`, to fix `soon` or worse, or to `look` at or worse. `never` is the default |
| `--catalog DIRECTORY` | no | Catalog directory to use instead of the one shipped with the package |
| `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | no | As for `stackweight parse` |

Exit code 0 on success; 1 when cloudg fails, something cannot be read or written, or `--fail-on`
finds something; 2 for a usage error, such as neither `--cloud` nor `--run`, or `--push` outside a project; 3 when the
server refuses or cannot be reached.

## `stackweight prices fetch`

```text
stackweight prices fetch PROVIDER [--service NAME]... [--region REGION]... --out FILE
```

Reads a provider's public list prices over HTTPS and writes a price snapshot file
(gzip JSON Lines with a header holding the row count and the SHA-256 of the rows).

| Argument or option | Required | Meaning |
|---|---|---|
| `PROVIDER` | yes | `aws` (AWS Price List Bulk API), `azure` (Azure Retail Prices API), `gcp` (GCP Cloud Billing Catalog API), or `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `twingate` and `tailscale`, whose prices are read from their published pricing pages |
| `--service NAME` | for `aws`, `azure` and `gcp` | Service to fetch, as the provider names it (`AmazonEC2`, `Virtual Machines`, `Compute Engine`). Repeat for several. The other platforms' services are all read when it is not given |
| `--region REGION` | no | Region to keep. Repeat for several; every region when not given |
| `--out FILE` | yes | Snapshot file to write. It is replaced only once the new file is complete |

GCP needs an API key in the `GCP_PRICING_API_KEY` environment variable. A price that is no
longer where the catalog expects it on a page is left out with a warning.

Output: `wrote FILE: N PROVIDER price rows` on standard output.

| Exit code | When |
|---|---|
| 0 | The snapshot was written |
| 1 | The price list could not be read (the HTTP status or error is printed), the GCP key is missing, nothing matched the services and regions given, a region does not exist (the nearest name is offered), or the file could not be written. No file is left behind, except when only some services failed: the file then holds the others and the missing ones are named |
| 2 | Usage error: unknown provider, `--out` missing, or `--service` missing for `aws`, `azure` or `gcp` |

## `stackweight prices check`

```text
stackweight prices check CASES... --prices FILE [--prices FILE]... [--all]
```

Compares what a price file gives with figures that somebody read on the providers' own pricing
pages. A case is a small stack, its usage, what the page says it costs, the page's address and
the day it was read. The repository keeps its cases in `packages/core/tests/realism/cases`, and
prices none of them itself. To run them against prices of today:

```bash
stackweight prices fetch aws --service AmazonEC2 --service AWSLambda --region us-east-1 --out aws.jsonl.gz
stackweight prices check packages/core/tests/realism/cases/aws.yaml --prices aws.jsonl.gz
```

`python tools/ci/release_price_services.py aws` prints every service the catalog reads. A case that differs
means that a filter picks the wrong price, or that the page has changed since. Cases whose page
works with sample prices of its own are skipped. `--all` lists the figures that agree as well.

Exit code 0 when every figure agrees, 1 when one differs or a charge has no price.

## `stackweight prices check-pages`

```text
stackweight prices check-pages [PROVIDER]...
```

Reads every published pricing page the catalog uses and lists each price that could not be
found on it. A provider that rewrites its page breaks the recipe for a price, and costs that
need it then show as unknown. Without `PROVIDER` it checks every platform priced from pages.

Exit code 0 when every price was found, 1 when one was not or a page could not be read.

## `stackweight prices import`

```text
stackweight prices import ROWS --out FILE [--source TEXT]
```

Builds a snapshot file from a JSON Lines file of price rows, one provider per file. Each
row has `provider`, `service`, `sku`, `region`, `unit`, `usd_per_unit`, `term`
(`on_demand`, `reserved` or `savings_plan`), `attributes`, `effective_from`, and optionally
`tier_start` and `tier_end`. Blank lines are skipped.

| Argument or option | Required | Meaning |
|---|---|---|
| `ROWS` | yes | The JSON Lines file of price rows |
| `--out FILE` | yes | Snapshot file to write |
| `--source TEXT` | no | Where the prices came from, kept in the header; default `imported from ROWS` |

Exit code 0 when written; 1 when a row is not valid (the line number is printed), the rows
name more than one provider, the file holds no rows, or the output cannot be written; 2
for a usage error such as a missing `ROWS` file.

## `stackweight prices verify`

```text
stackweight prices verify FILE...
```

Reads each snapshot file to the end, checks it against its header, and prints its
provider, row count, source, creation time, snapshot id, services and regions. The
snapshot id (`<provider>-<creation time>-<start of the rows' SHA-256>`) is what estimates
record in `snapshot_ids`.

Exit code 0 when every file is valid, 1 when any file is damaged or does not match its
header (the others are still described), 2 when a file does not exist.

## `stackweight report price`

```text
stackweight report price PATH --resource ADDRESS --prices FILE... [--charge ID] [--usage FILE]
                              [--region PROVIDER=REGION] [--catalog DIRECTORY]
```

Writes a [report of a wrong price](../catalog/report-a-price.md) for one resource of a stack and prints it, without names,
addresses, accounts and secrets. Sends nothing.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | Stack directory, `.zip` archive, or ParsedStack JSON file |
| `--resource ADDRESS` | yes | The resource, from the RESOURCE column of `estimate` |
| `--prices FILE` | yes | Price snapshot file. Repeat for several providers |
| `--charge ID` | no | The charge that is wrong, from the COMPONENT column. Needed when there are several |
| `--usage FILE` | no | Usage figures, as for `estimate` |
| `--region PROVIDER=REGION` | no | Region where the code says none |
| `--catalog DIRECTORY` | no | Catalog to use instead of the shipped one |

The report is on standard output. What was left out, and the address of the filled-in form, are on standard error. Exit
code 0 when written, 1 when the stack, a file, the resource or the charge cannot be used.

## `stackweight report bill`

```text
stackweight report bill PATH --prices FILE... [--usage FILE] [--region PROVIDER=REGION] [--catalog DIRECTORY]
```

Writes a [comparison with a real bill](../benchmarks/take-part.md): one line for each service with Stackweight's total, for you
to complete. The options are those of `report price`. Sends nothing.

## `stackweight report check`

```text
stackweight report check REPORT [--json FILE] [--fix FILE] [--catalog DIRECTORY]
```

Checks a report, the text of an issue written with one of the two forms, and prints the answer. For a price, it reads the
parts of the provider's official list that the case needs, over HTTPS. Google Cloud needs an API key in
`GCP_PRICING_API_KEY`. No address in the report is opened.

| Argument or option | Required | Meaning |
|---|---|---|
| `REPORT` | yes | File with the text of the issue |
| `--json FILE` | no | Also write the answer and the label it gives the issue |
| `--fix FILE` | no | Write a [correction file](../catalog/fix-a-price.md#the-correction-file) to start from, when there is enough for one |
| `--catalog DIRECTORY` | no | Catalog to use instead of the shipped one |

Exit code 0 whatever the answer is, 1 when a file cannot be used, 3 when the text is not a report.

## `stackweight report fix`

```text
stackweight report fix PATH... [--official] [--uncorrected] [--changed-since DIRECTORY] [--catalog DIRECTORY]
```

Checks [correction files](../catalog/fix-a-price.md#the-correction-file): this version has to give the right amount from the
rows in each file.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | Correction files, or a directory of them |
| `--official` | no | Also compare with the whole official price list of today |
| `--uncorrected` | no | This version lacks the fix, so it has to give the wrong amount that the file names |
| `--changed-since DIRECTORY` | no | Leave out files that are the same in this directory |
| `--catalog DIRECTORY` | no | Catalog to use instead of the shipped one |

Exit code 0 when every file is as it says, 1 when one is not.

## `stackweight estimate`

```text
stackweight estimate PATH --prices FILE... [--usage FILE] [--adjustments FILE] [--format table|json] [--out FILE] [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--region [CLOUD=]REGION]... [--with [NAME=]PATH]... [--copy NAME]... [--quiet]
```

Estimates the monthly cost of a stack. A directory or zip is parsed first, as
`stackweight parse` does; a `ParsedStack` JSON file is read as it is. The resource graph is
built with the catalog (provider defaults, derived resources, zones), then every resource
is priced with the snapshot files. See [Estimate a stack's monthly
cost](../getting-started/estimate.md) for a walk-through.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | A stack directory, a `.zip` archive, or a `ParsedStack` JSON file written by `stackweight parse` |
| `--prices FILE` | yes | Price snapshot file. Repeat for several providers; two files for one provider are an error |
| `--usage FILE` | no | YAML or JSON mapping of resource address to usage key to monthly figure. Keys about bytes also take size literals such as `500 GiB` |
| `--adjustments FILE` | no | YAML or JSON with `discount_pct`, `commitments`, `credits_usd`, `month_hours`, `range_low`, `range_high`, `display`, `free_allowances` and `worked_out_usage`; see [Adjustments](../getting-started/estimate.md#adjustments) |
| `--format` | no | `table` (default) or `json`. JSON has sorted keys and is the same, byte for byte, for the same inputs |
| `--out FILE` | no | Write the output to `FILE`; standard output then gets `wrote FILE: total X USD per month` |
| `--catalog DIRECTORY` | no | Use this catalog directory instead of the shipped one. It must pass `catalog validate` |
| `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | no | As for `stackweight parse`. Ignored, with a warning, when `PATH` is a `ParsedStack` file |
| `--quiet`, `-q` | no | Do not show the progress line (see [Progress line](#progress-line)) |
| `--region [CLOUD=]REGION` | no | Region of the resources whose code does not say it. As for `stackweight parse`, and also for a `ParsedStack` file |
| `--with [NAME=]PATH` | no | Another deployment of the same system, kept somewhere else. Repeat for more. See [Several deployments](../getting-started/deployments.md) |
| `--copy NAME` | no | A deployment that is a test or staging copy: it is left out of the total and gets its own. Repeat for more |

The table lists each line item (resource, component, category, quantity with its unit,
monthly cost), then the total, the low and high range, the total in the display currency
when one is set, the coverage counts, every resource or hidden-cost item that is not
priced with its reason, and the snapshot id per provider. A stack with Kubernetes workloads
also gets, per cluster, how many nodes the pods need, how full they are and each workload's
share of their cost. When nothing at all could be priced, the total reads "not known".

Warnings on standard error: a provider in the stack with no snapshot (its resources are
not priced), a service of which the price file has no prices, with the `--service` to add, a usage entry
whose address is not in the stack or whose figure no charge reads, a `--var` that nothing in the code takes,
and what could not be read (a missing module, chart or nested template, a file with an error), at most five
of those. When a warning is the reason that nothing was found, it is the error, with exit code 1.

| Exit code | When |
|---|---|
| 0 | The estimate was written |
| 1 | The stack cannot be read (no infrastructure code, a rejected zip, a file that is neither a zip nor a `ParsedStack`), a snapshot is damaged or two snapshots are for one provider, the usage or adjustments file is not valid, the catalog has problems, or the output cannot be written |
| 2 | Usage error: `PATH` or a `--prices` file does not exist, `--prices` is missing, or `--format` is not `table` or `json` |

## `stackweight evaluate`

```text
stackweight evaluate PATH --prices FILE... --definitions FILE [--scenario FILE] [--usage FILE] [--adjustments FILE] [--benchmarks DIR] [--month N] [--profile SPEC | --csv FILE] [--sweep] [--top N] [--format table|json] [--out FILE] [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--region [CLOUD=]REGION]... [--with [NAME=]PATH]... [--copy NAME]... [--quiet]
```

Evaluates cost, load and bottlenecks of a stack under one scenario. The stack is read as
`stackweight estimate` reads it. The scenario is applied, the load engine turns the
definition file's drivers into demand per resource and compares it with the benchmark
library's capacities, then the stack is priced with the usage the load produced. See
[Evaluate load and bottlenecks](../getting-started/load.md) for a walk-through.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | A stack directory, a `.zip` archive, or a `ParsedStack` JSON file written by `stackweight parse` |
| `--prices FILE` | yes | Price snapshot file. Repeat for several providers |
| `--definitions FILE` | yes | Load definition file: drivers, actions and relations in YAML |
| `--scenario FILE` | no | YAML or JSON scenario with `name`, `overrides`, `toggles`, `added_resources`, `attribute_fills`, `variable_fills`, `usage`, `load_inputs` and `pricing`. Without it the baseline (no changes) is evaluated; a file with no `name` is called `scenario` |
| `--usage FILE` | no | Usage figures as for `estimate`. Each figure replaces the load's figure for the same address and key, at every sweep scale |
| `--adjustments FILE` | no | Pricing adjustments as for `estimate`. Replaces the scenario's `pricing` |
| `--benchmarks DIR` | no | Your own benchmarks: every `*.yaml` file under `DIR`. What you measured (`user_measured`, as `stackweight benchmarks import` writes it) goes before the shipped library, as in a project on a server. Any other entries replace the library |
| `--month N` | no | Month of the stack's life to price, 1 to 120: stored data is the starting figure plus the growth up to the middle of this month. Replaces the scenario's `load_inputs.month`; 1 when neither says. See [Stored data over time](../definitions.md#stored-data-over-time) |
| `--profile SPEC`, `--csv FILE` | no | Simulate a load over time, as for [`stackweight load`](#stackweight-load) |
| `--sweep` | no | Also evaluate cost and peak use at 20 driver scales from 0.1x to 5x |
| `--top N` | no | Bottlenecks listed in the table (default 10). JSON lists all of them |
| `--format` | no | `table` (default) or `json`. JSON is the canonical evaluation without its wall time: sorted keys, the same byte for byte for the same inputs |
| `--out FILE` | no | Write the output to `FILE`; standard output then gets `wrote FILE: total X USD per month, top bottleneck ADDRESS DIMENSION at P%` |
| `--catalog DIRECTORY` | no | As for `estimate` |
| `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | no | As for `stackweight parse`. Ignored, with a warning, when `PATH` is a `ParsedStack` file |
| `--quiet`, `-q` | no | Do not show the progress line (see [Progress line](#progress-line)) |
| `--region [CLOUD=]REGION` | no | Region of the resources whose code does not say it. As for `stackweight parse`, and also for a `ParsedStack` file |
| `--with [NAME=]PATH` | no | Another deployment of the same system, kept somewhere else. Repeat for more. See [Several deployments](../getting-started/deployments.md) |
| `--copy NAME` | no | A deployment that is a test or staging copy: it is left out of the total and gets its own. Repeat for more |

The table shows the scenario name, the total, range, display currency and coverage as
`estimate` prints them, with what is not priced and why, then the bottlenecks (rank, resource, dimension, peak use, and the
saturation scale: the multiple of today's drivers at which peak use reaches 100%), the
unserved demand with its reason, the not-assessable resource dimensions counted by reason,
load warnings, steps that the stack's own network rules and roles do not allow, the simulation and the
sweep when asked for, and the snapshot id per provider.

Warnings on standard error: definition warnings as `warning: definitions PATH: MESSAGE`, and those of
`estimate`.

| Exit code | When |
|---|---|
| 0 | The evaluation was written |
| 1 | As for `estimate`, and also: the definition file has errors (each is printed as `error: definitions PATH: MESSAGE`), the scenario file is not valid or names an address the stack does not have, or the benchmark directory has problems |
| 2 | Usage error: `PATH`, a `--prices` file or the `--definitions` file does not exist, `--prices` or `--definitions` is missing, or an option value is not allowed |

## `stackweight load`

```text
stackweight load PATH --definitions FILE [--prices FILE]... [--profile SPEC | --csv FILE] [--scenario FILE] [--benchmarks DIR] [--top N] [--assumptions] [--check] [--follow ACTION] [--times N] [--format table|json] [--out FILE] [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--region [CLOUD=]REGION]... [--with [NAME=]PATH]... [--copy NAME]... [--quiet]
```

Shows the response time of each action, how far each limit goes, and, with a load profile, what
the load does to the stack over time: what breaks first and why, which changes would hold, and
what that time costs. For everything that scales it shows the count, its bounds and what changes it, and with a profile when it grew
and shrank, why, and what that did to the cost of an hour. See [Load over time](../getting-started/load.md#load-over-time) for a
walk-through and [the load model](load-model.md) for how it works.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | As for `evaluate` |
| `--definitions FILE` | yes | Load definition file. Its `load_profile` is used unless an option or the scenario gives another |
| `--prices FILE` | no | Price snapshot file, one per provider. Without one there are no costs, and AWS machine sizes, which are read from it, are not known |
| `--profile SPEC` | no | The profile on one line: a kind (`steady`, `day`, `week`, `spike`, `ramp` or `launch`), then settings after a colon, such as `day:peak=3`, `spike:to=5,rise=2m,hold=30m` or `launch:to=10,half_life=4h`. Lists (`hours`, `points`, `events`) go in a file |
| `--csv FILE` | no | A profile from a CSV file: a time and the requests per minute on each line. Times are dates (`2026-12-01T18:00:00Z`), Unix seconds or minutes from 0. With a header the columns `time` and `requests` are found by name |
| `--scenario FILE` | no | As for `evaluate`; `load_inputs.load_profile` holds a profile |
| `--benchmarks DIR` | no | As for `evaluate` |
| `--top N` | no | Limits listed in the table (default 10) |
| `--assumptions` | no | List every figure the simulation used with its source, not only the assumed ones |
| `--check` | no | Exit with code 3 when something breaks or a goal is missed, over the profile or, without one, at the peak |
| `--format` | no | `table` (default) or `json` with `latency`, `limits` and `timeline` ([the result](load-model.md#the-result)) |
| `--out`, `--catalog`, `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster`, `--region`, `--quiet` | no | As for `evaluate` |
| `--with [NAME=]PATH` | no | Another deployment of the same system, kept somewhere else. Repeat for more. See [Several deployments](../getting-started/deployments.md) |
| `--copy NAME` | no | A deployment that is a test or staging copy: it is left out of the total and gets its own. Repeat for more |
| `--follow ACTION` | no | Follow one action through every deployment and cloud, hop by hop, instead of the other tables; see [Follow a request](../getting-started/request-flow.md). JSON gets a `flow` entry |
| `--times N` | no | With `--follow`: how many times today's rate the action has (default 1) |

| Exit code | When |
|---|---|
| 0 | The result was written |
| 1 | As for `evaluate`, and also: the profile or the CSV file cannot be read |
| 2 | Usage error |
| 3 | With `--check`: something breaks or a goal is missed. Each reason is a line on standard error that begins with `check:` |

### Progress line

While `estimate` or `evaluate` runs for more than half a second, one line on standard error
shows the step, its counts, the percentage and, once it can be estimated, the time left:

```text
Load sweep: point 7 of 20, 35%, about 10 s left
```

The steps are applying the scenario, routing the load, finding saturation points (one check
per bottleneck), pricing (`312 of 500 resources`) and the sweep (one point per driver scale).
The time left comes from the time taken so far and the share done, smoothed so one slow step
does not make it jump, and is shown only once it is 2 seconds or more. The line is drawn only
when standard error is a terminal (never into a pipe, a file or a CI log, and not when `TERM`
is `dumb`) and is cleared before the result is printed, so standard output stays clean.
`--quiet` turns it off.

## `stackweight compare`

```text
stackweight compare BEFORE [AFTER] [--env-a NAME] [--env-b NAME] --prices FILE... [--prices-after FILE]... [--load FILE] [--load-after FILE] [--scenario FILE] [--benchmarks DIR] [--with [NAME=]PATH]... [--with-after [NAME=]PATH]... [--copy NAME]... [--format table|json|markdown] [--title TEXT] [--out FILE] [--fail-if LIMIT]... [--require-tag RULE]... [--catalog DIRECTORY] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--region [CLOUD=]REGION]... [--quiet]
```

Shows what changed between two versions of a system and why its cost and load moved. See
[Compare two versions](../getting-started/compare.md) for a walk-through.

| Argument or option | Required | Meaning |
|---|---|---|
| `BEFORE`, `AFTER` | yes | The two versions, each a directory, a `.zip` archive or a `ParsedStack` JSON file. Without `AFTER`, `--env-a` and `--env-b` compare two environments of `BEFORE` |
| `--env-a NAME`, `--env-b NAME` | no | The environment to read the earlier and the later version for. `--env` gives both; a version that does not have it is read as it is |
| `--prices FILE` | yes | Price snapshot file, one per provider |
| `--prices-after FILE` | no | Price snapshot files of the later version, to see what price changes did. Give all its providers |
| `--load FILE` | no | Load definition file. Without one, usage is not known and no load is shown |
| `--load-after FILE` | no | Load definition file of the later version, when it is another one |
| `--scenario FILE` | no | Scenario to look at both versions under. What it says about resources a version does not have is left out |
| `--benchmarks DIR` | no | As for `evaluate` |
| `--with [NAME=]PATH` | no | Another deployment of both versions, kept somewhere else. Repeat for more |
| `--with-after [NAME=]PATH` | no | A deployment of the later version only: a new one, or the later code of one given with `--with` under the same name. Repeat for more |
| `--copy NAME` | no | A deployment that is a copy, left out on both sides. Repeat for more |
| `--format` | no | `table` (default), `json` ([the fields](comparison.md)) or `markdown`, a comment for a pull request |
| `--title TEXT` | no | Heading of the Markdown (default `Cost and load`) |
| `--fail-if LIMIT` | no | End with exit code 5 when a limit is passed: `cost` or `users`, then `>`, `>=`, `<` or `<=`, then an amount. With a sign it is a change against the version before (`cost>+10%`, `cost>+50`, `users<-5%`), without one the figure itself (`cost>2500`, `users<1000`). A figure that is not known fails its limit. Repeat for more |
| `--require-tag RULE` | no | End with exit code 5 when a resource of the later version misses a tag: `owner`, `env=prod\|staging` or `backup=daily for aws_db_*`. See [the rules](../getting-started/pull-requests.md#tags-that-resources-must-have). Repeat for more |
| `--out`, `--catalog`, `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster`, `--region`, `--quiet` | no | As for `evaluate`; used for both versions |

| Exit code | When |
|---|---|
| 0 | The comparison was written, whatever it says |
| 1 | A version, a price file, a definition or the scenario cannot be used, or the output cannot be written |
| 2 | Usage error, or a limit that cannot be read |
| 5 | A `--fail-if` limit was passed or a `--require-tag` tag is missing. The comparison was written |

## `stackweight define`

```text
stackweight define [PATH] [--load FILE] [--set KEY=VALUE]... [--yes] [--edit] [--list] [--copy NAME]... [--live NAME]... [--owner ADDRESS=DEPLOYMENT]... [--with [NAME=]PATH]... [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [-C DIR]
```

Compares the code with the load file, asks about what neither of them says, and adds the answers to the
file. What is there already is not touched. See [Fill in what the code can't
tell](../getting-started/define.md) for a walk-through.

In a project the answers are kept in `.stackweight`. With `PATH` or `--load` it works on any stack and
writes a load file for the other commands.

| Argument or option | Meaning |
| --- | --- |
| `PATH` | Directory, `.zip` archive or `ParsedStack` JSON file to ask about |
| `--load FILE` | The load file to read and write (default `load.yaml`) |
| `--set KEY=VALUE` | An answer. `--list` shows the keys. Repeat for more |
| `--yes`, `-y` | Take the suggestion for everything not given |
| `--edit` | Ask for the numbers in the load file again as well |
| `--list` | Print the questions as JSON and stop: `key`, `ask`, `why`, `kind`, `suggestion`, `choices`, `answered_by_the_code`, `optional` |
| `--copy NAME` | This deployment is a test or staging copy. Repeat for more |
| `--live NAME` | This deployment is part of the live system. Repeat for more |
| `--owner ADDRESS=DEPLOYMENT` | Which deployment counts a thing that two of them declare, or `both`. Only in a project. Repeat for more |
| `--with`, `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | As for `stackweight evaluate` |
| `-C DIR` | Work as if started in this folder |

Exit code 0 when the file is complete; 1 when the stack or the file cannot be read or an answer does not
fit; 2 when something is missing and there is no terminal to ask on.

## `stackweight scan` and `push`

```text
stackweight scan [PATHS]... [--with NAME=PATH]... [--prices FILE]... [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--offline] [--ci] [--fail-if LIMIT]... [--require-tag RULE]... [--markdown FILE] [--comment] [--json] [--quiet] [-C DIR]
stackweight push [-m MESSAGE] [--commit | --new-scan] [--branch NAME] [--keep NAME]... [--with-code] [the options of scan but --comment]
```

`scan` reads the base and every other deployment together and shows what differs from the last recorded scan. It
records nothing. `push` reads them the same way and records them as one scan, here and on the project's server. See
[Scan from your terminal](../getting-started/agent.md) for a walk-through.

The project is the folder with `.stackweight` in it, here or above. The first `scan` or `push` makes one.

| Argument or option | Meaning |
| --- | --- |
| `PATHS` | Folders the system is in, when it isn't the whole project. Remembered; `.` is everything again. A folder outside the project becomes a deployment, as with `--with` |
| `--with NAME=PATH` | A deployment kept somewhere else. Remembered. Repeat for more |
| `--prices FILE` | Price snapshot file, one per provider. Remembered. Without any, the server works out the costs |
| `--var-file`, `--var`, `--extra-var`, `--cluster` | As for `stackweight parse`. Files and clusters are remembered |
| `--workspace W` | Value of `terraform.workspace`. Remembered |
| `--env [DEPLOYMENT=]NAME` | The environment to read the code for. With a deployment's name or folder in front, for that one alone. Remembered; repeat for several deployments |
| `--offline` | Don't ask the server for anything. A push is kept and sent with the next one |
| `--json` | Print the answer as JSON |
| `--quiet`, `-q` | Do not show the progress line |
| `-C DIR` | Work as if started in this folder. The commands below take it too where their synopsis shows it |
| `-m`, `--message TEXT` | What changed. Without it, a few words about what did |
| `--commit` | Save it as the next commit of the branch and don't ask |
| `--new-scan` | Save it as a scan with a history of its own. Off a terminal, name that history with `--branch` |
| `--branch NAME` | The branch it goes on |
| `--keep NAME` | Take a deployment from the last scan, when it can't be read. Repeat for more |
| `--with-code` | Also send the code files. The project has to allow it. Files that hold values stay here |

`push` is all or nothing. It records nothing when a deployment can't be read, when one changed its framework on the
first branch, when the server's branch has a newer scan, or when a limit is passed. The question where a scan goes is
only asked on a terminal, on the first branch.

## `stackweight scan` and `push` in a build

| Option | Meaning |
| --- | --- |
| `--ci` | Never ask, show no progress, and print JSON |
| `--fail-if LIMIT` | End with exit code 5 when a limit is passed, as for `compare`. `push` then records nothing. Repeat for more |
| `--require-tag RULE` | The same when a resource misses a tag: `owner`, `env=prod\|staging` or `backup=daily for aws_db_*`. It needs no server and no prices. See [the rules](../getting-started/pull-requests.md#tags-that-resources-must-have). Repeat for more |
| `--markdown FILE` | Also write what changed and why to `FILE`, for a comment on a pull request |
| `--comment` | `scan` only. In a build on GitHub or GitLab, write the same as one comment on the pull request, updated by every later build. A comment that can't be written is a note, not an error. [Comment on pull requests](../getting-started/pull-requests.md) has complete files |

`--comment` finds the pull request from the variables that the host sets. It writes with `STACKWEIGHT_COMMENT_TOKEN`, or
with `GITHUB_TOKEN` on GitHub, and sends the token only to the API of that host, over HTTPS. On GitHub it
also adds the text to the summary of the build. For a fork's code under `pull_request_target` it
ends with exit code 1 before anything is read.

The JSON has the branch, the scan before (`since`), each deployment with what was added, changed and removed,
what is still to be filled in, the figures `before` and `after`, `limits_passed`, one line for each, and `tags_to_fix`: the resource, its address, type, file
and line, and its `problems`. `push`
adds `saved`: the number, the branch, whether it was sent, and the address of its page. It is `null` when nothing
was recorded.

A limit on a change needs a scan to compare with. When the server has one and this machine can't get it, the
command ends with an error instead of keeping the limit.

| Exit code | When |
| --- | --- |
| 0 | Done, and every limit was kept |
| 1 | Something could not be read, so nothing was recorded |
| 2 | Usage error, or a limit or a rule about tags that cannot be read |
| 3 | The server could not be reached or refused |
| 5 | A limit was passed or a tag is missing |

## `stackweight ci`

```text
stackweight ci [--fail-if LIMIT]... [--require-tag RULE]... [-C DIR]
```

What the [GitHub Action and the GitLab template](../getting-started/pull-requests.md) run. It finds out from the
variables of the host what the build is for:

| The build is for | It does |
| --- | --- |
| A pull or merge request | `scan --comment`, held against the limits and the tags |
| The default branch | `push --commit` with the message of the commit. Limits and tags don't stop it: the change is merged |
| Anything else | `scan`, held against the limits and the tags |
| A fork or Dependabot, which get no secrets | Only the rules about tags, and a note that says so |

| Variable | Meaning |
| --- | --- |
| `STACKWEIGHT_AGENT_URL`, `STACKWEIGHT_AGENT_KEY` | The server and the key, as for [any build](../getting-started/agent.md#in-a-build). Without them nothing is recorded or compared |
| `STACKWEIGHT_FAIL_IF` | More limits, one on each line or with `;` between them |
| `STACKWEIGHT_REQUIRE_TAGS` | More rules about tags, written the same way |

It ends with exit code 1 when there is a server but no key or no `.stackweight/project`, so that a build doesn't pass
because it had nothing to compare with. Otherwise the exit codes are those of `scan` and `push`.

## `stackweight status`, `log`, `diff`, `show` and `blame`

```text
stackweight status [--json] [-C DIR]
stackweight log [WHICH] [--graph] [--all] [-n N] [--json] [-C DIR]
stackweight diff [FIRST] [SECOND] [--stat] [--markdown] [--prices FILE]... [--offline] [--json] [--quiet] [-C DIR]
stackweight show [WHICH] [--prices FILE]... [--offline] [--json] [--quiet] [-C DIR]
stackweight blame ADDRESS [WHICH] [--prices FILE]... [--offline] [--json] [--quiet] [-C DIR]
```

| Command | Does |
| --- | --- |
| `status` | Shows the branch, the files that changed since the last scan, and what isn't pushed or pulled yet. It reads no infrastructure code and asks no server |
| `log` | Lists the scans, the newest first, with price and users. `--graph` draws branches and merges, `--all` shows every branch, `-n N` at most so many |
| `diff` | Shows what differs and why the price moved. Without `SECOND` it compares with the files here; without both, the newest scan with the files. `--stat` shows only the deployments and how many resources changed, `--markdown` writes it for a comment |
| `show` | Shows one scan: who, when, its deployments and what it changed |
| `blame` | Shows who last changed each setting of a resource, in which scan, and what the resource cost then |

`WHICH`, `FIRST` and `SECOND` name a scan:

| Written | Means |
| --- | --- |
| `21` or `#21` | Scan number 21 |
| `6f7f93e` | A scan by the start of its id |
| `main`, `v1` | The newest scan of a branch, or a tag |
| `server/main` | What the server's branch was at the last `fetch` |
| `HEAD`, `HEAD~2` | The newest scan of this branch, and two before it |
| `main..bicep` | Both sides of a `diff`; in `log`, what `bicep` has and `main` hasn't |
| `load@3` | The third version of the load on this branch, only in `diff` and with another one |

On a terminal, a long answer opens in the pager that `PAGER` names.

## `stackweight branch`, `switch`, `merge` and `tag`

```text
stackweight branch [NAME [START]] [-d NAME | -D NAME] [-m NEW] [--json] [-C DIR]
stackweight switch NAME [-c [START]] [-C DIR]
stackweight merge [BRANCH] [-m MESSAGE] [--ours NAME]... [--theirs NAME]... [--continue | --abort] [--offline] [-C DIR]
stackweight tag [NAME [WHICH]] [-d NAME] [--json] [-C DIR]
```

| Command | Does |
| --- | --- |
| `branch` | Lists the branches. With `NAME`, starts one from `START` and moves to it. `-d` deletes one whose scans another branch has, `-D` any. `-m` renames the present one, or `NAME` |
| `switch` | Moves to a branch, or starts it with `-c`. Your files stay as they are |
| `merge` | Joins a branch into the present one, deployment by deployment. On the branch itself, it is merged into the first branch. `--ours` and `--theirs` say which side counts for a deployment, for `load`, or for `all`. After a conflict, `--continue` goes on and `--abort` forgets the merge. `--offline` records it here and sends it with the next push |
| `tag` | Lists the tags, gives a scan a name, or removes one with `-d` |

A branch gets to the server with its first push.

## `stackweight undo`, `restore` and `live`

```text
stackweight undo [WHICH] [-m MESSAGE] [--offline] [-C DIR]
stackweight restore WHICH [-m MESSAGE] [--offline] [-C DIR]
stackweight live [WHICH] [--clear] [-C DIR]
```

`undo` and `restore` make a new scan with the content of an earlier one, its load included. `undo` takes the one before the newest when
none is named. Nothing is deleted, and your code is not touched.

`live` shows or marks which scan is running for real, and `--clear` takes the mark off. On a server that takes a maintainer: from a terminal signed in with
`stackweight login --allow-changes`, or in the web app.

## `stackweight init`, `clone`, `fetch`, `pull`, `remote` and `config`

```text
stackweight init [DIRECTORY] [--name TEXT]
stackweight clone PROJECT [DIRECTORY] [--server URL] [--depth N] [--ca-bundle FILE] [--allow-http] [--quiet]
stackweight fetch [--depth N] [--quiet] [-C DIR]
stackweight pull [--ours | --theirs] [--depth N] [--quiet] [-C DIR]
stackweight remote [URL] [--project NAME] [--remove] [--ca-bundle FILE] [--allow-http] [--json] [-C DIR]
stackweight config [SETTING [VALUE]] [--unset] [--json] [-C DIR]
```

| Command | Does |
| --- | --- |
| `init` | Starts a project: a `.stackweight` folder beside the code, called `--name`. `scan` does it too |
| `clone` | Connects a folder to a project on a server and gets its scans. No code is downloaded. `--server` names the server when you use several |
| `fetch` | Gets what others pushed, and leaves your branch as it is |
| `pull` | Gets it and brings the branch up to date. Scans you didn't send yet go on top. `--ours` and `--theirs` decide where both changed the same deployment |
| `remote` | Shows the server, connects the project to one, or disconnects it with `--remove`. `--project` names the project there, which is made when there is none of that name and you may |
| `config` | Shows or changes a setting: `name`, `author`, `load`, `workspace`, `prices`, `var_files`, `ignore`, `paths` or `elsewhere`. `--unset` sets it back |

`--depth` is the most scans to get the first time (default 100).

These commands, and those in the sections above from `scan` on, end with:

| Exit code | When |
| --- | --- |
| 0 | Done |
| 1 | It could not be done; the reason and what to do are printed |
| 2 | Usage error, no project here, or a setting that is not valid |
| 3 | The server could not be reached or refused |
| 5 | `scan` and `push`: a `--fail-if` limit was passed or a `--require-tag` tag is missing |

## `stackweight completion`

```text
stackweight completion bash|zsh|fish
```

Prints the script that completes commands, options, branches, tags, scans and resources at the press of Tab.
[Tab completion](../getting-started/agent.md#tab-completion) says where to put it.

## `stackweight login`, `logout` and `whoami`

```text
stackweight login [URL] [--code] [--key] [--allow-changes] [--key-file FILE] [--name TEXT] [--ca-bundle FILE] [--allow-http] [-C DIR]
stackweight logout [URL] [--all] [-C DIR]
stackweight whoami [URL] [--all] [--json] [-C DIR]
```

Sign in to a server, sign out, and show whose key this machine has. Without a `URL` it is the
project's server, or the one signed in to last. See [Sign in from a
terminal](../getting-started/sign-in.md).

| Option | Meaning |
| --- | --- |
| `--code` | Don't open a browser here |
| `--key` | Sign in with a key made in the web app, asked for without showing it or read from standard input |
| `--allow-changes` | Also ask to change projects: their name, settings and deployments, and which scan is live. The page has a box for it, and your role has to allow it. Not with `--key` |
| `--key-file FILE` | Keep the key in a file that only you can read, instead of the keyring |
| `--name TEXT` | What the web app calls this machine (default: its host name) |
| `--ca-bundle FILE` | Certificate authorities to trust for this server. Remembered |
| `--allow-http` | Allow `http://` for a server on `localhost`, `127.0.0.0/8` or `::1` |
| `--all` | Every server |
| `--json` | Print the answer as JSON. The key is never in it |

A key is looked for in `STACKWEIGHT_AGENT_KEY`, in the file named by `STACKWEIGHT_AGENT_KEY_FILE`, and then
where `login` put it. A key from the environment is used only for the server in `STACKWEIGHT_AGENT_URL`, or for
one this machine is signed in to.

| Exit code | When |
| --- | --- |
| 0 | Done |
| 2 | You are not signed in (`whoami`), or the address, the key's form or the place to keep it is not usable |
| 3 | The server could not be reached, refused, or the code ran out |

## `stackweight project`

```text
stackweight project show [--json] [-C DIR]
stackweight project rename NAME [-C DIR]
stackweight project deployment NAME [--rename NEW] [--copy] [--copy-of NAME] [--live] [--cluster CLUSTER] [--first] [-C DIR]
stackweight project load [--restore N] [--json] [-C DIR]
```

| Command | Does |
| --- | --- |
| `show` | Shows the name, the server, the branch and the deployments |
| `rename` | Gives the project another name, here and on its server. There it takes a terminal signed in with `--allow-changes` |
| `deployment` | Changes a deployment: its name (`--rename`), whether it is a test copy with a total of its own (`--copy`, or `--copy-of` for the copy of one deployment) or a part of the live system (`--live`), the cluster it runs on (`--cluster` with an address, `eks`, `aks`, `gke` or `self_managed`; empty takes it back), or its place: `--first` makes it the base. Kept in `.stackweight`, and told to the server when the terminal is signed in with `--allow-changes` |
| `load` | Lists the versions of the load on the server. `--restore N` brings one back into your load file |

## `stackweight benchmarks import`

```text
stackweight benchmarks import TOOL FILE --match KEY=VALUE... --out FILE [--date YYYY-MM-DD]
```

Reads the results of a load test and adds what was measured to a file for `--benchmarks`. The same run
imported twice replaces itself.

| Argument or option | Required | Meaning |
| --- | --- | --- |
| `TOOL` | yes | `pgbench`, `sysbench`, `k6` or `jmeter` |
| `FILE` | yes | The tool's output: see [Your own measurements](../getting-started/load.md#your-own-measurements) |
| `--match KEY=VALUE` | yes | What was tested: `provider`, `type`, and every attribute that has to be the same. `true`, `false` and numbers are read as such; write a number that is text as `'version="15"'`. Repeat for each |
| `--out FILE` | yes | The YAML file to add to. It is made when it is not there |
| `--date YYYY-MM-DD` | no | The day of the test; today when left out |

Exit code 1 when the results or the file can't be read.

## `stackweight benchmarks validate`

```text
stackweight benchmarks validate [--dir DIRECTORY] [--write-sources FILE]
```

Loads every benchmark entry and checks it: each file matches the entry schema, ids are
unique, every entry cites a source URL and a retrieval date, the unit is the dimension's
unit, and no `user_measured` entry (a project's own run) is in the library. In a directory of your own
such entries are fine, and need no source URL.

| Option | Meaning |
|---|---|
| `--dir DIRECTORY` | Check this directory, as you give it to `--benchmarks`, instead of the library shipped with the package |
| `--write-sources FILE` | Also write the Markdown sources page, one row per entry |

Output: `benchmark library is valid: N entries`, and exit code 0. Otherwise one line per
problem on standard error, as `WHERE: MESSAGE`, and exit code 1. The repository's
[benchmark sources page](../benchmarks/SOURCES.md) is written with
`stackweight benchmarks validate --write-sources docs/benchmarks/SOURCES.md`; a test fails
when it is out of date.

## `stackweight agent login`

```text
stackweight agent login [--url URL] [--project ID] [--ca-bundle FILE] [--allow-http] [--store-key]
```

Saves the server URL, the project id and the connection options in `agent.toml` in the
per-user configuration directory, or in the file named by `STACKWEIGHT_AGENT_CONFIG`. The
file is readable by the current user only and never holds the agent key. A value not given
is kept from the existing file or taken from the environment. It sets up the
`stackweight agent` commands only; for a project, use [`stackweight
login`](#stackweight-login-logout-and-whoami).

| Option | Meaning |
|---|---|
| `--url URL` | Server URL. It must use `https://` |
| `--project ID` | Project id, a UUID as shown on the project page |
| `--ca-bundle FILE` | PEM file of certificate authorities to trust instead of the system ones |
| `--allow-http` | Allow `http://` for a server on `localhost`, `127.0.0.0/8` or `::1`. Refused for any other host |
| `--store-key` | Ask for the agent key without showing it, and store it in the operating system keyring under the server URL |

Exit code 0 when saved; 2 when the URL or project is missing or not valid, the key is not
in the `swk_<id>_<secret>` format, or no keyring is usable.

## `stackweight agent scan`

```text
stackweight agent scan PATH [--project ID] [--env NAME] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]... [--cluster [ROOT:]KEY=VALUE,...]... [--dry-run] [--out FILE] [--url URL] [--ca-bundle FILE] [--allow-http] [--wait] [--quiet]
```

Parses the stack as `stackweight parse` does and submits the `ParsedStack` as a new scan of
the project. Only the parsed result is sent, never file contents.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | A stack directory or a `.zip` archive |
| `--project ID` | no | Project id; overrides the environment and the configuration file |
| `--env`, `--var-file`, `--var`, `--workspace`, `--extra-var`, `--cluster` | no | As for `stackweight parse` |
| `--dry-run` | no | Parse only. Nothing is sent and no URL or key is needed |
| `--out FILE` | no | Also write the `ParsedStack` JSON that is sent (or would be) to `FILE` |
| `--url`, `--ca-bundle`, `--allow-http` | no | As for `agent login`, for this run only |
| `--wait` | no | After sending, follow the scan on the server until it is estimated, showing its progress. The key needs the `results.read` scope |
| `--quiet`, `-q` | no | With `--wait`, show no progress, only the result |

Each setting is taken from the command line first, then the environment
(`STACKWEIGHT_AGENT_URL`, `STACKWEIGHT_AGENT_PROJECT`, `STACKWEIGHT_AGENT_CA_BUNDLE`), then
the configuration file. The key is taken from `STACKWEIGHT_AGENT_KEY`, then the file named
by `STACKWEIGHT_AGENT_KEY_FILE`, then the keyring, then a hidden prompt when running on a
terminal outside CI. It is never printed.

Output: `sent N resources, N unknowns, N warnings` and `scan ID queued: PAGE` on standard
output, where `PAGE` is the scan's page in the web app
(`https://<host>/<org>/p/<project>/scans/ID`, built from the server's `PUBLIC_BASE_URL`).
A server too old to send the page prints `open it from the project's Scans page` instead. With `--dry-run`:
`dry run: parsed ...; N bytes compressed; nothing was sent`.

With `--wait` the agent then reads the scan's progress events. On a terminal it shows one
progress line on standard error (`Load sweep: point 7 of 20, 35%, about 10 s left`); elsewhere
it prints each new stage once on standard error. It ends with `scan ID done: MESSAGE` on
standard output. A dropped stream is opened again (the server replays its last event), up to
three times in a row, and the wait gives up after 30 minutes. A key without `results.read`
gets a warning and the command still exits 0, since the scan was sent.

| Exit code | When |
|---|---|
| 0 | The scan was accepted, or the dry run finished |
| 1 | The stack cannot be read, or `--out` cannot be written |
| 2 | Usage or configuration error: no URL, project or key, a key in the wrong format, or a URL that is not allowed |
| 3 | The server could not be reached or refused the request (for example an expired key, a payload over the size limit, or too many submissions); the reason is printed |
| 4 | With `--wait`: the scan failed on the server; its reason is printed |

## `stackweight agent status`

```text
stackweight agent status [--project ID] [--url URL] [--ca-bundle FILE] [--allow-http]
```

Prints the configuration file path, the server, the project and where the key came from,
then calls `GET /api/v1/agent/whoami` and prints the key's name, its project and its expiry.
Warns on standard error when the key belongs to another project than the configured one or
expires within 14 days. Options and exit codes as for `agent scan`.

## `stackweight agent scanner`

```text
stackweight agent scanner [--url URL] [--clouds LIST] [--environment NAME] [--ca-bundle FILE] [--alive FILE] [--once]
```

Reads the running cloud whenever the server asks for it, until it is stopped. It needs
[cloudg](https://github.com/morpheuslord/cloudg) and a sign-in to the cloud that may only read: the one that the project has on the
server, or for a cloud without one there, the sign-in of this machine. The compose profile
`security-scan` runs it in a container; [Read your running cloud from the server](../deploy/security-scan.md) is the guide.

| Option | Environment variable | Meaning |
|---|---|---|
| | `STACKWEIGHT_SCANNER_KEYS` | A scanner key for all projects, or agent keys of single projects with the scope `security.scan`, with commas between them |
| | `STACKWEIGHT_SCANNER_KEYS_FILE` | A file with them instead |
| `--url URL` | `STACKWEIGHT_AGENT_URL` | Server URL. Plain HTTP only to a container on the same network |
| `--clouds LIST` | `STACKWEIGHT_SCANNER_CLOUDS` | The clouds that this machine is signed in to: `aws` (the default), `azure`, `gcp` |
| `--environment NAME` | `STACKWEIGHT_SCANNER_ENVIRONMENT` | The environment that this machine is signed in to, such as `prod`. It then takes scans of this one only. Without it, those for every environment that has no reading of its own, and those of any environment with a sign-in on the server |
| `--ca-bundle FILE` | `STACKWEIGHT_AGENT_CA_BUNDLE` | PEM file of certificate authorities to trust, for a private CA |
| `--alive FILE` | | Touch this file while it works, for a health check |
| `--once` | | Do what waits now, and end |

Exit code 0 when it is stopped; 2 when the URL or a key is missing or not valid.

## `stackweight agent scans`

```text
stackweight agent scans list [--json] [--project ID] [--url URL] [--ca-bundle FILE] [--allow-http]
stackweight agent scans rename SCAN [NAME] [--reset] [--project ID] [--url URL] [--ca-bundle FILE] [--allow-http]
stackweight agent scans delete SCAN [--yes] [--project ID] [--url URL] [--ca-bundle FILE] [--allow-http]
```

Manage the project's scans with the agent key. Connection settings and the key are found
as for `agent scan`.

| Command | Key scope | Does |
|---|---|---|
| `list` | `results.read` | Prints one line per scan, newest first: number, name, status, source, resources, when (UTC) and id. `--json` prints the list as JSON |
| `rename SCAN NAME` | `scans.manage` | Sets the display name (up to 200 characters). `--reset` removes it, so the scan shows as `Scan #N` again |
| `delete SCAN` | `scans.manage` | Deletes the scan with its scenarios and results. Asks first on a terminal; outside one (CI) it needs `--yes`. Scans edited from it are kept |

`SCAN` is a scan id, or the scan's number in the project (`4` or `#4`); a number is looked
up with `list`, so it also needs `results.read`. A key without the scope a command needs
gets exit code 3 and a message naming the scope. Exit codes as for `agent scan`.

## Exit codes

The message is on standard error. Each command's section says exactly when.

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | An input could not be used or an output could not be written. Also `access --fail-on-findings` with a warning, and a check that found something (`catalog validate`, `benchmarks validate`, `prices verify`, `prices check`, `prices check-pages`, `report fix`) |
| 2 | Usage error: an unknown option, a missing one, or a file that does not exist |
| 3 | `load --check`: something breaks or a goal is missed. `report check`: the text is not a report. Commands that talk to a server: it could not be reached or refused the request |
| 4 | `agent scan --wait`: the scan failed on the server |
| 5 | `compare`, `scan`, `push` and `ci`: a `--fail-if` limit was passed or a `--require-tag` tag is missing |
