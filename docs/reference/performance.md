# Performance

How long Stackweight takes, how to measure it on your machine, and what makes a scan slow. If a command
takes too long for you, start with [What makes a scan slow](#what-makes-a-scan-slow).

All times are processor time: what the work costs, not how long it waits for other programs. They
were measured on 25 December 2026 on a virtual machine with four cores of an Intel Xeon at
2.10 GHz, Python 3.13 and PostgreSQL 16, while other work was running. A current laptop or desktop
processor is faster. "Before" is the last version without the speed work of 1.0.2 (commit
`39109c6`).

## The command line and the engine

| What | Before | Now |
| --- | ---: | ---: |
| Start the command line (`stackweight --help`) | 0.77 s | 0.14 s |
| Load the catalog, once per process | 1.6 s | 0.43 s |
| 500 resources, evaluate | 0.30 s | 0.11 s |
| 500 resources, evaluate with the 20-point sweep | 1.45 s | 0.28 s |
| 500 resources, evaluate with a 24 hour load profile | 0.81 s | 0.35 s |
| 5,000 resources, evaluate | 3.96 s | 0.85 s |
| 5,000 resources, evaluate with the 20-point sweep | 8.2 s | 1.68 s |
| Read 5,000 Terraform resources | 8.2 s | 5.93 s |
| The realistic test stack, 43 resources, with every AWS price of `ap-south-1`, evaluate | 2.5 s | 0.12 s |
| The same with the sweep | 25.5 s | 0.46 s |

A price snapshot is read once per run of the command line:

| Snapshot | Rows | Before | Now |
| --- | ---: | ---: | ---: |
| AWS, the eight services of the realistic test stack in `ap-south-1` | 303,086 | 934 MB | 236 MB |
| The same, with made-up Azure and Google Cloud lists | 483,086 | 1,282 MB | 314 MB |

Reading takes about 20 seconds for a million rows, most of it to check every row. For a small stack that is
nearly all of the time a command takes: about 7 of the 10 seconds of `stackweight load` with the 400,000 rows of
[the first example of the load guide](../getting-started/load.md#your-own-stack). The Azure and
Google Cloud lists were made up for this test, with rows shaped like the real ones.

The results are the same as before to the last digit: 150 stored results were compared, and
the tests check that anything kept for later gives the answer that working it out again gives.

## The server

[Speed with many people](../benchmarks/speed.md) has the times with 300 projects and up to 50 people at once.

One project with 3,000 scans, each evaluated three times, a scan of 5,000 resources, and the
303,086 AWS prices above. Times are from the request to the answer. The engine was already the
faster one when "Before" was measured, so these lines show the server's own part.

| Request | Before | Now | Queries | Size | Compressed |
| --- | ---: | ---: | ---: | ---: | ---: |
| List the scans of the project | 10.3 s | 0.17 s | 7 | 2.4 MiB | 117 KiB |
| List the projects | 15.4 s | 0.09 s | 7 | 5 KiB | 1 KiB |
| Diagram, 5,000 resources | 1.56 s | 0.79 s | 11 | 10.8 MiB | 307 KiB |
| Access map, 5,000 resources | 0.67 s | 0.46 s | 10 | 467 KiB | 14 KiB |
| Stored evaluation, 5,000 resources | 0.29 s | 0.26 s | 9 | 8.2 MiB | 167 KiB |
| Compare two scenarios, 5,000 resources | 0.98 s | 0.93 s | 25 | 1 KiB | 1 KiB |
| Diagram, 43 resources | 41 ms | 24 ms | 11 | 86 KiB | 6 KiB |
| Stored evaluation, 43 resources | 24 ms | 22 ms | 9 | 207 KiB | 24 KiB |
| Price library | 8 ms | 7 ms | 3 | 3 KiB | 1 KiB |
| Prices that hold a word, all of EC2 in a region | over 5 s, stopped | 2.1 s | 4 | 108 KiB | 5 KiB |

The number of queries does not grow with the number of rows. Caddy, which every
[deployment](../deploy/homelab.md) has in front of the API, compresses the answers. Behind
another proxy, switch on its compression for `application/json`.

Each process of the API's evaluation pool and of the worker takes about 150 MB before its first
evaluation. Prices stay in PostgreSQL: a process keeps at most 20,000 of the rows it read.

## Measure it yourself

From a clone of the repository:

```sh
uv run python tools/measure_speed.py
```

```text
| What | Processor time |
|---|---|
| Start the command line (`stackweight --help`) | 0.14 s |
| Load the catalog, once per process | 0.43 s |
| 500 resources, evaluate | 0.11 s |
| 500 resources, evaluate with the 20-point sweep | 0.28 s |
| 500 resources, evaluate with a 24 hour load profile | 0.35 s |
| 5,000 resources, evaluate | 0.85 s |
| 5,000 resources, evaluate with the 20-point sweep | 1.68 s |
| 5,000 resources, evaluate with a 24 hour load profile | 1.69 s |
| Read 5,004 Terraform resources | 5.93 s |
```

Give it price snapshots (from [`stackweight prices fetch`](../getting-started/estimate.md#fetch-public-list-prices))
to measure loading them too, one file per provider:

```sh
uv run python tools/measure_speed.py aws.jsonl.gz azure.jsonl.gz
```

The server's figures need Docker. The script starts PostgreSQL and Redis in containers of its own,
fills them, prints a table like the one above and removes them. It takes about four minutes with a
snapshot of 300,000 rows:

```sh
uv run python tools/measure_server_speed.py --scans 3000 aws.jsonl.gz
```

The time budgets are tests. Each is about 1.6 times what the machine above takes, so a change that
makes something much slower fails the build:

```sh
uv run pytest packages/core/tests -m perf
```

On a busy machine a budget can fail by a little. Run that test again by itself.

## What makes a scan slow

- **The load sweep.** It works the stack out at 20 loads. It costs one to three more evaluations.
  `stackweight evaluate` computes it only with `--sweep`; the server does so in the background.
- **Resources that differ.** Resources of the same type, place and settings are priced once and
  shared. 5,000 machines from a few modules are quick; 5,000 different ones are not.
- **Many flows.** Every pair of resources that exchange data is checked against the rules for
  transfer charges. A relation from 100 machines to 100 others is 10,000 pairs.
- **A long load profile.** A day is played in steps of a minute and a week in longer ones. Groups
  that scale and queues that fill change at every step and cost the most. A longer `step` in the
  [load profile](../definitions.md#load-profile) makes it quicker and coarser.
- **Large price snapshots, on the command line.** All of a snapshot is read and checked at
  every run. Fetch only the services and regions the stack uses:
  `stackweight prices fetch aws --service AmazonEC2 --region eu-west-1 --out aws.jsonl.gz`.
- **Large Terraform code.** Reading the files takes longer than pricing them. Resources made with
  `count`, `for_each` or modules are cheaper than the same number written out. To run several commands on the
  same code, read it once with `stackweight parse ./infra --out stack.json` and give them `stack.json`.
- **The first evaluation of a process.** It loads the catalog and compiles its expressions, and on
  the server it reads its prices from the database. The next ones do not.
