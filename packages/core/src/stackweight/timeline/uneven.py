"""How work that is not exponential changes what a closed network finishes.

Buzen's convolution (:mod:`stackweight.timeline.queueing`) is exact for exponential times. When
a CPU serves in order and its work is much more uneven, a run of short pieces empties its queue
and it idles while everybody waits elsewhere; steadier work keeps it busier. :func:`finished`
replaces the time at one station by phases with the same first moments (an Erlang mixture for
steady work, Tijms, 1994; a hyperexponential one with three moments for uneven work, Whitt,
1982) and the rest of the network by the rate it returns requests at with a number of them
inside (Chandy, Herzog and Woo, 1975). What is left is a chain of levels, one per request at the
station, that is solved from the bottom up without iteration.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

__all__ = ["finished", "phases"]


def phases(spread: float) -> tuple[tuple[float, ...], tuple[float, ...], bool]:
    """Return phases for a time of average 1.

    Args:
        spread: Its squared coefficient of variation.

    Returns:
        The chance to start in each phase, the rate of each, and whether one follows the other.
    """
    if spread > 1:
        # Three moments of a gamma time fix two exponential ones.
        second, third = (1 + spread) / 2, (1 + spread) * (1 + 2 * spread) / 6
        both = (third - second) / (second - 1)
        product = both - second
        root = math.sqrt(max(both * both / 4 - product, 0.0))
        long, short = both / 2 + root, max(both / 2 - root, 1e-9)
        first = (1 - short) / (long - short)
        return (first, 1 - first), (1 / long, 1 / short), False
    count = min(max(math.ceil(1 / max(spread, 0.1) - 1e-9), 2), 10)
    fits = max(spread, 1 / count)
    skip = (count * fits - math.sqrt(count * (1 + fits) - count * count * fits)) / (1 + fits)
    skip = min(max(skip, 0.0), 1.0)
    return (1 - skip, skip, *([0.0] * (count - 2))), (count - skip,) * count, True


def finished(servers: float, time: float, spread: float, returning: Sequence[float]) -> float:
    """Return the requests per second that pass a station of a closed network.

    Args:
        servers: Its servers.
        time: The average time a request needs one of them.
        spread: The squared coefficient of variation of that time.
        returning: Requests per second that come back to it with 1, 2, ... requests elsewhere;
            the last figure is that of all requests being elsewhere.
    """
    # Several servers even out what a single one shows.
    starts, rates, in_turn = phases(1 + (spread - 1) / math.sqrt(servers))
    everyone = len(returning)
    weights: list[float] = []
    total = rate_out = 0.0
    for here in range(everyone + 1):
        coming = returning[everyone - here - 1] if here < everyone else 0.0
        if here == 0:
            total = 1.0
            weights = [start * coming for start in starts]
            continue
        speed = min(here, servers) / time
        base: list[float] = []
        extra: list[float] = []
        for i, (rate, start) in enumerate(zip(rates, starts, strict=True)):
            leaving = rate * speed
            moved = i > 0 and in_turn
            into = weights[i] + (rates[i - 1] * speed * base[i - 1] if moved else 0.0)
            more = coming * start + (rates[i - 1] * speed * extra[i - 1] if moved else 0.0)
            base.append(into / (coming + leaving))
            extra.append(more / (coming + leaving))
        level = sum(base) / (1 - sum(extra))
        found = [b + level * e for b, e in zip(base, extra, strict=True)]
        total += level
        out = (
            found[-1] * rates[-1]
            if in_turn
            else sum(f * r for f, r in zip(found, rates, strict=True))
        )
        rate_out += out * speed
        weights = [coming * f for f in found]
        if total > 1e200:
            total, rate_out = total / 1e200, rate_out / 1e200
            weights = [w / 1e200 for w in weights]
    return rate_out / total
