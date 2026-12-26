"""The small application that is measured: CPU work, a query, a cache read.

It runs in a container with a fixed share of the CPU, so its limits are known. Every endpoint
does what its action in ``definitions.yaml`` says:

- ``/cpu`` burns ``CPU_MS`` of CPU time in the event loop, one request after the other;
- ``/query`` runs a query that keeps PostgreSQL's CPU busy;
- ``/slow`` runs a query that only waits, so the connection pool is what runs out;
- ``/page`` burns a little CPU, reads the cache and runs the query;
- ``/cached`` asks the cache for one of many keys, some far more popular than others, and runs
  the query and stores the answer when it is not there;
- ``/job`` puts a job on a queue and answers when a worker (``worker.py``) has done it;
- ``/stats`` says how often the cache was asked and had nothing.

Without ``DB`` only ``/cpu`` works, and nothing but this container is needed.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import itertools
import os
import random
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
import redis.asyncio as redis
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

CPU_MS = float(os.environ.get("CPU_MS", "5"))
POOL = int(os.environ.get("POOL", "10"))
ROWS = int(os.environ.get("ROWS", "3000"))
SLOW_MS = float(os.environ.get("SLOW_MS", "20"))
KEYS = int(os.environ.get("KEYS", "0"))
VALUE = b"x" * 2048
MISSED = "missed"
"""What a request answers for which the cache had nothing."""
SPREAD = 0.5
"""Standard deviation of the work over its average; the definition file says the same."""
QUERY = "SELECT max(md5(i::text)) FROM generate_series(1, $1::int) i"


_POPULAR = list(itertools.accumulate(k**-0.8 for k in range(1, KEYS + 1)))
"""Keys by popularity, after Zipf's law, as web requests are."""


def some_key() -> str:
    """Return the key a request asks the cache for."""
    point = random.random() * _POPULAR[-1]  # noqa: S311  # nosec B311
    return f"key:{bisect.bisect_left(_POPULAR, point)}"


async def fill(cache: redis.Redis) -> None:
    """Ask for so many keys that the cache holds what it holds after a day of use."""
    for _ in range(3 * KEYS):
        key = some_key()
        if await cache.get(key) is None:
            await cache.set(key, VALUE)


def varied(average: float) -> float:
    """Return an amount of work around ``average``: real requests are not all the same."""
    shape = 1 / SPREAD**2
    return random.gammavariate(shape, average / shape)


def burn(milliseconds: float) -> None:
    """Use CPU time."""
    until = time.thread_time() + varied(milliseconds) / 1000
    while time.thread_time() < until:
        sum(range(200))


@asynccontextmanager
async def lifespan(server: Starlette) -> AsyncIterator[None]:
    """Open the connection pools; an instance that only does CPU work has none."""
    if "DB" not in os.environ:
        yield
        return
    server.state.db = await asyncpg.create_pool(os.environ["DB"], min_size=POOL, max_size=POOL)
    server.state.cache = redis.from_url(os.environ["CACHE"])
    await server.state.cache.set("greeting", "hello")
    await fill(server.state.cache)
    server.state.asked = server.state.missed = 0
    server.state.jobs = {}
    listening = asyncio.create_task(listen(server))
    yield
    listening.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await listening
    await server.state.db.close()


async def listen(server: Starlette) -> None:
    """Pass the workers' results on to the requests that wait for them."""
    results = redis.from_url(os.environ["CACHE"])
    while True:
        # Less than the 5 seconds after which the client gives a silent connection up.
        done = await results.blpop(["results"], timeout=1)
        if done is not None and (waiting := server.state.jobs.pop(done[1], None)) is not None:
            waiting.set_result(None)


async def cpu(_: Request) -> PlainTextResponse:
    """Burn CPU time."""
    burn(CPU_MS)
    return PlainTextResponse("ok")


async def query(request: Request) -> PlainTextResponse:
    """Keep the database busy."""
    rows = max(1, round(varied(ROWS)))
    await request.app.state.db.fetchval(QUERY, rows)
    return PlainTextResponse("ok")


async def slow(request: Request) -> PlainTextResponse:
    """Hold a connection without using a CPU."""
    await request.app.state.db.execute("SELECT pg_sleep($1)", SLOW_MS / 1000)
    return PlainTextResponse("ok")


async def page(request: Request) -> PlainTextResponse:
    """Do a bit of everything."""
    burn(CPU_MS)
    await request.app.state.cache.get("greeting")
    rows = max(1, round(varied(ROWS)))
    await request.app.state.db.fetchval(QUERY, rows)
    return PlainTextResponse("ok")


async def cached(request: Request) -> PlainTextResponse:
    """Ask the cache first, and say when the answer was not there."""
    state = request.app.state
    burn(CPU_MS)
    key = some_key()
    state.asked += 1
    if await state.cache.get(key) is not None:
        return PlainTextResponse("ok")
    state.missed += 1
    await state.db.fetchval(QUERY, max(1, round(varied(ROWS))))
    await state.cache.set(key, VALUE)
    return PlainTextResponse(MISSED)


async def job(request: Request) -> PlainTextResponse:
    """Hand work to a worker and wait for it."""
    state = request.app.state
    name = f"{time.time_ns()}-{secrets.token_hex(4)}".encode()
    state.jobs[name] = waiting = asyncio.get_running_loop().create_future()
    await state.cache.rpush("jobs", name)
    await waiting
    return PlainTextResponse("ok")


async def stats(request: Request) -> PlainTextResponse:
    """Say how often the cache was asked, and how often in vain."""
    return PlainTextResponse(f"{request.app.state.asked} {request.app.state.missed}")


app = Starlette(
    routes=[
        Route("/cpu", cpu),
        Route("/query", query),
        Route("/slow", slow),
        Route("/page", page),
        Route("/cached", cached),
        Route("/job", job),
        Route("/stats", stats),
    ],
    lifespan=lifespan,
)
