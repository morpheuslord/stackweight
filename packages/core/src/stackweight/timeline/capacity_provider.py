"""The machines under ECS tasks that a capacity provider adds and removes by itself.

ECS works out how many instances its tasks need, those that wait included, and publishes that over
the number there are as ``CapacityProviderReservation``. Target tracking on the Auto Scaling group
keeps it at the provider's target: at 100% every instance has a task and a new one waits for a
machine, at 80% a fifth of the machines stand ready. New machines count once their warm-up is
over, and machines go after a quarter of an hour with fewer needed.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Final

from stackweight.timeline.billed import Bill
from stackweight.timeline.facts import value_of
from stackweight.timeline.stands import Change, Stand

__all__ = ["ManagedHosts", "ManagedScaling", "TaskShare"]

_SMALL: Final = 1e-9


@dataclass(frozen=True, slots=True)
class ManagedScaling:
    """What the code says about the machines under a service's tasks.

    Attributes:
        group: The Auto Scaling group.
        count: Its instances at the start.
        fewest: Its minimum.
        most: Its maximum.
        per_host: Tasks of the service that fit on one instance.
        ready_after: Seconds from launch until an instance takes tasks.
        target: The share of the instances that tasks should fill, up to 1.
        least_step: Instances added at a time at the least.
        most_step: The same at the most.
        warm_up: Seconds after a launch before more are added.
    """

    group: str
    count: float
    fewest: float
    most: float
    per_host: float
    ready_after: float
    target: float = 1.0
    least_step: float = 1.0
    most_step: float = 10_000.0
    warm_up: float = 300.0

    @property
    def moves(self) -> bool:
        """Whether its number can change."""
        return self.most > self.fewest


@dataclass(slots=True)
class ManagedHosts:
    """The machines of one capacity provider through time, shared by its services."""

    rule: ManagedScaling
    count: float = 0.0
    wanted: dict[int, float] = field(default_factory=dict)
    changes: list[Change] = field(default_factory=list)
    _launching: deque[tuple[float, float]] = field(default_factory=deque)
    _warm_at: float = -math.inf
    _looks: float = -math.inf
    _fewer_since: float | None = None
    _bill: Bill = field(default_factory=Bill)

    def __post_init__(self) -> None:
        """Start with the instances the group has."""
        self.count = max(self.count, self.rule.count)

    @property
    def paid(self) -> float:
        """Instances paid for: ready or starting."""
        return self.count + sum(n for _, n in self._launching)

    @property
    def stand(self) -> Stand:
        """How many of its instances are where."""
        return Stand(self.rule.fewest, self.rule.most, self.count, self.paid - self.count)

    def bill(self, now: float) -> tuple[float, float]:
        """Return what is paid for since the last call: the most at a moment, and the sum."""
        self._bill.pay(now, self.paid)
        return self._bill.take(self.paid)

    @property
    def needed(self) -> float:
        """Instances that the tasks of every service need."""
        return float(math.ceil(math.fsum(self.wanted.values()) - 1e-6))

    def ready(self, now: float) -> float:
        """Return the instances that take tasks by now."""
        while self._launching and self._launching[0][0] <= now:
            self.count += self._launching.popleft()[1]
        return self.count

    def look(self, now: float) -> None:
        """Let the group follow what is needed, at most once a minute."""
        period = value_of("ecs.managed_period_s")
        if now < self._looks + period - _SMALL:
            return
        self._looks = now
        self.ready(now)
        self._bill.pay(now, self.paid)
        there, rule = self.paid, self.rule
        filled = float(math.ceil(self.needed / rule.target - 1e-6))
        aim = min(max(filled, rule.fewest), rule.most)
        if aim > there + _SMALL:
            self._fewer_since = None
            if now < self._warm_at:
                return
            more = min(max(aim - there, rule.least_step), rule.most_step)
            if there <= 0:  # nothing says how large they are, so two come first
                more = 2.0
            more = min(more, rule.most - there)
            if more > 0:
                self._launching.append((now + rule.ready_after, more))
                self.changes.append(Change(now, there, there + more, 0.0, "tasks"))
                self._warm_at = now + rule.warm_up
            return
        if aim >= there - _SMALL:
            self._fewer_since = None
            return
        if self._fewer_since is None:
            self._fewer_since = now
        if now - self._fewer_since >= value_of("ecs.managed_in_s") - _SMALL:
            # Only empty instances go, no more than half of all in a minute.
            left = max(aim, math.ceil(there / 2))
            before, self.count = self.count, max(self.count - (there - left), 0.0)
            if self.count < before:
                gone = before - self.count
                self.changes.append(Change(now, there, there - gone, 0.0, "idle"))


@dataclass(slots=True)
class TaskShare:
    """The part of a provider's machines that one service has its tasks on."""

    hosts: ManagedHosts
    pool: int
    per_host: float

    def room(self, now: float, _running: float) -> float:
        """Return how many of its tasks fit beside those of the other services."""
        others = math.fsum(n for p, n in self.hosts.wanted.items() if p != self.pool)
        free = max(self.hosts.ready(now) - others, 0.0)
        return float(math.floor(free * self.per_host + 1e-6))

    def ask(self, now: float, wanted: float) -> None:
        """Say how many tasks the service wants, waiting ones included."""
        self.hosts.wanted[self.pool] = wanted / self.per_host
        self.hosts.look(now)
