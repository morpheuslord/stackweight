"""The provisioned throughput of a table, which auto scaling changes with ``UpdateTable``.

A table differs from a group of machines in four things. Its metric counts the units consumed, not a
share per instance. A change takes minutes in both directions, and the table takes no other one
meanwhile. And it may only be made smaller a few times: four at first, one more each hour.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.scaler import Scaler
from stackweight.timeline.stands import Change
from stackweight.timeline.tracker import Tracker

__all__ = ["Decreases", "TableScaler"]

_SMALL: Final = 1e-9
_HOUR: Final = 3600.0


@dataclass(slots=True)
class Decreases:
    """How many times a table may still be made smaller; its reads and writes share them.

    Four are there at first and one more comes each hour, up to four. That all four are back at
    midnight UTC is left out: a table that uses them up gains three a day by it.
    """

    left: float = field(default_factory=lambda: value_of("dynamodb.decreases"))
    since: float = -math.inf

    def there(self, now: float) -> bool:
        """Return whether there is one at a moment."""
        most = value_of("dynamodb.decreases")
        if self.since > -math.inf:
            self.left = min(self.left + (now - self.since) / _HOUR, most)
        self.since = now
        return self.left >= 1 - _SMALL

    def take(self) -> None:
        """Use one."""
        self.left -= 1


@dataclass(slots=True)
class TableScaler(Scaler):
    """The throughput of one table through time, for its reads or its writes.

    Attributes:
        decreases: What is left of the changes that make it smaller.
    """

    decreases: Decreases = field(default_factory=Decreases)
    _falls: tuple[float, float] | None = None

    @property
    def wanted(self) -> float:
        """The units asked for."""
        if self._falls is not None:
            return self._falls[1]
        return self.ready + sum(n for _, _, n in self._launching)

    @property
    def paid(self) -> float:
        """The units that are paid for: those there are."""
        return self.ready

    @property
    def is_moving(self) -> bool:
        """Whether a change is under way, or a rule is about to ask for one."""
        return self._falls is not None or Scaler.is_moving.__get__(self)

    def arrive(self, now: float, step: float = 0.0) -> None:
        """Let the change that ends in the first half of a step count."""
        self._settle(now + step / 2)
        Scaler.arrive(self, now)

    def _settle(self, now: float) -> None:
        if self._falls is not None and self._falls[0] <= now + _SMALL:
            self.ready, self._falls = self._falls[1], None
        while self._launching and self._launching[0][0] <= now + _SMALL:
            self.ready += self._launching.pop(0)[2]

    def _set(
        self, now: float, count: float, metric: float, why: str, label: str = "", *,
        chance: bool = False,
    ) -> None:  # fmt: skip
        count, current = math.ceil(count - 1e-6), self.wanted
        if abs(count - current) <= _SMALL:
            return
        if count < current:
            if not self.decreases.there(now):
                return
            self.decreases.take()
        self._pay(now)
        self._settle(now)
        self._launching.clear()
        self._falls = None
        if count > self.ready:
            self._launching.append((now + self.ready_after, now, count - self.ready))
        elif count < self.ready:
            self._falls = (now + self.ready_after, count)
        self.changes.append(Change(now, current, count, metric, why, chance, label))

    def _decide(self, now: float, reading: Sequence[Tracker]) -> None:
        busy = self._falls[0] if self._falls is not None else None
        busy = self._launching[0][0] if self._launching else busy
        if busy is not None and busy > now + _SMALL:
            return
        changes, last = len(self.changes), self._last_change
        Scaler._decide(self, now, reading)
        if len(self.changes) == changes:  # no decrease was left, so nothing has to be waited for
            self._last_change = last
