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
| `stackweight parse` | Not available yet; exits with code 2 and says so |

Parsing works from Python until the `parse` command is wired up. See
[Parse a Terraform stack](terraform.md).
