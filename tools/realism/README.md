# Measuring a real system

This runs a small real application under CPU limits, measures it, describes the same system to
Stackweight and compares the two. The numbers on the
[accuracy page](../../docs/reference/accuracy.md#load) come from here. It is not part of the tests
or of CI: it needs Docker, a few minutes and a machine that is not too busy.

## What runs

- `app.py`: an API on Starlette and uvicorn with four endpoints: CPU work, a heavy query, a slow
  query that only waits, and a page that does a bit of everything.
- PostgreSQL (`postgres:16-alpine`) and Redis (`redis:8-alpine`), the images the tests use. The API
  runs in `python:3.13-slim` with this repository's own environment mounted read-only, so the
  package versions are those of `uv.lock`.
- `loadgen.py`: an open-loop load generator. Requests start at random moments at the given rate,
  whatever the server does, and their time counts from the moment they were due.

Each container has a CPU limit (`--cpus`) and a core of its own. It needs four cores and Linux,
because it calls the API on its container address.

## Run it

```sh
cd tools/realism
uv run python run.py --json results.json
```

| Option | Meaning |
| --- | --- |
| `--seconds 10` | Length of one run |
| `--repeats 3` | Runs per figure; the median counts |
| `--only page` | Only the cases whose endpoint has this name |
| `--shares 0.5 0.8` | The loads to play, as a share of the predicted capacity |
| `--json FILE` | Also write everything that was measured |

The default takes about 20 minutes. It prints three tables in Markdown: where each system is full,
its response times on the way there, and what a burst of ten seconds does.

## How it compares

1. A run at 30 requests a second measures what one request costs: the CPU time of each container
   from its control group, less what it uses with nothing to do, and the rest of the response
   time.
2. Those three figures, the CPU limits and the pool size go into a definition file, as anyone
   would write it (`definition()` in `run.py`). Nothing else about the system is given.
3. Stackweight predicts the first limit, the requests a second at which it is full, the response
   times at each load and what the burst does.
4. The same loads are played against the containers. A short run sends a few percent more or less
   than it was asked to, so response times are predicted for what was sent.

`generator_late` in the JSON is how late the generator started its requests at the 99th
percentile. When it is more than a few milliseconds, the machine was too busy to measure on.

Containers and networks are named `swr-` and a random part, and are removed at the end.
