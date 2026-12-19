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

Not available in this version. It prints `parse is not available in this version` on
standard error and exits with code 2. Parsing is available from Python; see the
[Python API](python-api.md).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| Other non-zero | An error occurred; the message is on standard error |
| 2 | Usage error, or a command that is not available in this version |
