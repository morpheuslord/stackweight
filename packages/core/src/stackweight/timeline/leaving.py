"""Instances that join and leave a balancer: checks, drains and requests that are cut off."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Final

from stackweight.timeline.dispatch import Dispatch, Health
from stackweight.timeline.distribution import gamma_share

__all__ = ["Leaving", "blind", "longer_than", "share_of_gone"]


_MOST_APART: Final = 20
"""Dead instances that are noticed one by one; more go in as many parts."""


@dataclass(slots=True)
class Leaving:
    """The instances of a group that get nothing new and still finish what they have.

    Attributes:
        drain: Seconds each is kept.
    """

    drain: float
    _until: deque[tuple[float, float]] = field(default_factory=deque)

    def leave(self, now: float, count: float) -> None:
        """Let some more instances go."""
        if count > 0 and self.drain > 0:
            self._until.append((now + self.drain, count))

    def still(self, now: float) -> float:
        """Return how many are still there and paid for."""
        while self._until and self._until[0][0] <= now:
            self._until.popleft()
        return sum(count for _, count in self._until)


def longer_than(mean: float, variance: float, limit: float) -> float:
    """Return how much of an average time comes after ``limit``: the mean of ``max(T - limit, 0)``.

    Of the requests that an instance is working on when it starts to leave, those cut off after
    ``limit`` are as many as arrive in that time.
    """
    if mean <= 0:
        return 0.0
    if limit <= 0:
        return mean
    spread = variance / (mean * mean)
    if spread < 1e-6:
        return max(mean - limit, 0.0)
    after = mean * (
        1 - gamma_share(mean * (1 + spread), spread * (1 + spread) * mean * mean, limit)
    )
    return max(after - limit * (1 - gamma_share(mean, variance, limit)), 0.0)


def blind(
    given: Dispatch | None,
    start: float,
    end: float,
    left: float,
    now: float,
    step: float,
    zone: str = "",
    count: float = 1.0,
) -> float:
    """Return the share of a group's requests that go to instances which are gone.

    Until enough checks have failed, a dead instance gets its share as before. Each has checks of
    its own, so several are noticed one after the other, and those that aren't yet share the
    requests with the ones that work.

    Args:
        given: How requests are handed out; None when it is not known, and then nothing fails.
        start: When the instances went.
        end: When they are back.
        left: The share of them that still works.
        now: The start of a step, over which this is the average.
        step: Its length.
        zone: The zone that is gone, when it is one.
        count: The instances there were.
    """
    health = given.health if given is not None else None
    if given is None or health is None or health.retried or not 0 < left < 1 or step <= 0:
        return 0.0
    if _open(health, left):
        during = min(end, now + step) - max(start, now)
        return share_of_gone(given, left, zone) * max(during, 0.0) / step
    parts = min(max(round(count * (1 - left)), 1), _MOST_APART)
    apart = health.every / (parts + 1)
    begins, ends = start, start + health.notices - health.every / 2 + apart
    lost = 0.0
    for n in range(parts):  # as many parts of them as have been noticed
        during = min(ends, end, now + step) - max(begins, now)
        if during > 0:
            still = (1 - left) * (1 - n / parts)
            lost += during * share_of_gone(given, left / (left + still), zone)
        begins, ends = ends, ends + apart
    return lost / step


def share_of_gone(given: Dispatch | None, left: float, zone: str = "") -> float:
    """Return the share of a group's requests that instances got which are gone.

    Args:
        given: How requests are handed out; None when it is not known.
        left: The share of the instances that still works.
        zone: The zone that is gone, when it is one.
    """
    if zone and given is not None and not given.cross_zone:
        # Each zone gets as much, whatever stands in it.
        return 1 / max(sum(count > 0 for _, count in given.zones), 1)
    return 1 - left


def _open(health: Health, left: float) -> bool:
    """Whether so few instances are healthy that all get requests, dead ones too."""
    return left < health.open_below - math.ulp(1.0)
