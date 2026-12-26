"""Where a rising function goes through zero, in few tries."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Final

__all__ = ["between"]

_MOST: Final = 80


def between(
    rises: Callable[[float], float], low: float, high: float, close: float
) -> tuple[float, float]:
    """Return two points close to each other with the zero of a rising function between them.

    Each new point comes from a curve through the last three where that is safe to do, else from
    the middle by magnitude (the method of Chandrupatla, 1997).

    Args:
        rises: The function.
        low: A point above 0 at which it is under zero; it is the answer when it is not.
        high: A point at which it is over zero; it is the answer when it is not.
        close: How far apart the two may be, as a share of the lower one.
    """
    new, other = high, low
    at_new, at_other = rises(new), rises(other)
    if at_other > 0 or at_new <= 0:
        found = other if at_other > 0 else new
        return found, found
    part = -1.0
    for _ in range(_MOST):
        point = math.sqrt(new * other) if part < 0 else new + part * (other - new)
        value = rises(point)
        if (value > 0) == (at_new > 0):
            last, at_last = new, at_new
        else:
            last, at_last, other, at_other = other, at_other, new, at_new
        new, at_new = point, value
        apart = abs(other - new)
        if apart < close * min(new, other):
            break
        part = -1.0
        if at_last in (at_other, at_new):  # it is flat there
            continue
        # Where the newest lies between the other two, and what the function is there.
        x, y = (new - other) / (last - other), (at_new - at_other) / (at_last - at_other)
        if 1 - math.sqrt(max(1 - x, 0.0)) < y < math.sqrt(max(x, 0.0)):
            part = at_new / (at_other - at_new) * at_last / (at_other - at_last)
            part += ((last - new) / (other - new) * at_new / (at_last - at_new)
                     * at_other / (at_last - at_other))  # fmt: skip
            least = min(0.4 * close * min(new, other) / apart, 0.5)
            part = min(max(part, least), 1 - least)
    return min(new, other), max(new, other)
