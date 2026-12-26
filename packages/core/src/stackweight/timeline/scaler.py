"""Autoscaling through time: metrics that arrive late, waits, launches and removals.

A :class:`Scaler` follows one :class:`~stackweight.timeline.rules.Scaling` rule. Each step it is
given the average metric of the instances that are ready and warm; once per period it takes a
reading, which it can only use ``delay`` seconds later, as published metrics are. Enough
readings over the target add instances, which are paid for from their launch and serve
``ready_after`` seconds later.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import NormalDist
from typing import Final, Protocol

from stackweight.timeline.facts import value_of
from stackweight.timeline.rules import Scaling, Step
from stackweight.timeline.schema import HostsDef

__all__ = ["Change", "Hosts", "Room", "Scaler"]

_SMALL: Final = 1e-9
_NORMAL: Final = NormalDist()
_LIKELY: Final = math.log(0.5)


@dataclass(frozen=True, slots=True)
class Change:
    """One change of the number of instances wanted."""

    at: float
    before: float
    after: float
    metric: float


class Room(Protocol):
    """What decides whether a new instance finds a machine to run on."""

    def room(self, now: float, running: float) -> float:
        """Return how many instances fit on the machines that are ready.

        Args:
            now: The time.
            running: Instances that have a place already.
        """
        ...

    def ask(self, now: float, wanted: float) -> None:
        """Start or remove machines so ``wanted`` instances fit."""
        ...


@dataclass(slots=True)
class Hosts:
    """The machines containers run on, added when there is no room for a new one."""

    per_host: float
    count: float
    most: float
    ready_after: float
    launching: deque[tuple[float, float]] = field(default_factory=deque)
    unneeded_since: float | None = None
    fewest: float = 0.0

    @staticmethod
    def of(given: HostsDef) -> Hosts:
        """Build it from the definition."""
        ready = given.ready_after
        return Hosts(
            given.per_host,
            given.count,
            given.max if given.max is not None else given.count,
            ready if ready is not None else value_of("ec2.instance_ready_s"),
            fewest=given.count,
        )

    def room(self, now: float, _running: float) -> float:
        """Return how many containers fit on the machines that are ready."""
        while self.launching and self.launching[0][0] <= now:
            self.count += self.launching.popleft()[1]
        return self.count * self.per_host

    @property
    def paid(self) -> float:
        """Machines paid for: ready or starting."""
        return self.count + sum(n for _, n in self.launching)

    def ask(self, now: float, wanted: float) -> None:
        """Start or remove machines so ``wanted`` containers fit."""
        needed = math.ceil(wanted / self.per_host - _SMALL)
        if needed > self.paid:
            more = min(needed, self.most) - self.paid
            if more > 0:
                ready = now + value_of("cluster_autoscaler.scan_s") + self.ready_after
                self.launching.append((ready, more))
            self.unneeded_since = None
        elif needed < self.count and not self.launching:
            if self.unneeded_since is None:
                self.unneeded_since = now
            elif now - self.unneeded_since >= value_of("cluster_autoscaler.unneeded_s"):
                self.count = max(needed, self.fewest)
                self.unneeded_since = None
        else:
            self.unneeded_since = None


@dataclass(slots=True)
class Scaler:
    """One group's instances through time.

    Attributes:
        rule: How it scales.
        ready_after: Seconds from launch to the first request.
        ready: Instances that serve requests.
        whole: Whether instances come in whole numbers (a table's throughput does not).
        hosts: The machines its containers need.
        changes: Every change of the wanted count.
    """

    rule: Scaling
    ready_after: float
    ready: float
    whole: bool = True
    hosts: Room | None = None
    changes: list[Change] = field(default_factory=list)
    _launching: deque[tuple[float, float]] = field(default_factory=deque)
    _cold: deque[tuple[float, float]] = field(default_factory=deque)
    _placeless: float = 0.0
    _before: float | None = None
    _sum: float = 0.0
    _seconds: float = 0.0
    _counted: float = 0.0
    _pending: deque[tuple[float, float, float]] = field(default_factory=deque)
    _calm: deque[tuple[float, float]] = field(default_factory=deque)
    _over: int = 0
    _under: int = 0
    _last_out: float = -math.inf
    _last_change: float = -math.inf
    _wishes: deque[tuple[float, float]] = field(default_factory=deque)

    @property
    def wanted(self) -> float:
        """Instances wanted: ready, on their way or waiting for a place."""
        return self.ready + sum(n for _, n in self._launching) + self._placeless

    def warm(self, now: float) -> float:
        """Return the ready instances whose figures count in the metric."""
        while self._cold and self._cold[0][0] <= now:
            self._cold.popleft()
        return max(self.ready - sum(n for _, n in self._cold), min(self.ready, 1.0))

    def arrive(self, now: float, step: float = 0.0) -> None:
        """Put the instances that finish starting in the first half of a step into service.

        Those of the second half serve from the next step on, so on average they come on time. The
        same goes for the machines that others wait for.
        """
        self._place(now, step / 2 + _SMALL)
        while self._launching and self._launching[0][0] <= now + step / 2 + _SMALL:
            due, count = self._launching.popleft()
            self.ready += count
            if self.rule.warm_up > self.ready_after:
                self._cold.append((due + self.rule.warm_up - self.ready_after, count))

    def _place(self, now: float, ahead: float = 0.0) -> None:
        """Start the instances that waited for a machine with room, now or ``ahead`` seconds on."""
        if self._placeless <= 0 or self.hosts is None:
            return
        running = self.ready + sum(n for _, n in self._launching)
        fits = max(0.0, min(self._placeless, self.hosts.room(now + ahead, running) - running))
        if fits > 0:
            self._placeless -= fits
            self._launching.append((now + self.ready_after, fits))

    def observe(self, now: float, step: float, metric: float, uneven: float = 0.0) -> None:
        """Take the metric of the step that ends at ``now`` into account.

        Readings are due once a period, whatever the length of a step, and are used the moment
        they come in, not at the end of the step.

        Args:
            now: When the step ends.
            step: Its length.
            metric: The average of the metric.
            uneven: The relative variance of the metric over one second, by chance.
        """
        left, before = step, metric if self._before is None else self._before
        self._before = metric
        count = self.warm(now)
        while left > _SMALL:
            part = min(left, self.rule.period - self._seconds)
            left -= part
            # An instance that came late in the period has worked only for a part of it.
            if count > self._counted > 0:
                self._sum *= self._counted / count
            self._counted = count
            self._sum += metric * part
            self._seconds += part
            if self._seconds + _SMALL < self.rule.period:
                break
            value = self._sum / self._seconds
            if self.rule.metric == "queue":
                # The length of a queue is read off at that moment; the others are averages.
                value = metric + (before - metric) * left / step
            wobble = math.sqrt(uneven / self.rule.period)
            self._pending.append((now - left + self.rule.delay, value, wobble))
            self._sum = self._seconds = self._counted = 0.0
        while self._pending and self._pending[0][0] <= now + _SMALL:
            self._decide(*self._pending.popleft())
        if self.hosts is not None:
            self.hosts.ask(now, self.wanted)

    def _by_chance(self, now: float, value: float, wobble: float) -> bool:
        """Whether a reading has probably been over the target by chance, though the average isn't.

        A few pods that need 50% of their CPU on average need 55% in one quarter of a minute out of
        thirty. One such reading adds a pod, and it stays as long as the rule remembers.
        """
        rule = self.rule
        limit = rule.steps[0].above if rule.target is None else rule.target * (1 + rule.tolerance)
        if wobble <= 0 or not 0 < value < limit:
            return False
        over = 1 - _NORMAL.cdf((limit / value - 1) / wobble)
        self._calm.append((now, math.log1p(-min(over**rule.points_out, 0.999))))
        while self._calm[0][0] <= now - self._remembers * rule.period:
            self._calm.popleft()
        return math.fsum(x for _, x in self._calm) <= _LIKELY

    @property
    def _remembers(self) -> int:
        """How many readings have to be low before instances are removed."""
        return max(round(self.rule.window_in / self.rule.period), self.rule.points_in)

    def _decide(self, now: float, value: float, wobble: float = 0.0) -> None:
        rule = self.rule
        if rule.target is None:
            high = value >= rule.steps[0].above
            low = value < rule.under
        else:
            high = value > rule.target * (1 + rule.tolerance)
            low = value < rule.target * min(rule.scale_in_ratio, 1 - rule.tolerance)
        self._over = self._over + 1 if high else 0
        self._under = self._under + 1 if low else 0
        wish = self._wish(now, value)
        chance = self._by_chance(now, value, wobble)
        if chance:
            wish = max(wish, self._one_over(now))
        if rule.window_in:
            self._wishes.append((now, wish))
            while self._wishes and self._wishes[0][0] < now - rule.window_in:
                self._wishes.popleft()
        current = self.wanted
        if (self._over >= rule.points_out or chance) and now - self._last_out >= rule.cooldown_out:
            after = min(max(wish, current), rule.max)
            if rule.burst_out is not None:
                count, share = rule.burst_out
                periods = max(1.0, 60.0 / rule.period) if rule.period > 15 else 1.0
                after = min(after, current + max(count, current * share) * periods)
            if after > current + _SMALL:
                self._launch(now, after - current)
                self._last_out = self._last_change = now
                self.changes.append(Change(now, current, after, value))
                self._over = 0
                self._calm.clear()
            return
        ready_to_shrink = self._under >= rule.points_in and self.wanted <= self.ready
        if not ready_to_shrink or now - self._last_change < rule.cooldown_in or self._cold:
            return
        floor = max((w for _, w in self._wishes), default=wish) if rule.window_in else wish
        if wobble > 0 and rule.target is not None:
            # Fewer would do for the average, but the highest reading would add some again.
            most = self.warm(now) * value / rule.target * (1 + wobble * _highest(self._remembers))
            most /= 1 + rule.tolerance
            floor = max(floor, math.ceil(most - 1e-6) if self.whole else most)
        after = max(min(floor, current), rule.min)
        if after < current - _SMALL:
            self.ready = after
            self._last_change = now
            self._calm.clear()
            self.changes.append(Change(now, current, after, value))

    def _one_over(self, now: float) -> float:
        """Return the count that a reading just over the target asks for."""
        rule = self.rule
        if rule.target is None:
            return self._wish(now, rule.steps[0].above)
        base = self.warm(now) * (1 + rule.tolerance)
        return math.floor(base + 1e-6) + 1 if self.whole else base

    def _wish(self, now: float, value: float) -> float:
        """Return the count this reading asks for."""
        rule = self.rule
        base = self.warm(now)
        if rule.target is None:
            chosen: Step | None = None
            for step in rule.steps:
                if value >= step.above:
                    chosen = step
            current = self.wanted
            if chosen is not None:
                more = chosen.add
                if chosen.percent:
                    share = current * chosen.percent / 100
                    more = max(1.0, math.floor(share))
                # Instances still starting count, so one breach does not add them twice.
                return max(current, self.ready + more)
            if value < rule.under:
                return current - rule.remove
            return current
        wish = base * value / rule.target
        if abs(value / rule.target - 1) <= rule.tolerance:
            wish = base
        return math.ceil(wish - 1e-6) if self.whole else wish

    def _launch(self, now: float, count: float) -> None:
        if self.hosts is None:
            self._launching.append((now + self.ready_after, count))
            return
        self._placeless += count
        self.hosts.ask(now, self.wanted)
        self._place(now)


@lru_cache(maxsize=256)
def _highest(readings: int) -> float:
    """Return where the highest of some random readings is, in standard deviations (median)."""
    return _NORMAL.inv_cdf(0.5 ** (1 / max(readings, 1)))
