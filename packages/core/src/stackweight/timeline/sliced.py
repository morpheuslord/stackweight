"""Waiting because of a CPU limit that the kernel enforces in slices.

A container with a limit of half a CPU is not half as fast. It runs at full speed, on as many
CPUs as it has threads, until it has used 50 ms of CPU time within 100 ms; then it stands still
until the next period begins (the CFS quota of Linux). So at a low load a request is not
slowed at all, and a burst that would share one CPU politely is over in a moment or stops dead.

What a period cannot do is carried to the next one. That is Lindley's recursion for a queue in
discrete time, and Spitzer's identity (1956) gives the chance and the average of what is
carried from the sums of the work of 1, 2, 3 ... periods, taken as gamma distributed with the
average and variance of random (Poisson) arrivals. From it follows how long the standstill
lasts and how many requests it holds. Work longer than a period's CPU time runs through many
periods; for it the limit is close to a slower CPU, which is the upper bound here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from stackweight.timeline.distribution import gamma_share
from stackweight.timeline.queueing import erlang_c

__all__ = ["Standstill", "standstill"]

_FEW: Final = 12
"""Sums of so many periods are taken one by one, longer ones in growing steps."""
_NODES: Final = (
    (0.3225476896, 0.6031541043),
    (1.7457611012, 0.3574186924),
    (4.5366202969, 0.0388879085),
    (9.3950709123, 0.0005392947),
)
"""Gauss-Laguerre points and weights for an average over an exponential amount."""


@dataclass(frozen=True, slots=True)
class Standstill:
    """How long requests wait for the next period.

    Attributes:
        chance: The part of requests that are held.
        mean: How long those are held on average, in seconds.
        spread: The squared coefficient of variation of that time.
    """

    chance: float
    mean: float
    spread: float


def standstill(limit: float, work: float, spread: float, use: float, period: float) -> Standstill:
    """Return the wait of a request in a container with a CPU limit.

    Args:
        limit: The CPUs it may use on average.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        use: The share of the limit in use, below 1.
        period: Seconds after which the CPU time is given again.
    """
    if use <= 0 or work <= 0:
        return Standstill(0.0, 0.0, 1.0)
    step = round(min(use, 0.995) * 200) / 200
    return _standstill(limit, float(f"{work:.2g}"), round(spread, 1), max(step, 0.005), period)


@lru_cache(maxsize=8192)
def _standstill(limit: float, work: float, spread: float, use: float, period: float) -> Standstill:
    allowed = limit * period
    arriving = use * limit / work * period
    mean, variance = use * allowed, arriving * work * work * (1 + spread)
    scale = variance / mean
    over = left = 0.0
    k, width = 1.0, 1.0
    while k < 5000:
        most = k * allowed
        above = 1 - gamma_share(k * mean, k * variance, most)
        beyond = 1 - gamma_share(k * mean + scale, k * variance + scale * scale, most)
        carried = max(k * mean * beyond - most * above, 0.0)
        over += width * above / k
        left += width * carried / k
        if width * carried / k < 1e-4 * left or above < 1e-9:
            break
        k += width if k < _FEW else (width + max(1.0, k / 4)) / 2
        width = 1.0 if k < _FEW else max(1.0, k / 4)
    chance = 1 - math.exp(-over)
    if chance < 1e-9 or left <= 0:
        return Standstill(0.0, 0.0, 1.0)
    each = left / chance
    held = waiting = 0.0
    # To use the limit up early, more requests ran than it has CPUs.
    running = limit + 0.6
    residual = work * (1 + spread) / 2
    for node, weight in _NODES:
        rest = node * each
        # What is left would have been done by those running, had they gone on.
        part = 1 - math.exp(-rest / (running * period))
        waiting += weight * (running * part + arriving * part * part / 2)
        # More than a period's worth is still there when the next one ends.
        full = rest / (rest + 2 * allowed)
        waiting += weight * rest / residual * full
        held += weight * ((part + full * (1 - part)) * arriving + running)
    share = min(1.0, chance * held / arriving)
    delay = min(chance * waiting / arriving * period, _smooth(limit, work, use, period))
    return Standstill(share, delay / share, min(1 + spread, 0.35 + 2 * left / allowed))


def _smooth(limit: float, work: float, use: float, period: float) -> float:
    """Return the most a request can be delayed: as much as by a slower CPU without slices.

    The CPU time of a period comes at its beginning, so at any moment at least as much is done as
    on a CPU that is as slow as the limit all the time (processor sharing, whose average is that of
    M/M/c). With less than one CPU it is ahead of that by half of the time it stands still, for
    work that takes a period's CPU time or more.
    """
    servers = max(1, math.ceil(limit - 1e-9))
    alone = work * servers / limit
    shared = alone * (1 + erlang_c(servers, use) / (servers * (1 - use)))
    ahead = max(1 - limit, 0.0) * period / 2 * min(1.0, work / (limit * period))
    return max(shared - ahead - work, 0.0)
