"""One scaling rule through time: its readings, and the count that each of them asks for.

A :class:`Tracker` is given the metric step by step. Once per period it takes a reading, which
can be used ``delay`` seconds later, as published metrics are. It then says whether enough
readings were over or under the target and how many instances would do. What the group makes of
the answers of all its rules is up to :class:`~stackweight.timeline.scaler.Scaler`.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import NormalDist
from typing import Final

from stackweight.timeline.scaling import NEVER, Scaling
from stackweight.timeline.schema import ScalingMetric

__all__ = ["OF_THE_GROUP", "Standing", "Tracker"]

OF_THE_GROUP: Final[frozenset[ScalingMetric]] = frozenset(
    {"response_time", "response_time_p95", "response_time_p99", "queue_age"}
)
"""Metrics that are one figure for the group and no average over its instances."""
_AT_THE_MOMENT: Final[frozenset[ScalingMetric]] = frozenset({"queue", "backlog", "queue_age"})
"""Metrics that are read off at one moment; the others are averages of the period."""
_NOT_WAKING: Final[frozenset[ScalingMetric]] = frozenset({"cpu", "memory"})
"""What cannot start the first instance, because without one there is nothing to measure."""
_SMALL: Final = 1e-9
_NORMAL: Final = NormalDist()
_LIKELY: Final = math.log(0.5)


@dataclass(frozen=True, slots=True)
class Standing:
    """The group when a reading is used.

    Attributes:
        counted: Instances whose figures count in the metric.
        ready: Instances that serve.
        wanted: Those and the ones on their way.
    """

    counted: float
    ready: float
    wanted: float


@dataclass(slots=True)
class Tracker:
    """The readings of one rule.

    Attributes:
        rule: The rule.
        whole: Whether instances come in whole numbers.
        over: Readings in a row that ask for more.
        under: Readings in a row that would do with fewer.
        wish: The count the last reading asks for.
        value: The last reading.
        by_chance: The last reading has probably been over the target, though the average isn't.
        blind: The metric can't be told, so the rule adds nothing and lets nobody remove.
    """

    rule: Scaling
    whole: bool = True
    over: int = 0
    under: int = 0
    wish: float = 0.0
    value: float = 0.0
    by_chance: bool = False
    blind: bool = False
    _wobble: float = 0.0
    _before: float | None = None
    _sum: float = 0.0
    _seconds: float = 0.0
    _counted: float = 0.0
    _pending: deque[tuple[float, float, float, float]] = field(default_factory=deque)
    _calm: deque[tuple[float, float]] = field(default_factory=deque)
    _wishes: deque[tuple[float, float]] = field(default_factory=deque)
    _parts: deque[float] = field(default_factory=deque)
    _panics_until: float = -math.inf

    @property
    def due(self) -> float:
        """When the next reading can be used."""
        return self._pending[0][0] if self._pending else math.inf

    @property
    def is_shared(self) -> bool:
        """Whether the metric is one figure for the whole group."""
        return self.rule.whole_group or self.rule.metric in OF_THE_GROUP

    def take(
        self, now: float, step: float, metric: float | None, uneven: float, count: float
    ) -> None:
        """Take the metric of the step that ends at ``now`` into account.

        Readings are due once a period, whatever the length of a step, and are used the moment
        they come in, not at the end of the step.

        Args:
            now: When the step ends.
            step: Its length.
            metric: The average of the metric; None when it can't be told.
            uneven: The relative variance of the metric over one second, by chance.
            count: The instances whose figures count.
        """
        self.blind = metric is None
        if metric is None:
            self.over = self.under = 0
            self.by_chance = False
            self._pending.clear()
            return
        rule = self.rule
        left, before = step, metric if self._before is None else self._before
        self._before = metric
        while left > _SMALL:
            part = min(left, rule.period - self._seconds)
            left -= part
            # An instance that came late in the period has worked only for a part of it.
            if count > self._counted > 0 and not self.is_shared:
                self._sum *= self._counted / count
            self._counted = count
            self._sum += metric * part
            self._seconds += part
            if self._seconds + _SMALL < rule.period:
                break
            value = self._sum / self._seconds
            if rule.metric in _AT_THE_MOMENT:
                value = metric + (before - metric) * left / step
            if rule.window > rule.period:
                value = self._over_window(value, count)
            wobble = math.sqrt(uneven / max(rule.period, rule.window))
            self._pending.append((now - left + rule.delay, value, wobble, count))
            self._sum = self._seconds = self._counted = 0.0

    def _over_window(self, value: float, count: float) -> float:
        """Return the average of the last ``window`` seconds, of which ``value`` is the end.

        The metric's total is averaged and divided among the instances there are now.
        """
        parts, each = self._parts, 1.0 if self.is_shared else max(count, _SMALL)
        parts.append(value * each)
        if len(parts) > max(round(self.rule.window / self.rule.period), 1):
            parts.popleft()
        return math.fsum(parts) / len(parts) / each

    def read(self, group: Standing) -> None:
        """Use the next reading."""
        now, value, wobble, count = self._pending.popleft()
        rule = self.rule
        if 0 < group.counted < count and not self.is_shared:
            # Some have left since it was taken, in the same step: the others have their work.
            value *= count / group.counted
        self.value, self._wobble = value, wobble
        high, low = self._sides(value)
        self.over = self.over + 1 if high else 0
        self.under = self.under + 1 if low else 0
        self.wish = self._wish(value, group)
        if rule.panic:
            self._panicked(now, group)
            return
        self.by_chance = self._chance(now, value, wobble)
        if self.by_chance:
            self.wish = max(self.wish, self._one_over(group))
        if rule.window_in:
            self._wishes.append((now, self.wish))
            while self._wishes and self._wishes[0][0] <= now - rule.window_in:
                self._wishes.popleft()

    def _panicked(self, now: float, group: Standing) -> None:
        """Count only from the moment a burst asks for many times the instances there are.

        While that lasts, and for some time after, the highest count asked for stands.
        """
        rule, before = self.rule, max((w for _, w in self._wishes), default=0.0)
        if self.wish >= rule.panic * max(group.ready, 1.0) - _SMALL:
            self._panics_until = now + rule.panic_for
        if now > self._panics_until:
            self._wishes.clear()
            self.over, self.wish = 0, 0.0
            return
        self.over, self.wish = rule.points_out, max(self.wish, before)
        self._wishes.clear()
        self._wishes.append((now, self.wish))

    def _sides(self, value: float) -> tuple[bool, bool]:
        """Return whether a reading asks for more and whether fewer would do."""
        rule = self.rule
        if rule.target is None:
            high = bool(rule.steps) and value >= rule.steps[0].above
            return high, value < max((s.under for s in rule.in_steps), default=rule.under)
        within = rule.tolerance if rule.tolerance_in is None else rule.tolerance_in
        high = value > rule.target * (1 + rule.tolerance)
        return high, value < rule.target * min(rule.scale_in_ratio, 1 - within)

    @property
    def seen(self) -> float:
        """The last reading over the figure at which it asks for more; 0 when it never does."""
        rule = self.rule
        if self.blind or not (rule.target or rule.steps):
            return 0.0
        return self.value / max(rule.target or rule.steps[0].above, _SMALL)

    @property
    def pressing(self) -> bool:
        """Whether it asks for more, be it that it has to wait for its cooldown."""
        return self.rule.out_select != "off" and (
            self.by_chance or self.over >= self.rule.points_out
        )

    @property
    def removes(self) -> bool:
        """Whether it ever asks for fewer. One that never does has no say in removing."""
        rule = self.rule
        if rule.panic:
            return False
        some = rule.target is not None or rule.under > 0 or bool(rule.in_steps)
        return some and rule.in_select != "off" and rule.points_in < NEVER

    @property
    def spares(self) -> bool:
        """Whether enough readings say that fewer would do."""
        return not self.blind and self.under >= self.rule.points_in

    def fewest(self, group: Standing) -> float:
        """Return the count that would still do."""
        rule = self.rule
        floor = max((w for _, w in self._wishes), default=self.wish)
        if self._wobble > 0 and rule.target is not None:
            # Fewer would do for the average, but the highest reading would add some again.
            most = 1 + self._wobble * _highest(self._remembers)
            most *= group.counted * self.value / rule.target / (1 + rule.tolerance)
            floor = max(floor, math.ceil(most - 1e-6) if self.whole else most)
        return floor

    def acted(self, *, added: bool) -> None:
        """Start to count again after the group has changed."""
        self._calm.clear()
        if added:
            self.over = 0

    def wakes(self, ready: float, above: float) -> bool:
        """Whether there is work for a first instance."""
        if self._before is None or self.blind or self.rule.metric in _NOT_WAKING:
            return False
        total = self._before * (1.0 if self.is_shared else max(ready, 1.0))
        return total > above

    @property
    def _remembers(self) -> int:
        """How many readings have to be low before instances are removed."""
        return max(round(self.rule.window_in / self.rule.period), self.rule.points_in)

    def _chance(self, now: float, value: float, wobble: float) -> bool:
        """Whether a reading has probably been over the target by chance, though the average isn't.

        A few pods that need 50% of their CPU on average need 55% in one quarter of a minute out of
        thirty. One such reading adds a pod, and it stays as long as the rule remembers.
        """
        rule = self.rule
        if wobble <= 0 or (rule.target is None and not rule.steps):
            return False
        limit = rule.steps[0].above if rule.target is None else rule.target * (1 + rule.tolerance)
        if not 0 < value < limit:
            return False
        over = 1 - _NORMAL.cdf((limit / value - 1) / wobble)
        self._calm.append((now, math.log1p(-min(over**rule.points_out, 0.999))))
        while self._calm[0][0] <= now - self._remembers * rule.period:
            self._calm.popleft()
        return math.fsum(x for _, x in self._calm) <= _LIKELY

    def _one_over(self, group: Standing) -> float:
        """Return the count that a reading just over the target asks for."""
        rule = self.rule
        if rule.target is None:
            return self._wish(rule.steps[0].above, group)
        base = group.counted * (1 + rule.tolerance)
        return math.floor(base + 1e-6) + 1 if self.whole else base

    def _wish(self, value: float, group: Standing) -> float:
        """Return the count a reading asks for."""
        rule = self.rule
        if rule.target is None:
            return self._stepped(value, group)
        ratio = value / rule.target
        within = rule.tolerance
        if ratio < 1 and rule.tolerance_in is not None:
            within = rule.tolerance_in
        wish = group.counted if abs(ratio - 1) <= within else group.counted * value / rule.target
        return math.ceil(wish - 1e-6) if self.whole else wish

    def _stepped(self, value: float, group: Standing) -> float:
        """Return the count that the step rules ask for."""
        rule, current = self.rule, group.wanted
        step = next((s for s in reversed(rule.steps) if value >= s.above), None)
        if step is not None:
            if step.to is not None:
                return max(current, step.to)
            more = step.add
            if step.percent:
                more = max(step.least, math.floor(current * step.percent / 100))
            # Instances still starting count, so one breach does not add them twice.
            return max(current, group.ready + more)
        less = min((s for s in rule.in_steps if value < s.under), key=lambda s: s.under,
                   default=None)  # fmt: skip
        if less is not None:
            if less.to is not None:
                return min(current, less.to)
            fewer = less.remove
            if less.percent:
                fewer = max(less.least, math.floor(current * less.percent / 100))
            return current - fewer
        return current - rule.remove if value < rule.under else current


@lru_cache(maxsize=256)
def _highest(readings: int) -> float:
    """Return where the highest of some random readings is, in standard deviations (median)."""
    return _NORMAL.inv_cdf(0.5 ** (1 / max(readings, 1)))
