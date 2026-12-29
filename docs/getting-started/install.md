# Install and try it

Stackweight is a command line, and a web app on top of the same engine. This page installs the command
line and tries it on a sample stack, which takes a few minutes and works offline. For the web app, see
[Docker Compose](../deploy/homelab.md).

## Install it

### With Homebrew, on a Mac

```sh
brew install morpheuslord/stackweight-tap/stackweight
stackweight --version
```

It works on Apple silicon and on Intel, needs no Python and sets up [tab completion](agent.md#tab-completion).
Give the whole name, as above, the first time: Homebrew trusts a formula from outside its own list only when
you name it in full. After that, `brew upgrade stackweight` upgrades it and `brew uninstall stackweight` removes it.

This works from the first release after 1.0.2. With 1.0.2 and older, use `pip` on a Mac too.

### With pip

You need Python 3.12 or newer.

```sh
pip install stackweight
stackweight --version
```

With [uv](https://docs.astral.sh/uv/), `uv tool install stackweight` keeps it apart from your other
Python packages. To upgrade, use `pip install --upgrade stackweight` or `uv tool upgrade stackweight`.

There is also [one file per platform](agent.md#get-the-command) that needs no Python.

`stackweight load`, `stackweight compare` and the formats other than Terraform and Ansible need 1.0.2
or newer. To use what is on the `main` branch before it is released, run it from a clone.

### From a clone

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
uv run stackweight --version
```

The guides on this site are written for a clone, because their examples are in the repository. With an
installed package, leave out `uv run` and give the path of your own files.

## Try it

The repository holds the code of a small shop: a load balancer, API servers in an Auto Scaling group, a
queue with a worker, and a database. It comes with made-up prices and a file that says what the users
do. From the clone:

```sh
FIXTURES=packages/core/tests/fixtures
uv run stackweight prices import $FIXTURES/pricing/snapshots/aws_realistic.rows.jsonl \
  --out shop-prices.jsonl.gz --source "made-up prices"
```

Then send the shop five times its usual load, for 40 minutes:

```sh
uv run stackweight load $FIXTURES/stacks/terraform/aws_autoscaled \
  --prices shop-prices.jsonl.gz --definitions $FIXTURES/definitions/aws_autoscaled.yaml \
  --profile spike:to=5,rise=2m,hold=40m
```

The output has the response times, every limit in the order in which they fill up, and what happens
during the spike. These lines are from the middle and the end of it:

```text
Requests: 983,500, 21,146 failed (2.2%)
Breaks first: aws_autoscaling_group.api: CPU is over capacity from 00:31 for 5.6 min, needing 204% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 3.5 min later and a new instance needs another 2 min to serve.
...
What holds together, 283.96 USD more per month:
  1. aws_instance.worker[0]: run 2 instances instead of 1, 62.78 USD more per month
  2. aws_autoscaling_group.api: keep at least 5 instances ready before the rise (a scheduled action), 221.18 USD more per month
...
Without a profile: 1111.66 USD per month
```

The warning that the mail provider has no price is part of the example: what has no known price is said
to be unknown and not counted as zero.

[Evaluate load and bottlenecks](load.md) explains every part of the output.

## Use it on your own stack

1. **Check that it reads your code.** `stackweight parse ./infra --out stack.json` needs neither prices
   nor a load. It lists what it could not know, such as variables without a value. Each format has a guide:
   [Terraform](terraform.md), [Ansible](ansible.md), [CloudFormation and SAM](cloudformation.md),
   [CDK](cdk.md), [Azure ARM](azure-arm.md), [Bicep](bicep.md) and [Kubernetes](kubernetes.md).
2. **Fetch prices** for the services and the region you use. See
   [Estimate monthly cost](estimate.md).
3. **Say what your users do** in a load definition. [Evaluate load and bottlenecks](load.md) starts with
   a short one, and [Load definitions](../definitions.md) lists everything it can say. Or let
   [`stackweight define`](define.md) ask you and write it.
4. **Keep every version.** `stackweight init`, then `scan` and `push`, as in git. It needs no server.
   See [Scan from your terminal](agent.md).

## The commands

| Command | What it does |
| --- | --- |
| `stackweight parse` | Reads a directory or a zip in any format, or several, into one `ParsedStack` file |
| `stackweight estimate` | Prices a stack for a month |
| `stackweight evaluate` | Prices a stack for the load you describe and lists what is full first |
| `stackweight load` | Response times, limits, and what a day, a spike or your own traffic does to a stack |
| `stackweight compare` | What changed between two versions, what each edit costs and what the system then holds |
| `stackweight access` | Who can reach each resource, and what each role may do |
| `stackweight prices` | Fetches, imports and checks price files |
| `stackweight schema` | Writes the JSON Schemas of the `ParsedStack` and the load definition file |
| `stackweight catalog`, `stackweight benchmarks` | Check the cost catalog and the capacity library, and read in what you measured yourself |
| `stackweight scan`, `push`, `status`, `log`, `diff`, `show`, `blame` | Read the whole project, keep versions of it and say what changed: [like git](agent.md) |
| `stackweight branch`, `switch`, `merge`, `tag`, `live`, `undo`, `restore` | Try something apart, put it together, mark what runs, go back |
| `stackweight define` | [Asks what the code can't tell](define.md) and writes the load file |
| `stackweight login`, `logout`, `whoami`, `remote`, `clone`, `pull`, `fetch` | [Sign in](sign-in.md) and work with a server and a team |
| `stackweight init`, `config`, `project`, `completion` | Set up a folder, its settings and your shell |

The [command-line reference](../reference/cli.md) has every option.
