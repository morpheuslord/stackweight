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
