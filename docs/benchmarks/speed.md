# Speed with many people

How Stackweight holds up when a team uses it: 307 projects, 30,000 scans, and up to 50 people opening pages at the
same time. For the time that one command or one request takes, see [Performance](../reference/performance.md).

## In short

- **10 people at once, on the settings a new installation has:** half of the pages take
  0.04 to 0.6 seconds, and 95% are there within 0.9.
- **25 people:** half of the pages take under 0.6 seconds, and 95% under 1.4 seconds. With 1.1.0.dev1 it was
  3.5 seconds, because the list of projects took nearly all of the server's time.
- **50 people:** set `API_WORKERS=2`. Half of the pages are then there in about a second, and it takes about 600 MB
  more memory. With one process they take 2 seconds.
- Nothing failed in any round, and a new scan had its price in about 2 seconds while 25 people were working.

These people are busier than real ones: each opens a new page every 2 to 8 seconds without a break.

## Before and now

Milliseconds until the last answer of a page is there: half of the pages are faster than the first figure, 95% faster than
the second. **Before** is 1.1.0.dev1 (`22edf2cd`), **now** is the version after it, both on 30 December 2026.

| Page | 10 people, before | 10 people, now | 25 people, before | 25 people, now |
| --- | ---: | ---: | ---: | ---: |
| The list of projects | 784 / 1,241 | 297 / 427 | 2,815 / 3,835 | 333 / 1,026 |
| A project | 868 / 946 | 246 / 453 | 3,471 / 4,816 | 474 / 1,054 |
| A scan: diagram, access and estimate | 876 / 1,195 | 553 / 827 | 3,471 / 5,648 | 594 / 1,332 |
| Another load in the scan, worked out | 458 / 882 | 184 / 685 | 3,648 / 5,233 | 348 / 1,200 |
| History, the next 50 scans | 87 / 870 | 53 / 370 | 2,667 / 3,705 | 272 / 1,120 |
| Compare two scans | 42 / 438 | 36 / 45 | 2,372 / 3,955 | 50 / 689 |

What changed is how the list of projects is read. It went through every scan of every project to find the newest, and
sent 12 MB of cost lines from the database to the server to add them up there. Now it starts at each project's newest
scan, and the database does the adding. Every page that is opened from a link asks for that list, so all of them were
waiting for it.

## 50 people, and uploads next to them

| Page | 50 people, one API process | 50 people, `API_WORKERS=2` | 25 people, with an upload every 4 seconds |
| --- | ---: | ---: | ---: |
| The list of projects | 1,308 / 3,225 | 932 / 1,476 | 734 / 1,125 |
| A project | 2,064 / 3,062 | 765 / 2,427 | 709 / 1,611 |
| A scan: diagram, access and estimate | 2,023 / 3,827 | 1,096 / 2,550 | 1,138 / 1,991 |
| Another load in the scan, worked out | 1,940 / 3,197 | 806 / 2,659 | 701 / 1,815 |
| History, the next 50 scans | 2,135 / 3,331 | 397 / 1,954 | 738 / 1,584 |
| Compare two scans | 977 / 2,408 | 284 / 1,278 | 73 / 404 |
| An upload, until the scan has its price | | | 2,228 / 5,839 |

With one API process and 50 people that process is the limit: it uses a whole processor core. The container took 660 MB with
one process and 1.25 GB with two, PostgreSQL about 500 MB, and the worker 365 MB.

**A backup** of this database, with the command from
[Backups and upgrades](../deploy/backups-and-upgrades.md), took 2 minutes and 43 seconds and 1 GB. People can go on
working meanwhile.

## How it was measured

- **The machine:** a virtual machine with four cores of an Intel Xeon at 2.80 GHz and 16 GB of memory. The
  [Docker Compose setup](../deploy/homelab.md) ran on it with its default settings, and so did the program that plays
  the people, so on a machine that only serves the times are a little better.
- **The data:** every scan is a copy of the [realistic example](../getting-started/realistic-example.md) with 43 resources,
  its load and its estimate, in 307 projects of which 300 have 100 scans each. That is a database of 3.3 GB, with the
  729,019 AWS prices of two regions.
- **The people:** each picks a page at random, more often the pages that people open more often, waits for it, reads for 2
  to 8 seconds and goes on. A page asks for everything it needs at the same time, as the browser does when it is opened
  from a link. "Another load" is a load that nobody asked for before, so the engine works it out and nothing is
  remembered from earlier.
- **The rounds:** 35 to 45 seconds each, through Caddy and TLS. The first evaluation of each process is left out: it
  reads the catalog and the prices and takes 4 to 5 seconds, once after a start.

**What this does not say.** The rounds are short, so a page that few people opened, such as a comparison, has only 3 to 35
measurements, and its figures would move in another round. Drawing the page in the browser comes on top. All the
people used one account. Projects with much larger stacks take longer:
[Performance](../reference/performance.md#the-server) has 5,000 resources in one scan.

## Repeat it

On a test server, never on one that you use: the copies stay in its database.

```sh
STACKWEIGHT_PASSWORD=... uv run python tools/measure_people.py https://localhost \
  --email you@example.com --org my-org --project shop \
  --fill 300 100 --database postgresql://user:password@host/stackweight \
  --people 10 25 50 --seconds 45
```

`shop` is a project whose newest scan has a price. `--upload stack.zip --upload-every 4` sends scans next to the people,
and `--insecure` takes a certificate that Caddy made by itself.
