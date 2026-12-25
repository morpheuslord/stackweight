"""How a queue near its limit grows, and what it refuses when it has a limit of its own.

The fluid approximation of :func:`~stackweight.timeline.queueing.settle` takes a queue of ``L``
requests to be as idle as a settled queue of that length. That is right once it has settled. A
queue that is still growing is short because it began empty, not because its server has time to
spare, so it idles less, and the more it is overloaded the less.

By how much follows from a queue that starts empty under constant load, seen from far away: a
Brownian motion with drift ``d`` and variance ``v`` a second that is held at zero (Harrison,
1985). Its average length and the rate at which it idles are known at every moment,

    length = v / d * (z f(z) + z^2 F(z) + F(z) - 1/2)     with z = d * sqrt(t / v)
    idling = d * (f(z) / z - F(-z))

with ``f`` and ``F`` the density and the distribution function of the normal distribution. The
product ``idling * length / v`` depends on ``d * length / v`` alone, and is 1/2 when the queue has
settled. :func:`idles` is that product over 1/2.

A queue that holds at most ``K`` requests is spread over 0 to ``K`` like a cut-off exponential
time with the same average (exact when settled). Its density at ``K`` is what is refused. One that
still grows is not spread that far yet. :func:`reaches` is the part of its way to rest that chance
has already taken it.

:func:`wobbles` says how much the length differs from one such queue to the next. The second
moment grows by ``2 d * length + v`` a second. A settled queue varies as much as it is long, one
that grows from overload hardly at all.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import Final

__all__ = ["idles", "reaches", "refused_at_rest", "spread_out", "wobbles", "wobbles_within"]

_AT_FULL: Final = 2 / math.pi
"""At exactly 100% load a growing queue idles this much of what a settled one would."""


def _normal(z: float) -> tuple[float, float]:
    return math.exp(-z * z / 2) / math.sqrt(2 * math.pi), (1 + math.erf(z / math.sqrt(2))) / 2


def _curve() -> tuple[list[float], list[float], list[float]]:
    drifts, shares, varied = [-0.5], [1.0], [1.0]
    for sign in (-1, 1):
        found: list[tuple[float, float, float]] = []
        area = time = length = 0.0  # for a drift of -1 or 1 and a variance of 1
        for n in range(1, 91):
            z = sign * n / 20
            density, below = _normal(z)
            before, since = length, time
            length, time = sign * (z * density + z * z * below + below - 0.5), z * z
            area += (length + before) / 2 * (time - since)
            wide = max(2 * sign * area + time - length * length, 0.0)
            idling = 2 * (density / z - (1 - below)) * sign * length
            found.append((sign * length, min(max(idling, 0.0), 1.0),
                          min(math.sqrt(wide) / length, 1.0)))  # fmt: skip
        if sign < 0:
            found = [*reversed(found), (0.0, _AT_FULL, math.sqrt(math.pi / 2 - 1))]
        for drift, idle, wobble in found:
            if drift > drifts[-1]:
                drifts.append(drift)
                shares.append(idle)
                varied.append(wobble)
    return drifts, shares, varied


_DRIFTS, _SHARES, _WOBBLES = _curve()


def _read(values: list[float], drift: float) -> float:
    n = bisect_left(_DRIFTS, drift)
    before, after = _DRIFTS[n - 1], _DRIFTS[n]
    part = (drift - before) / (after - before)
    return values[n - 1] + (values[n] - values[n - 1]) * part


def idles(drift: float) -> float:
    """Return how much a queue idles, as a share of what a settled one of its length does.

    Args:
        drift: ``d * length / v``: -0.5 when it has settled, 0 at exactly 100% load, more when
            it is overloaded.
    """
    if drift <= -0.5:
        return 1.0
    return _read(_SHARES, drift) if drift < _DRIFTS[-1] else 0.0


def wobbles(drift: float) -> float:
    """Return the standard deviation of the length over its average, for the same ``drift``."""
    if drift <= -0.5:
        return 1.0
    return _read(_WOBBLES, drift) if drift < _DRIFTS[-1] else 1 / math.sqrt(drift)


def wobbles_within(length: float, room: float) -> float:
    """Return the same for a queue that holds at most ``room`` requests."""
    slope = _slope(length, room)
    if abs(slope) < 1e-2:
        return room / math.sqrt(12) / max(length, 1e-12)
    if abs(slope) > 500:
        return min(room / abs(slope) / length, 1.0)
    square = 1 / (slope * slope) - math.exp(slope) / math.expm1(slope) ** 2
    return min(math.sqrt(max(square, 0.0)) * room / length, 1.0)


def _slope(length: float, room: float) -> float:
    """Return how steeply the lengths of a queue with ``room`` fall off over its whole range.

    The average of a cut-off exponential is a Langevin function; this is Cohen's inverse (1991).
    """
    middle = 1 - 2 * min(max(length / room, 1e-6), 1 - 1e-6)
    return 2 * middle * (3 - middle * middle) / (1 - middle * middle)


def spread_out(length: float, room: float) -> tuple[float, float]:
    """Return the density at both ends of a queue that holds at most ``room`` requests.

    Args:
        length: Its average length, less than ``room``.
        room: The most it holds.

    Returns:
        The density at zero as a multiple of that without a limit, and the density at ``room``.
    """
    slope = _slope(length, room)
    if abs(slope) < 1e-6:
        return length / room, 1 / room
    if slope > 500:
        return 1.0, 0.0
    if slope < -500:
        return 0.0, -slope / room
    top = slope / math.expm1(slope) / room
    return length * (top + slope / room), top


def reaches(length: float, slope: float, room: float, drift: float) -> float:
    """Return how far a queue already feels its limit: 0 not at all, 1 like one at rest.

    A Brownian motion has been at a distance ``x`` ahead with twice the chance that it is there
    now (the reflection principle). ``x`` is what the queue is short of its average at rest.

    Args:
        length: Its average length now.
        slope: How steeply its lengths fall off over the whole range at rest, below 0 when more
            comes than leaves.
        room: The most it holds.
        drift: As in :func:`idles`.
    """
    if abs(slope) < 1e-3:
        rest = room / 2
    else:
        rest = room * (1 / slope - (1 / math.expm1(slope) if slope < 500 else 0.0))
    if length >= rest:
        return 1.0
    return math.erfc((rest - length) / (wobbles(drift) * length * math.sqrt(2)))


def refused_at_rest(waits: float, use: float, room: float) -> float:
    """Return the share of random requests that a settled queue refuses (M/M/c/K).

    Args:
        waits: The chance of waiting without a limit (Erlang's C).
        use: Share of the servers in use, below 1.
        room: Requests that may wait.
    """
    last = waits * math.exp(room * math.log(max(use, 1e-300)))
    return (1 - use) * last / (1 - use * last)
