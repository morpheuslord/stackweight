# Command-line reference

The `stackweight` command is installed with the `stackweight` Python package. This page
lists every command available in the current version.

## `stackweight`

```text
stackweight [--version] [--help] COMMAND [ARGS]...
```

| Option | Effect |
|---|---|
| `--version` | Prints `stackweight <version>` and exits with code 0 |
| `--help` | Prints usage and exits with code 0 |

Running `stackweight` with no command prints usage.

## `stackweight schema export PATH`

Writes the `ParsedStack` JSON Schema (draft 2020-12, generated from the Pydantic models) to
`PATH`.

| Argument | Required | Meaning |
|---|---|---|
| `PATH` | yes | File to write. Parent directories must exist; an existing file is replaced. |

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

Output: `catalog is valid: ...` with counts, and exit code 0. Otherwise one line per problem
on standard error, as `PATH: MESSAGE` with `PATH` relative to the catalog directory, and
exit code 1.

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

## `stackweight parse`

```text
stackweight parse PATH --out FILE [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]...
```

Parses a Terraform stack, an Ansible project, or a stack holding both, and writes the
result as [`ParsedStack`](parsed-stack.md) JSON. Nothing in the stack is run: Terraform is
evaluated by Stackweight's own HCL evaluator and Ansible templates by a sandboxed Jinja
environment with no lookups.

| Argument or option | Required | Meaning |
|---|---|---|
| `PATH` | yes | A stack directory or a `.zip` archive. A zip is checked and extracted into a temporary directory that is removed afterwards |
| `--out FILE` | yes | File to write the JSON to. Its directory must exist; an existing file is replaced |
| `--var-file F` | no | Terraform variable file. A path that exists from the current directory is used as given; otherwise it is looked up from each Terraform root inside the stack and must stay inside it. Repeat for several files, applied in order |
| `--var KEY=VALUE` | no | Terraform variable that wins over every file. A value starting with `[` or `{` is read as JSON; anything else is a string |
| `--workspace W` | no | Value of `terraform.workspace`; default `default` |
| `--extra-var KEY=VALUE` | no | Ansible extra var that wins over every other Ansible variable. Values are read the same way as `--var` |

Every Terraform root and every Ansible root in the stack is parsed and merged into one
graph. `stack_kind` is `terraform`, `ansible` or `mixed`. Addresses never collide:

- a stack with one Terraform root keeps Terraform's addresses (`aws_instance.api[0]`);
  with several roots each address starts with the root's path and a colon
  (`envs/prod:aws_instance.api[0]`);
- Ansible addresses start with `ansible.` and follow
  `ansible.<playbook>.<task>.<type>[<index>]`, for example
  `ansible.site.create_subnets.aws_subnet[2]`; with several Ansible roots the root's path
  and a colon follow the prefix (`ansible.deploy/aws:site.create_vpc.aws_vpc`).

Problems inside the stack do not stop the parse. Syntax errors, unreadable or
vault-encrypted files, unmapped cloud modules and skipped archive entries become
`warnings`; values that cannot be known become `unknowns`, and the ones a variable or extra
var can fill are marked `fillable`.

Output: the JSON file, and a line such as
`wrote out.json: 31 resources, 5 unknowns, 1 warnings` on standard output.

| Exit code | When |
|---|---|
| 0 | The file was written |
| 1 | No Terraform or Ansible files were found, the zip was rejected (the reason is printed, for example `archive rejected: path_traversal`), `PATH` is a file that is not a zip, or the output could not be written |
| 2 | Usage error: `PATH` does not exist, `--out` is missing, an assignment has no `=` or holds invalid JSON, or an absolute `--var-file` does not exist |

## `stackweight prices fetch`

```text
stackweight prices fetch PROVIDER --service NAME... [--region REGION]... --out FILE
```

Reads a provider's public list prices over HTTPS and writes a price snapshot file
(gzip JSON Lines with a header holding the row count and the SHA-256 of the rows).

