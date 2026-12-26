"""Percentiles where a cache answers some of the requests.

A hit takes a millisecond and a miss a hundred. One curve through the average and the variance of
all requests fits neither: the 95th percentile is that of the slower half of the misses when one in
ten misses, and that of a hit when one in fifty does. So a simulation keeps the two apart.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from stackweight.timeline.distribution import gamma_quantile, gamma_share, time_quantiles
from stackweight.timeline.model import ActionModel, Station
from stackweight.timeline.respond import Conditions, moments

__all__ = ["Halves", "halves_of"]

_APART: Final = 0.001
"""Where so few of the other half are, only one of them has to be looked at."""
_CLOSE: Final = 0.01


@dataclass(frozen=True, slots=True)
class Halves:
    """The answers to an action, divided into misses and hits.

    Attributes:
        share: The share of misses.
        missed: Their average time in milliseconds and its variance.
        hit: The same of the hits.
    """

    share: float
    missed: tuple[float, float]
    hit: tuple[float, float]

    def quantiles(self, mean: float, levels: Sequence[float]) -> list[float]:
        """Return the times that shares ``levels`` of the requests stay under.

        Args:
            mean: The average of all requests; both halves are stretched to it.
            levels: The shares.
        """
        own = self.share * self.missed[0] + (1 - self.share) * self.hit[0]
        scale = mean / own if own > 0 else 1.0
        return [scale * self._until(level) for level in levels]

    def _until(self, level: float) -> float:
        late, hits = 1 - level, 1 - self.share
        if late < self.share:  # among the misses, unless hits are that late too
            time = time_quantiles(*self.missed, (1 - late / self.share,))[0]
            if gamma_share(*self.hit, time) > 1 - _APART:
                return time
        elif level < hits:  # among the hits, unless misses are that early too
            time = gamma_quantile(*self.hit, level / hits)
            if gamma_share(*self.missed, time) < _APART:
                return time
        low, high = 0.0, max(self.hit[0], self.missed[0])
        while self._done(high) < level:
            low, high = high, 2 * high
        while high - low > _CLOSE * high:
            middle = (low + high) / 2
            low, high = (middle, high) if self._done(middle) < level else (low, middle)
        return high

    def _done(self, time: float) -> float:
        """Return the share of the requests that take no longer."""
        own = gamma_share(*self.missed, time)
        return self.share * own + (1 - self.share) * gamma_share(*self.hit, time)


def halves_of(
    action: ActionModel, i: int, stations: Sequence[Station], at: Conditions
) -> Halves | None:
    """Return the two halves of an action's answers; None when no cache stands in their way."""
    share = max((leg.share for leg in action.legs if leg.on_miss), default=0.0)
    if not 0 < share < 1:
        return None

    def only(factor: float) -> tuple[float, float]:
        legs = [
            replace(leg, share=leg.share * factor) if leg.on_miss else leg for leg in action.legs
        ]
        mean, variance, _, _ = moments(replace(action, legs=legs), i, stations, at)
        return mean, max(variance, 0.0)

    found = Halves(share, only(1 / share), only(0.0))
    return found if all(math.isfinite(x) for x in (*found.missed, *found.hit)) else None
