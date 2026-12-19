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

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| Other non-zero | An error occurred; the message is on standard error |
| 2 | Usage error |
