"""How an emptied cache fills again.

**How full it is.** A key is back once it has been asked for. The popularity of keys follows Zipf's
law: of ``N`` keys the ``k``-th is asked for with the chance ``p(k)``, in proportion to
``k ** -s``. After ``n`` requests the share of them that ask for a key nobody has asked for yet is

    misses(n) = sum over k of p(k) * exp(-p(k) * n)

The few that everybody wants are back at once and the rare ones take their time. A cache that is
too small for all keys stops there: it is full when the misses are down to their usual share, and
from then on forgets as much as it learns (Che, Tung and Wang, 2002). Nobody has to know the
number of keys: with the requests a second, it follows from the usual share of misses and the time
until 95% of the hits are back.

**How fast it fills.** A key is back when the *first answer* to any request that missed it is back.
Requests for a key come at random, each is let in or refused, and each that is let in is answered
after a while of its own. So the answers to one key come at random too, and with ``n`` the requests
whose answer would be back by now, ``exp(-p(k) * n)`` is still the chance that none has come for
key ``k``. What was refused fills nothing: with a database at three times what it can do, two of
three queries are lost, and yet the keys that everybody wants are back soon, because one of their
many queries gets through.

How late an answer is depends on who waits for whom. Queries that stand in line are answered in the
order they came: as long as the line is, so long ago came the requests that are answered now.
Queries that share a CPU are not: with four hundred on it a short one that came last is done first,
and each of them is as likely to be the next to end. Of a popular key hundreds are on their way at
a time, and one that is quick is enough. :class:`Refill` keeps time in seconds of the usual load.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final

__all__ = ["Refill", "keys_that_fit", "misses"]

_ONE_BY_ONE: Final = 16
"""The most popular keys are taken one by one, the others in groups of about as popular ones."""
_WIDER: Final = 1.2
_FEWEST, _MOST = 4.0, 1e9
_BACK: Final = 0.05
"""Share of the hits that are still missing after ``warms_in``."""


@lru_cache(maxsize=256)
def _chances(keys: int, popularity: float) -> tuple[tuple[float, float], ...]:
    """Return how many keys are about as popular as each other, and the chance of one of them."""
    groups: list[tuple[float, float]] = []
    first = 1
    while first <= keys:
        width = 1 if first <= _ONE_BY_ONE else max(1, int(first * (_WIDER - 1)))
        width = min(width, keys - first + 1)
        middle = math.sqrt(first * (first + width - 1))
        groups.append((width, middle**-popularity))
        first += width
    total = math.fsum(n * w for n, w in groups)
    return tuple((n, w / total) for n, w in groups)


def misses(requests: float, keys: int, popularity: float) -> float:
    """Return the share of requests for a key that nobody has asked for yet.

    Args:
        requests: Requests since the cache was emptied.
        keys: How many keys there are.
        popularity: The exponent of Zipf's law.
    """
    return math.fsum(
        n * p * math.exp(-min(p * requests, 700.0)) for n, p in _chances(keys, popularity)
    )


def keys_that_fit(share: float, requests: float, popularity: float) -> int:
    """Return the number of keys with which this share of requests misses after ``requests``."""
    low, high = math.log(_FEWEST), math.log(_MOST)
    for _ in range(30):
        middle = (low + high) / 2
        if misses(requests, round(math.exp(middle)), popularity) < share:
            low = middle
        else:
            high = middle
    return round(math.exp((low + high) / 2))


@dataclass(slots=True)
class Refill:
    """A cache that was emptied, in seconds of the usual load.

    Attributes:
        warms_in: Seconds until 95% of the usual hits are back, on a quiet day.
        usual: The usual share of requests that miss.
        popularity: How unevenly the keys are asked for, the exponent of Zipf's law.
        per_s: Requests a second of the usual load.
        times: Moments since it was emptied.
        asked: Seconds of usual load that had been let in by then.
        missed: Requests that had missed by then.
        in_line: Requests that miss and stand in line now.
        at_work: Requests that miss and are being answered now, side by side.
        begun: Seconds of usual load whose requests have left the line.
        done: How far it had filled by the last step: those whose answers are back.
        pace: How much of it filled per second in the last step.
    """

    warms_in: float
    usual: float
    popularity: float
    per_s: float
    times: list[float] = field(default_factory=lambda: [0.0])
    asked: list[float] = field(default_factory=lambda: [0.0])
    missed: list[float] = field(default_factory=lambda: [0.0])
    in_line: float = 0.0
    at_work: float = 0.0
    begun: float = 0.0
    done: float = 0.0
    pace: float = 1.0
    keys: int = field(init=False)

    def __post_init__(self) -> None:
        """Find how many keys there are."""
        left = self.usual + _BACK * (1 - self.usual)
        self.keys = keys_that_fit(left, self.warms_in * self.per_s, self.popularity)

    def let_in(
        self, now: float, seconds: float, missed: float, in_line: float, at_work: float
    ) -> None:
        """Note what came in up to ``now``.

        Args:
            now: Seconds since it was emptied.
            seconds: What was let in since the last note, in seconds of the usual load.
            missed: How many requests of it missed.
            in_line: How many that missed stand in line now.
            at_work: How many that missed are being answered now, side by side.
        """
        answered = max(missed + self.in_line + self.at_work - in_line - at_work, 0.0)
        there = (self.at_work + at_work) / 2
        length = now - self.times[-1]
        self.times.append(now)
        self.asked.append(self.asked[-1] + seconds)
        self.missed.append(self.missed[-1] + missed)
        self.in_line, self.at_work = in_line, at_work
        begun = max(self.begun, self._back(self.asked, in_line))
        # Each of those side by side is as likely as any other to be the next that is answered.
        ended = answered / there if there > 0 else math.inf
        stay = math.exp(-ended)
        fresh = (1 - stay) / ended if ended > 1e-9 else 1.0
        rest = (self.begun - self.done) * stay + (begun - self.begun) * fresh
        before, self.begun, self.done = self.done, begun, max(self.done, begun - rest)
        if length > 0:
            self.pace = min(max((self.done - before) / length, 0.05), 2.0)

    @property
    def late(self) -> float:
        """How long ago the requests came that are answered now, if all stood in line."""
        return self.times[-1] - self._back(self.times, self.in_line + self.at_work)

    def _back(self, values: Sequence[float], waiting: float) -> float:
        """Return ``values`` at the last moment since which only ``waiting`` requests missed."""
        answered = self.missed[-1] - waiting
        n = bisect_right(self.missed, answered)
        if n == 0:
            return values[0]
        if n == len(self.missed):
            return values[-1]
        part = (answered - self.missed[n - 1]) / (self.missed[n] - self.missed[n - 1])
        return values[n - 1] + (values[n] - values[n - 1]) * part

    def cold(self, step: float) -> float:
        """Return how cold it is during the next ``step`` seconds: 1 is empty, 0 as usual."""
        parts = 8
        found = 0.0
        for n in range(parts):
            # It goes on during the step about as fast as in the last one.
            at = self.done + (n + 0.5) / parts * step * self.pace
            found += misses(at * self.per_s, self.keys, self.popularity) / parts
        return max(found - self.usual, 0.0) / (1 - self.usual) if self.usual < 1 else 0.0
