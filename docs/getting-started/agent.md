# Scan from your machine or CI with the agent

The agent parses a stack where it lives and sends only the parsed result to a Stackweight
server. Use it when the source should not leave your machine or your CI runner, or to scan
on every change to the infrastructure code.

## What is sent

The agent runs the same parsers as the server and sends one
[`ParsedStack`](../reference/parsed-stack.md) document, compressed with gzip, to
`POST /api/v1/projects/{project_id}/scans/agent`. The document holds resources, their
resolved attributes, edges, unknowns, warnings and file and line references. Your files stay on
the machine, and passwords, keys and scripts are
[replaced by `***`](../reference/parsed-stack.md#what-is-hidden) before anything is sent.

To see exactly what would be sent, without a server or a key:

```sh
stackweight agent scan ./infra --dry-run --out stack.json
```

## Get the agent

Either install the Python package:

```sh
python -m pip install stackweight
```

or download a standalone executable from the
[GitHub releases](https://github.com/morpheuslord/stackweight/releases). It needs no Python
and runs the same `stackweight` commands:

| Platform | File |
|---|---|
| Linux x86_64 | `stackweight-agent-linux-x86_64` |
| Linux arm64 | `stackweight-agent-linux-aarch64` |
| Windows x86_64 | `stackweight-agent-windows-x86_64.exe` |

Check a download before you run it, as [Verifying releases](../verifying-releases.md#verify-an-agent-executable)
shows. On Linux, make it executable with `chmod +x`.

There is no prebuilt macOS executable for now. On a Mac, install the package with
`pip install stackweight` (Python 3.12 or later) and run `stackweight agent` from it.

!!! note
    No release has been published yet. Until then, run the agent from a clone with
    `uv run stackweight agent ...`, as [Install and try it](install.md) describes.

## Create an agent key

On the project page in the web app, open **Agent setup** and create a key. A key looks like
`swk_<id>_<secret>` and works on that one project only. By default it can only send scans
and cannot read anything. On the project's **Access** page you can also allow **Read
results**, so a CI job can read the project's scans and evaluations (as a viewer can, and
nothing else) and fail a build when cost or load crosses a limit. A key without that scope
gets 403 on every read endpoint. **Manage scans** (`scans.manage`) lets the key rename and
delete the project's scans with `stackweight agent scans rename` and `delete` (see the
[command-line reference](../reference/cli.md#stackweight-agent-scans)). The key is shown once. Keys expire (90 days by default) and
can be revoked on the **Access** page.

## Set up a workstation

```sh
stackweight agent login --url https://sw.example.com --project <project-id> --store-key
stackweight agent status
stackweight agent scan ./infra --var-file prod.tfvars
```

`login` saves the URL and project id in `agent.toml` in your configuration directory
(`~/.config/stackweight` on Linux, `~/Library/Application Support/stackweight` on macOS,
`%APPDATA%\stackweight` on Windows). With `--store-key` it asks for the key without
showing it and saves it in the operating system keyring. The key is never written to the
configuration file.

`status` shows where the key came from (never the key itself) and asks the server which
project the key belongs to and when it expires. `scan` prints the new scan's id; follow its
progress in the web app, or add `--wait` to follow it here: on a terminal the agent shows
the server's step and time left on one line (`Load sweep: point 7 of 20, 35%, about 10 s
left`) until the estimate is ready. `--wait` needs a key with the `results.read` scope; a
failed scan ends with exit code 4.

## Run in CI

In CI, give the agent everything through environment variables and keep the key in the CI
system's secret store. Nothing needs to be saved with `login`.

| Variable | Meaning |
|---|---|
| `STACKWEIGHT_AGENT_URL` | Server URL |
| `STACKWEIGHT_AGENT_PROJECT` | Project id |
| `STACKWEIGHT_AGENT_KEY` | The agent key |
| `STACKWEIGHT_AGENT_KEY_FILE` | A file that holds the key, instead of `STACKWEIGHT_AGENT_KEY` |
| `STACKWEIGHT_AGENT_CA_BUNDLE` | PEM file of certificate authorities, for a server with a private CA |

### GitHub Actions

Save the key as a repository or environment secret named `STACKWEIGHT_AGENT_KEY`.

```yaml
name: Stackweight scan

on:
  push:
    branches: [main]
    paths: ["infra/**"]

permissions:
  contents: read

jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - run: python -m pip install "stackweight==<version>"
      - name: Scan the stack
        env:
          STACKWEIGHT_AGENT_URL: https://sw.example.com
          STACKWEIGHT_AGENT_PROJECT: <project-id>
          STACKWEIGHT_AGENT_KEY: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
        run: stackweight agent scan infra --var-file infra/prod.tfvars
```

Do not run this workflow on `pull_request_target` or for pull requests from forks: the key
would be available to code you have not reviewed.

### GitLab CI/CD

Add a CI/CD variable named `STACKWEIGHT_AGENT_KEY`, masked and protected, so only protected
branches can read it. Or add it as a variable of type **File** named
`STACKWEIGHT_AGENT_KEY_FILE`; GitLab then writes the key to a file and the variable holds
its path.

```yaml
stackweight-scan:
  image: python:3.13-slim
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
      changes:
        - infra/**/*
  variables:
    STACKWEIGHT_AGENT_URL: https://sw.example.com
    STACKWEIGHT_AGENT_PROJECT: <project-id>
  script:
    - python -m pip install "stackweight==<version>"
    - stackweight agent scan infra --var-file infra/prod.tfvars
```

## Connection rules

- The server URL must use HTTPS. `--allow-http` permits plain HTTP only for a server on
  `localhost`, `127.0.0.0/8` or `::1`, for local testing.
- Certificates are checked against the system's trusted authorities, or against the file
  given with `--ca-bundle` or `STACKWEIGHT_AGENT_CA_BUNDLE`. Proxy settings
  (`HTTPS_PROXY`, `NO_PROXY`) from the environment are used.
- Requests time out (10 seconds to connect, 60 seconds to read). Connection failures and
  the answers 429, 502, 503 and 504 are retried up to 3 times, waiting 1, 2 and 4 seconds or
  the server's `Retry-After` when it is 60 seconds or less. Other errors are not retried.
- A submission that may have reached the server is not sent again, so a slow answer cannot
  create two scans.
- Redirects are not followed, so the key is never sent to another address.
- Every request carries the User-Agent `stackweight/<version>` and nothing else about the
  machine.

## Exit codes

| Code | When |
|---|---|
| 0 | Done |
| 1 | The stack cannot be read, or `--out` cannot be written |
| 2 | Usage or configuration error: no URL, project or key, a key in the wrong format, or a URL that is not allowed |
| 3 | The server could not be reached or refused the request; the reason is printed |
