"""Which share of the requests each instance of a group gets, through time.

Alike instances behind a balancer get alike shares, and then there is nothing to do here. They
don't when

- each zone gets the same share and has another number of instances;
- the code gives single instances weights;
- clients stay with their instance, so a new one only gets the clients that come after it, or its
  share grows slowly by the balancer's own rule;
- there are few clients and each belongs to one instance, so some instances have more of them.

:class:`Spreading` follows that as a group changes its size: the share of the clients that an
instance has moves towards an even one as clients leave and come.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from statistics import NormalDist, pvariance
from typing import Final

from stackweight.timeline.apart import Share
from stackweight.timeline.dispatch import Dispatch
from stackweight.timeline.handed import picked

__all__ = ["Spreading", "at_rest", "busiest_over", "by_chance", "evens_out", "places_of_busiest"]

_ALIKE: Final = 0.02
"""Instances whose shares differ by less than this part are taken as alike."""
_MOST: Final = 3
"""Kinds of instances that are kept apart in a zone; those closest to each other are joined."""
_BUSY: Final = 0.85
"""How busy instances are where a difference between them starts to matter."""
_NORMAL: Final = NormalDist()
_SMALL: Final = 1e-9


@dataclass(slots=True)
class _Cohort:
    """Instances of one zone that joined together.

    Attributes:
        key: What it goes by.
        zone: Its zone; empty when zones make no difference.
        count: Its instances.
        load: The share of the group's requests they get in all.
        weight: What one of them should get, against others.
        since: When they joined; far back for those that were there at the start.
    """

    key: str
    zone: str
    count: float
    load: float
    weight: float = 1.0
    since: float = -math.inf

    @property
    def each(self) -> float:
        """The share of one instance."""
        return self.load / self.count


class Spreading:
    """The shares of one group's instances.

    Attributes:
        dispatch: How requests are handed out.
        cohorts: The kinds of instances there are now.
        follow: The share of the requests that go where their client was before.
    """

    def __init__(self, dispatch: Dispatch, ready: float, rate: float = 0.0) -> None:
        """Start with ``ready`` instances that have been there for long.

        ``rate`` is the requests a second that they get at the usual load, where that is known.
        """
        self.dispatch = dispatch
        self.follow = 1.0
        if rate > 0 and dispatch.algorithm != "hash":
            self.follow = 1 - picked(rate, dispatch.clients, dispatch.sticky)
        self._number = 0
        self.cohorts = self._start(ready)
        self._usual: dict[str, float] = {}
        for cohort in self.cohorts:
            self._usual[cohort.zone] = self._usual.get(cohort.zone, 0.0) + cohort.count
        self._aim(self.cohorts, 0.0, 0.0, 1.0)
        self._last: tuple[Collection[str], list[Share]] | None = None

    @property
    def slow(self) -> bool:
        """Whether a new instance gets less than the others at first."""
        return self.dispatch.slow_start > 0 or self.dispatch.sticky > 0

    def _start(self, ready: float) -> list[_Cohort]:
        given = self.dispatch
        if given.weights:
            each = ready / len(given.weights)
            # The mark tells the name of an instance from that of a zone.
            return [_Cohort(f"@{name}", "", each, 0.0, max(weight, 0.0))
                    for name, weight in given.weights.items()]  # fmt: skip
        if given.cross_zone or len(given.zones) < 2:
            return [_Cohort("", "", ready, 1.0)]
        total = sum(count for _, count in given.zones)
        if total <= 0:
            return [_Cohort("", "", ready, 1.0)]
        return [_Cohort(name, name, count * ready / total, 0.0)
                for name, count in given.zones if count > 0]  # fmt: skip

    @property
    def count(self) -> float:
        """Instances in all."""
        return sum(c.count for c in self.cohorts)

    def step(
        self,
        now: float,
        length: float,
        ready: float,
        grown: float = 1.0,
        without: Collection[str] = (),
    ) -> list[Share]:
        """Return the kinds of instances and their shares during one step.

        Args:
            now: When it starts.
            length: How long it is.
            ready: Instances that serve.
            grown: The load over that of the step before.
            without: Zones whose instances are gone.
        """
        count = self.count
        if abs(ready - count) <= _SMALL and not self.slow and self._last is not None:
            gone, shares = self._last  # they only move while a new instance fills up
            if gone == without:
                return list(shares)
        if ready > count + _SMALL:
            self._add(now, ready - count)
        elif ready < count - _SMALL:
            self._remove(count - ready)
        moves = 1.0
        if self.dispatch.sticky > 0:
            moves = 1 - math.exp(-length / self.dispatch.sticky) / max(grown, 1.0)
        there = [c for c in self.cohorts if c.zone not in without or not c.zone]
        if not there:
            there = self.cohorts
        self._aim(there, now, length, moves)
        for cohort in self.cohorts:
            if cohort not in there:
                cohort.load = 0.0
        self._join_alike()
        found = self.shares([c for c in self.cohorts if c in there])
        self._last = (frozenset(without), found)
        return list(found)

    def _aim(self, there: Sequence[_Cohort], now: float, length: float, moves: float) -> None:
        """Move the shares towards those that a request without a history gets."""
        zones = {c.zone for c in there}
        kept = sum(c.load for c in there)
        for zone in zones:
            here = [c for c in there if c.zone == zone]
            parts = [c.count * c.weight * self._grown(c, now, length) for c in here]
            total = sum(parts)
            for cohort, part in zip(here, parts, strict=True):
                even = part / total / len(zones) if total > 0 else 1 / len(there)
                stays = cohort.load * (1 - moves)
                cohort.load = stays + even * (1 - kept * (1 - moves))

    def _grown(self, cohort: _Cohort, now: float, length: float) -> float:
        """Return how much of its share an instance gets while its slow start lasts."""
        slow = self.dispatch.slow_start
        age = now - cohort.since
        if slow <= 0 or age >= slow:
            return 1.0
        ends = age + length
        if ends <= slow:
            return max((age + ends) / 2 / slow, 1 / slow)
        return ((slow * slow - age * age) / (2 * slow) + ends - slow) / length

    def _add(self, now: float, count: float) -> None:
        """Let instances join: where some are missing, then in the zones with the fewest."""
        zones: dict[str, float] = {}
        for cohort in self.cohorts:
            zones[cohort.zone] = zones.get(cohort.zone, 0.0) + cohort.count
        more = dict.fromkeys(zones, 0.0)
        while count > _SMALL:
            fewest = min(
                zones, key=lambda z: (zones[z] + more[z] >= self._usual[z], zones[z] + more[z], z)
            )
            part = min(count, 1.0)
            more[fewest] += part
            count -= part
        for zone, new in more.items():
            if new <= 0:
                continue
            here = [c for c in self.cohorts if c.zone == zone]
            if self.slow:
                self._number += 1
                key = f"{zone}/{self._number}"
                self.cohorts.append(_Cohort(key, zone, new, 0.0, since=now))
            else:
                there = sum(c.count for c in here)
                for cohort in here:
                    cohort.count += new * cohort.count / there

    def _remove(self, count: float) -> None:
        """Let instances leave, first in the zones with the most; their clients go elsewhere."""
        zones: dict[str, float] = {}
        for cohort in self.cohorts:
            zones[cohort.zone] = zones.get(cohort.zone, 0.0) + cohort.count
        before = dict(zones)
        while count > _SMALL:
            most = max(zones, key=lambda z: (zones[z], z))
            part = min(count, 1.0, zones[most])
            zones[most] -= part
            count -= part
        for cohort in self.cohorts:
            left = zones[cohort.zone] / before[cohort.zone]
            cohort.count *= left
            cohort.load *= left
        self.cohorts = [c for c in self.cohorts if c.count > _SMALL] or self.cohorts[:1]

    def _join_alike(self) -> None:
        """Take instances of a zone as one kind once their shares are close."""
        if not self.slow:
            return
        for zone in {c.zone for c in self.cohorts}:
            while True:
                here = sorted((c for c in self.cohorts if c.zone == zone), key=lambda c: c.each)
                if len(here) < 2:
                    break
                apart, n = min(
                    (b.each / max(a.each, 1e-12) - 1, n) for n, (a, b) in enumerate(pairwise(here))
                )
                if apart > _ALIKE and len(here) <= _MOST:
                    break
                less, more = here[n], here[n + 1]
                first, second = (less, more) if less.since <= more.since else (more, less)
                first.count += second.count
                first.load += second.load
                self.cohorts = [c for c in self.cohorts if c is not second]

    def shares(self, there: Sequence[_Cohort] | None = None) -> list[Share]:
        """Return the shares as they are now, a single one when all instances are alike."""
        found = [c for c in (self.cohorts if there is None else there) if c.count > _SMALL]
        total = sum(c.load for c in found)
        count = sum(c.count for c in found)
        if total <= 0 or count <= 0:
            return [Share("", max(count, _SMALL), 1.0)]
        out = [Share(c.key, c.count, c.load / total, c.since > -math.inf) for c in found]
        uneven = by_chance(self.dispatch, count, self.follow)
        if uneven > 0:
            return [part for share in out for part in _uneven(share, uneven)]
        even = 1 / count
        if all(abs(s.load / s.count / even - 1) <= _ALIKE for s in out):
            return [Share("", count, 1.0)]
        return out


def evens_out(given: Dispatch, count: float) -> float:
    """Return how many times faster a difference goes than by clients leaving alone.

    A balancer that looks at what the instances do gives the next clients to those with fewer
    requests. An instance with a part more clients has that part over ``1 - use`` more requests
    (as in M/M/1), and is chosen as much less often by the fewest of all, half as much less by the
    better of two.
    """
    if given.algorithm == "least_requests":
        return 1 + (1 - 1 / count) / (1 - _BUSY)
    return 1 + 1 / (2 * (1 - _BUSY)) if given.algorithm in ("two_choices", "two_draws") else 1.0


def by_chance(given: Dispatch, count: float, follow: float) -> float:
    """Return the relative standard deviation of the share of an instance.

    Clients that choose by a key fall on the instances at random. Those a balancer hands out in
    turn come evenly and only leave at random, which is half of the variance (D/M/infinity), and
    a little more with few instances.

    Args:
        given: How requests are handed out.
        count: The instances.
        follow: The share of the requests that go where their client was before.
    """
    if given.clients <= 0 or count <= 1:
        return 0.0
    if given.algorithm != "hash" and given.sticky <= 0:
        return 0.0
    square = (1 - 1 / count) * count / given.clients
    if given.algorithm not in ("hash", "random"):
        square *= (1 + 1 / count) / 2
    return follow * math.sqrt(square / evens_out(given, count))


def _place(number: int, count: int) -> float:
    """Return how many deviations the ``number``-th smallest of so many shares is off the average.

    For normal values that have nothing to do with each other it is Blom's (1958). Shares add up to
    1: what one has more the others have less, so for the same deviation of each they are further
    apart, by the root of ``1 - 1 / count``.
    """
    return _NORMAL.inv_cdf((number - 0.375) / (count + 0.25)) / math.sqrt(1 - 1 / count)


@lru_cache(maxsize=256)
def places_of_busiest(count: int) -> tuple[float, float, float]:
    """Return how many deviations the largest of so many shares is above the average.

    Returns:
        What it is on average, what one of ten draws stays under and what one of ten is above.
    """
    usual, apart = _place(count, count), math.sqrt(1 - 1 / count)
    # The largest of independent values is under a value when all are.
    free = [_NORMAL.inv_cdf(level ** (1 / count)) for level in (0.1, 0.9)]
    levels = [_NORMAL.inv_cdf(((n + 0.5) / 400) ** (1 / count)) for n in range(400)]
    varies = pvariance(levels)
    # Without their common average, which moves all of them alike and is not in a share.
    left = math.sqrt(max(1 - 1 / count / varies, 0.0))
    low, high = (usual + (each / apart - usual) * left for each in free)
    return usual, low, high


def _uneven(share: Share, deviation: float) -> list[Share]:
    """Divide instances whose shares differ by chance into those with most, more and fewer.

    The largest of ``n`` such shares is where the normal distribution says it is on average.
    """
    count = max(round(share.count), 1)
    if count == 1:
        return [share]
    places = [_place(i, count) for i in range(1, count + 1)]
    if count <= _MOST:
        groups = [[x] for x in places]
    else:
        quarter = max(round(count / 4), 1)
        groups = [places[:quarter], places[quarter : -1 - quarter] or places[quarter:-1],
                  places[-1 - quarter : -1], places[-1:]]  # fmt: skip
        if sum(map(len, groups)) != count:
            groups = [places[: count // 2], places[count // 2 : -1], places[-1:]]
    weights = [max(1 + deviation * sum(g) / len(g), 0.0) for g in groups]
    total = sum(w * len(g) for w, g in zip(weights, groups, strict=True))
    scale = share.count / count
    return [
        Share(f"{share.key}#{n}", len(g) * scale, share.load * w * len(g) / total, share.fresh)
        for n, (w, g) in enumerate(zip(weights, groups, strict=True))
        if g
    ]


def at_rest(dispatch: Dispatch | None, count: float, rate: float = 0.0) -> list[Share]:
    """Return the shares of ``count`` instances that have been there for long."""
    if dispatch is None or count <= 0:
        return [Share("", count, 1.0)]
    return Spreading(dispatch, count, rate).shares()


def busiest_over(dispatch: Dispatch | None, count: float, rate: float = 0.0) -> float:
    """Return the load of the busiest instance over the average one."""
    if dispatch is None or count <= 0:
        return 1.0
    return max(s.load / s.count for s in at_rest(dispatch, count, rate)) * count
