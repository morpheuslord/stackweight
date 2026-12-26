"""Whose turn it is to have a scenario evaluated.

The editor evaluates while somebody types. An edit makes the evaluation before it pointless: the
browser hangs up on it, but a process that has begun one can't be stopped. So that one person at a
large stack never keeps everybody else waiting, a caller gets at most so many processes at once, and
what still waits for its turn when its caller has gone is never begun.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Final

__all__ = ["CallerGone", "Turns"]

_LOOKS_S: Final = 0.5
"""Seconds between two looks at whether a caller who waits is still there."""


class CallerGone(Exception):
    """The caller hung up before it was their turn."""


class Turns:
    """Counts what each caller has running.

    Args:
        workers: How many evaluations run at once in all. One is always left to the others.
    """

    def __init__(self, workers: int) -> None:
        """Start with nobody."""
        self.each = max(workers - 1, 1)
        self._callers: dict[str, tuple[asyncio.Semaphore, int]] = {}

    @asynccontextmanager
    async def turn(
        self, caller: str, gone: Callable[[], Awaitable[bool]] | None = None
    ) -> AsyncIterator[None]:
        """Wait for a turn of ``caller`` and keep it for as long as the context lasts.

        Args:
            caller: Who asks.
            gone: Whether they have hung up; asked again and again while they wait.

        Raises:
            CallerGone: They had, before anything was begun.
        """
        places, known = self._callers.get(caller, (asyncio.Semaphore(self.each), 0))
        self._callers[caller] = (places, known + 1)
        try:
            await _wait(places, gone)
            try:
                yield
            finally:
                places.release()
        finally:
            _, known = self._callers[caller]
            if known > 1:
                self._callers[caller] = (places, known - 1)
            else:
                del self._callers[caller]


async def _wait(places: asyncio.Semaphore, gone: Callable[[], Awaitable[bool]] | None) -> None:
    while True:
        try:
            async with asyncio.timeout(_LOOKS_S if gone is not None else None):
                await places.acquire()
        except TimeoutError:
            if gone is not None and await gone():
                raise CallerGone from None
            continue
        if gone is not None and await gone():
            places.release()
            raise CallerGone
        return