| Argument or option | Required | Meaning |
|---|---|---|
| `PROVIDER` | yes | `aws` (AWS Price List Bulk API), `azure` (Azure Retail Prices API) or `gcp` (GCP Cloud Billing Catalog API) |
| `--service NAME` | yes | Service to fetch, as the provider names it (`AmazonEC2`, `Virtual Machines`, `Compute Engine`). Repeat for several |
| `--region REGION` | no | Region to keep. Repeat for several; every region when not given |
| `--out FILE` | yes | Snapshot file to write. It is replaced only once the new file is complete |

GCP needs an API key in the `GCP_PRICING_API_KEY` environment variable.

Output: `wrote FILE: N PROVIDER price rows` on standard output.

| Exit code | When |
|---|---|
| 0 | The snapshot was written |
| 1 | The price list could not be read (the HTTP status or error is printed), the GCP key is missing, nothing matched the services and regions given, or the file could not be written. No file is left behind |
| 2 | Usage error: unknown provider, `--service` or `--out` missing |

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

## `stackweight estimate`

```text
stackweight estimate PATH --prices FILE... [--usage FILE] [--adjustments FILE] [--format table|json] [--out FILE] [--catalog DIRECTORY] [--var-file F]... [--var KEY=VALUE]... [--workspace W] [--extra-var KEY=VALUE]...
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
| `--adjustments FILE` | no | YAML or JSON with `discount_pct`, `commitments`, `range_low`, `range_high` and `display` |
| `--format` | no | `table` (default) or `json`. JSON has sorted keys and is the same, byte for byte, for the same inputs |
| `--out FILE` | no | Write the output to `FILE`; standard output then gets `wrote FILE: total X USD per month` |
| `--catalog DIRECTORY` | no | Use this catalog directory instead of the shipped one. It must pass `catalog validate` |
| `--var-file`, `--var`, `--workspace`, `--extra-var` | no | As for `stackweight parse`. Ignored, with a warning, when `PATH` is a `ParsedStack` file |

The table lists each line item (resource, component, category, quantity with its unit,
monthly cost), then the total, the low and high range, the total in the display currency
when one is set, the coverage counts, every resource or hidden-cost item that is not
priced with its reason, and the snapshot id per provider.

Warnings on standard error: a provider in the stack with no snapshot (its resources are
not priced), and a usage entry whose address is not in the stack.

| Exit code | When |
|---|---|
| 0 | The estimate was written |
| 1 | The stack cannot be read (no Terraform or Ansible files, a rejected zip, a file that is neither a zip nor a `ParsedStack`), a snapshot is damaged or two snapshots are for one provider, the usage or adjustments file is not valid, the catalog has problems, or the output cannot be written |
| 2 | Usage error: `PATH` or a `--prices` file does not exist, `--prices` is missing, or `--format` is not `table` or `json` |

## `stackweight benchmarks validate`

```text
stackweight benchmarks validate [--dir DIRECTORY] [--write-sources FILE]
```

Loads every benchmark entry and checks it: each file matches the entry schema, ids are
unique, every entry cites a source URL and a retrieval date, the unit is the dimension's
unit, and no `user_measured` entry (a project's own run) is in the library.

| Option | Meaning |
|---|---|
| `--dir DIRECTORY` | Check this directory instead of the library shipped with the package |
| `--write-sources FILE` | Also write the Markdown sources page, one row per entry |

Output: `benchmark library is valid: N entries`, and exit code 0. Otherwise one line per
problem on standard error, as `WHERE: MESSAGE`, and exit code 1. The repository's
[benchmark sources page](../benchmarks/SOURCES.md) is written with
`stackweight benchmarks validate --write-sources docs/benchmarks/SOURCES.md`; a test fails
when it is out of date.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| Other non-zero | An error occurred; the message is on standard error |
| 2 | Usage error |
