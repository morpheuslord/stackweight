# Install and try it

Stackweight is not on PyPI yet. Run it from a clone of the repository.

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- For the web app: Node.js 22 and pnpm 10

## Set up

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
uv run stackweight --version
```

## Commands available today

| Command | What it does |
|---|---|
| `stackweight --version` | Prints the version |
| `stackweight schema export PATH` | Writes the `ParsedStack` JSON Schema to `PATH` |
| `stackweight parse PATH --out FILE` | Parses a Terraform, Ansible or mixed stack (a directory or a zip) into `ParsedStack` JSON |

See the [command-line reference](../reference/cli.md#stackweight-parse) for every option, and
[Parse a Terraform stack](terraform.md) for parsing from Python.
