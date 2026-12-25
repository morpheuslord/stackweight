# Install and try it

Stackweight is not on PyPI yet. Run it from a clone of the repository.

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- For the web app: Node.js 24 and pnpm 10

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
| `stackweight schema export-definitions PATH` | Writes the definition file JSON Schema to `PATH` |
| `stackweight parse PATH --out FILE` | Parses a Terraform, Ansible, CloudFormation, SAM, CDK, ARM, Bicep, Kubernetes, Kustomize, Helm or mixed stack (a directory or a zip) into `ParsedStack` JSON |
| `stackweight prices fetch`, `import`, `verify` | Builds and checks price snapshot files |
| `stackweight estimate PATH --prices FILE` | Estimates a stack's monthly cost from price snapshots |
| `stackweight catalog validate`, `coverage` | Checks the cost catalog and reports what it covers |
| `stackweight agent login`, `scan`, `status` | Parses a stack here and sends only the result to a server ([agent guide](agent.md)) |

See the [command-line reference](../reference/cli.md) for every option.
The guides for [Terraform](terraform.md), [Ansible](ansible.md),
[CloudFormation and SAM](cloudformation.md), [CDK](cdk.md), [Azure ARM](azure-arm.md) and
[Bicep](bicep.md) say how to prepare each kind of stack, and
[Estimate monthly cost](estimate.md) covers pricing a stack.
