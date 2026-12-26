"""An open-loop load generator: requests start when they are due, not when others are done.

Clients do not wait for each other in production, so neither do these: gaps are random
(exponential) at the given rate, whatever the server does, and a response time counts from the
moment a request was due. That is what makes queueing visible.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Sample:
    """What one run saw.

    Attributes:
        started: When each finished request was due, in seconds from the start.
        took: How long each took, in milliseconds.
        failed: Requests with an error or no answer in time.
        failed_at: When each of them was due.
        late_ms: How late the generator itself started requests, at the 99th percentile; a run
            with more than a few milliseconds measured the generator, not the server.
        seconds: The length of the run.
        within: Requests that were answered while the run lasted; an overloaded server goes on
            answering after it.
        missed_within: Those of them that found nothing in the cache.
        sent: Every request, those of the warm-up included.
        begun: When the run started, on the clock of :func:`time.perf_counter`.
    """

    started: list[float] = field(default_factory=list)
    took: list[float] = field(default_factory=list)
    failed: int = 0
    failed_at: list[float] = field(default_factory=list)
    late_ms: float = 0.0
    seconds: float = 0.0
    within: int = 0
    missed_within: int = 0
    sent: int = 0
    begun: float = 0.0

    def quantile(self, q: float) -> float:
        """Return a percentile of the response time in milliseconds."""
        times = sorted(self.took)
        return times[min(len(times) - 1, int(q * len(times)))] if times else float("nan")

    @property
    def mean(self) -> float:
        """The average response time in milliseconds."""
        return sum(self.took) / len(self.took) if self.took else float("nan")

    @property
    def per_s(self) -> float:
        """Requests finished per second."""
        return self.within / self.seconds if self.seconds else 0.0

    @property
    def offered(self) -> float:
        """Requests sent per second; by chance a little more or less than was asked for."""
        return (len(self.took) + self.failed) / self.seconds if self.seconds else 0.0


class _Client:
    def __init__(self, host: str, port: int, path: str, *, fresh: bool, name: str) -> None:
        self.host, self.port, self.fresh = host, port, fresh
        self.request = f"GET {path} HTTP/1.1\r\nHost: {name}\r\n\r\n".encode()
        self.idle: deque[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = deque()

    async def get(self) -> bytes:
        """Send the request and return the answer."""
        if self.idle:
            reader, writer = self.idle.pop()
        else:
            reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(self.request)
            head = await reader.readuntil(b"\r\n\r\n")
            if b" 200 " not in head.split(b"\r\n", 1)[0]:
                msg = "not a 200"
                raise ConnectionError(msg)
            length = int(head.lower().split(b"content-length:", 1)[1].split(b"\r\n", 1)[0])
            answer = await reader.readexactly(length)
        except BaseException:
            writer.close()
            raise
        if self.fresh:
            writer.close()
        else:
            self.idle.append((reader, writer))
        return answer

    def close(self) -> None:
        for _, writer in self.idle:
            writer.close()


def due_times(
    seed: int, rate: Callable[[float], float], most: float, seconds: float
) -> list[float]:
    """Return when requests are due at ``rate(t)`` a second, at most ``most``.

    The same seed gives the same moments, so that a simulator can be given those of a run.
    """
    rng, due, out = random.Random(seed), 0.0, []  # noqa: S311  # nosec B311
    while due < seconds:
        due += rng.expovariate(most)
        if rng.random() * most <= rate(due):
            out.append(due)
    return out


async def run(
    host: str,
    port: int,
    path: str,
    rate: Callable[[float], float],
    most: float,
    seconds: float,
    *,
    skip: float = 1.0,
    timeout: float = 30.0,
    seed: int = 1,
    fresh: bool = False,
    name: str = "test",
) -> Sample:
    """Send requests at ``rate(t)`` a second and return what happened after ``skip`` seconds.

    With ``fresh`` every request has a connection of its own. A Kubernetes Service picks a pod for
    a connection, not for a request, so clients that keep theirs stay with their pods. ``name`` is
    the host name that is asked for.
    """
    moments, sample = due_times(seed, rate, most, seconds), Sample()
    client = _Client(host, port, path, fresh=fresh, name=name)
    late: list[float] = []
    tasks: set[asyncio.Task[None]] = set()
    begin = sample.begun = time.perf_counter()

    async def one(due: float) -> None:
        try:
            async with asyncio.timeout(timeout):
                answer = await client.get()
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            if due >= skip:
                sample.failed += 1
                sample.failed_at.append(due)
            return
        now = time.perf_counter() - begin
        if skip <= now <= seconds:
            sample.within += 1
            sample.missed_within += answer == b"missed"
        if due >= skip:
            sample.started.append(due)
            sample.took.append((now - due) * 1000)

    for due in moments:
        wait = due - (time.perf_counter() - begin)
        if wait > 0:
            await asyncio.sleep(wait)
        late.append((time.perf_counter() - begin - due) * 1000)
        sample.sent += 1
        task = asyncio.create_task(one(due))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    if tasks:
        await asyncio.wait(tasks)
    client.close()
    late.sort()
    sample.late_ms = late[int(0.99 * len(late))] if late else 0.0
    sample.seconds = seconds - skip
    return sample
