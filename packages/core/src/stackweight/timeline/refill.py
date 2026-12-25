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

**How fast it fills.** A key is back when the *answer* of the first request that missed it is back.
At any moment the cache holds what was asked for by the requests that have been answered: with a
database that answers a minute late, it is as full as it would have been a minute earlier. What was
refused fills nothing. That is why an emptied cache is so much worse with a busy database behind
it. :class:`Refill` keeps time in seconds of the usual load for that reason.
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

    The requests that miss and are not answered yet are the last ones that came, so counting back
    as many of them from now finds the moment whose requests are all answered. With a CPU that all
    queries share a late one may overtake, but then as many early ones are still waited for.

    Attributes:
        warms_in: Seconds until 95% of the usual hits are back, on a quiet day.
        usual: The usual share of requests that miss.
        popularity: How unevenly the keys are asked for, the exponent of Zipf's law.
        per_s: Requests a second of the usual load.
        times: Moments since it was emptied.
        asked: Seconds of usual load that had been let in by then.
        missed: Requests that had missed by then.
        waiting: Requests that miss and wait for their answer now.
        done: How far it had filled by the last step.
        pace: How much of it filled per second in the last step.
    """

    warms_in: float
    usual: float
    popularity: float
    per_s: float
    times: list[float] = field(default_factory=lambda: [0.0])
    asked: list[float] = field(default_factory=lambda: [0.0])
    missed: list[float] = field(default_factory=lambda: [0.0])
    waiting: float = 0.0
    done: float = 0.0
    pace: float = 1.0
    keys: int = field(init=False)

    def __post_init__(self) -> None:
        """Find how many keys there are."""
        left = self.usual + _BACK * (1 - self.usual)
        self.keys = keys_that_fit(left, self.warms_in * self.per_s, self.popularity)

    def let_in(self, now: float, seconds: float, missed: float, waiting: float) -> None:
        """Note what came in up to ``now``, how much of it missed, and how many still wait."""
        self.times.append(now)
        self.asked.append(self.asked[-1] + seconds)
        self.missed.append(self.missed[-1] + missed)
        self.waiting = waiting

    @property
    def late(self) -> float:
        """How long ago the requests came that are answered now, in seconds."""
        return self.times[-1] - self._back(self.times)

    def _back(self, values: Sequence[float]) -> float:
        """Return ``values`` at the last moment whose requests are all answered."""
        answered = self.missed[-1] - self.waiting
        n = bisect_right(self.missed, answered)
        if n == 0:
            return values[0]
        if n == len(self.missed):
            return values[-1]
        part = (answered - self.missed[n - 1]) / (self.missed[n] - self.missed[n - 1])
        return values[n - 1] + (values[n] - values[n - 1]) * part

    def cold(self, now: float, step: float) -> float:
        """Return how cold it is during the step that begins ``now``: 1 is empty, 0 as usual."""
        before = self.done
        self.done = max(before, self._back(self.asked))
        if now > 0:
            # It goes on during the step about as fast as in the last one.
            self.pace = min(max((self.done - before) / step, 0.05), 2.0)
        parts = 8
        found = 0.0
        for n in range(parts):
            at = self.done + (n + 0.5) / parts * step * self.pace
            found += misses(at * self.per_s, self.keys, self.popularity) / parts
        return max(found - self.usual, 0.0) / (1 - self.usual) if self.usual < 1 else 0.0
