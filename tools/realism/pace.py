"""How fast the machines of a system are, moment by moment.

A virtual machine does the same work in 14 ms now and in 22 ms ten seconds later. A database that
is 87% full on average is then too slow for its load some of the time, and its answers take far
longer than at a steady 87%. So the speed is measured while a load is played, and the prediction
is asked for with those speeds.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Self

__all__ = ["Pace", "Sampler", "paces"]

EVERY_S: Final = 1.0
"""How often the CPU time is read."""
WINDOW_S: Final = 10.0
"""The shortest time for which a speed is worked out; a shorter one has too few requests."""
MOST: Final = 24
"""Most of them in a run; a prediction takes fifty events, for two machines."""
FEW: Final = 100
"""With fewer answers than this in one, chance counts for more than the speed."""


@dataclass(frozen=True)
class Pace:
    """The CPU time of one request on one machine during a while.

    Attributes:
        begin: Seconds since the start of the run.
        end: The same.
        ms: CPU time of a request in milliseconds.
    """

    begin: float
    end: float
    ms: float


class Sampler:
    """Reads the CPU time of machines once a second while a load is played."""

    def __init__(self, read: Mapping[str, Callable[[], float]]) -> None:
        """Remember what to read; ``with`` starts it."""
        self.read = read
        self.seen: list[tuple[float, dict[str, float]]] = []
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def _look(self) -> None:
        self.seen.append((time.perf_counter(), {name: get() for name, get in self.read.items()}))

    def _watch(self) -> None:
        while not self._done.wait(EVERY_S):
            self._look()

    def __enter__(self) -> Self:
        """Start reading."""
        self._look()
        self._thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Read once more and stop."""
        self._done.set()
        self._thread.join()
        self._look()


def paces(
    seen: Sequence[tuple[float, float]], answered: Sequence[float], idle: float, whole: float
) -> list[Pace]:
    """Return what a request cost, one stretch of the run after the other.

    Args:
        seen: When the CPU time was read, in seconds since the start of the run, and what it was.
        answered: When the requests that used it were answered.
        idle: CPU milliseconds a second that are used with nothing to do.
        whole: The length of the run.
    """
    stretch = max(WINDOW_S, whole / MOST)
    out: list[Pace] = []
    begin, before = next(((t, ms) for t, ms in seen if t >= 0), (0.0, 0.0))
    for now, used in seen:
        if now - begin < stretch or now > whole + EVERY_S:
            continue
        count = sum(begin <= t < now for t in answered)
        if count >= FEW:
            out.append(Pace(begin, now, max(used - before - idle * (now - begin), 0.0) / count))
            begin, before = now, used
    return out
