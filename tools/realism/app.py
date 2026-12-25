"""The small application that is measured: CPU work, a query, a cache read.

It runs in a container with a fixed share of the CPU, so its limits are known. Every endpoint
does what its action in ``definitions.yaml`` says:

- ``/cpu`` burns ``CPU_MS`` of CPU time in the event loop, one request after the other;
- ``/query`` runs a query that keeps PostgreSQL's CPU busy;
- ``/slow`` runs a query that only waits, so the connection pool is what runs out;
- ``/page`` burns a little CPU, reads the cache and runs the query.
"""

from __future__ import annotations

import os
import random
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
SPREAD = 0.5
"""Standard deviation of the work over its average; the definition file says the same."""
QUERY = "SELECT max(md5(i::text)) FROM generate_series(1, $1::int) i"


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
    """Open the connection pools."""
    server.state.db = await asyncpg.create_pool(os.environ["DB"], min_size=POOL, max_size=POOL)
    server.state.cache = redis.from_url(os.environ["CACHE"])
    await server.state.cache.set("greeting", "hello")
    yield
    await server.state.db.close()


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


app = Starlette(
    routes=[Route("/cpu", cpu), Route("/query", query), Route("/slow", slow), Route("/page", page)],
    lifespan=lifespan,
)
