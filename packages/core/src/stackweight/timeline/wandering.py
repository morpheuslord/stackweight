"""How long requests wait where the load of an instance wanders.

Clients that stay with an instance for a while make its load go up and down as they come and go. It
is over capacity now and then, for about as long as a client stays, and a queue grows meanwhile.
With many clients the load is a normal figure that forgets where it was at a steady pace (an
Ornstein-Uhlenbeck process), and the queue is a fluid that such a load fills and a fixed rate
drains. In units of the deviation and of the time it takes to forget, that queue depends on a single
figure: how many deviations the average is under capacity.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from typing import Final

__all__ = ["settled_queues", "wandering_wait"]

_UNDER: Final = (
    0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 3.5, 4.0,
)  # fmt: skip
_QUEUE: Final = (
    18.472, 8.6637, 3.7212, 2.0972, 1.3168, 0.88438, 0.61807, 0.31688, 0.16851, 0.077642,
    0.035569, 0.015851, 0.0069453, 0.0011327, 0.00015825, 1.9214e-05, 2.4927e-06,
)  # fmt: skip
"""The average of ``V`` for ``dV = (X - under) dt``, ``V >= 0``, with ``X`` normal and a correlation
of ``exp(-t)``: played in 2 to 4 million units of time each, with a hundred points in a unit."""

_UNLIKELY: Final = 8.0


def wandering_wait(use: float, deviation: float, stays: float) -> float:
    """Return how long a request waits on average for what a wandering load leaves behind.

    Args:
        use: The average use of an instance, under 1.
        deviation: The standard deviation of an instance's share of the load, over the average.
        stays: Seconds until a difference has shrunk to 1/e.
    """
    wanders = use * deviation
    if wanders <= 0 or not 0 < use < 1:
        return 0.0
    under = min((1 - use) / wanders, _UNLIKELY)
    if under < _UNDER[0]:  # close to full it is as long as its variance makes it (Kingman, 1961)
        return wanders * stays * (_QUEUE[0] + 1 / under - 1 / _UNDER[0]) / use
    n = min(max(bisect_right(_UNDER, under), 1), len(_UNDER) - 1)
    low, high = math.log(_UNDER[n - 1]), math.log(_UNDER[n])
    part = (math.log(under) - low) / (high - low)
    queue = math.exp(math.log(_QUEUE[n - 1]) * (1 - part) + math.log(_QUEUE[n]) * part)
    # More requests come while the load is high, and the queue with it: 1 / use as many.
    return wanders * stays * queue / use


def settled_queues(uses: Sequence[float], counts: Sequence[float], stays: float) -> list[float]:
    """Return the queue at each kind of instances when they take turns at being the busiest one.

    Each gains or loses what it gets beyond its capacity, and after a stay it is an average one
    again. The queues are in seconds of work of the instance.
    """
    total, even = sum(counts), 0.0
    for _ in range(200):
        found = [max(even + (use - 1) * stays, 0.0) for use in uses]
        after = sum(n * q for n, q in zip(counts, found, strict=True)) / total
        if abs(after - even) <= 1e-3 * max(after, 1e-3):
            break
        even = after
    return found
