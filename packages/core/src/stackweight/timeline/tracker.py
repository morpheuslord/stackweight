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

from stackweight.timeline.distribution import gamma_share
from stackweight.timeline.scaling import NEVER, Scaling
from stackweight.timeline.schema import ScalingMetric

__all__ = ["OF_THE_GROUP", "Standing", "Tracker"]

OF_THE_GROUP: Final[frozenset[ScalingMetric]] = frozenset(
    {"response_time", "response_time_p95", "response_time_p99", "queue_age"}
)
"""Metrics that are one figure for the group and no average over its instances."""
_AT_THE_MOMENT: Final[frozenset[ScalingMetric]] = frozenset({"queue", "backlog", "queue_age"})
"""Metrics that are read off at one moment; the others are averages of the period."""
_LIKE_A_QUEUE: Final[frozenset[ScalingMetric]] = frozenset(
    {*_AT_THE_MOMENT, "waiting", "response_time", "response_time_p95", "response_time_p99"}
)
"""Metrics that grow with a queue and not with the load."""
_NOT_WAKING: Final[frozenset[ScalingMetric]] = frozenset({"cpu", "memory"})
"""What cannot start the first instance, because without one there is nothing to measure."""
_SMALL: Final = 1e-9
_ONE_CLOCK: Final = 0.4
_TWO_CLOCKS: Final = 1 - math.sqrt(0.2)
"""What nine of ten moments are before, as a share of a period from the middle: any moment of one
period, and the sum of two such."""
_NORMAL: Final = NormalDist()
_SELDOM: Final = -math.log(0.9)
"""How many of something are due on average when one of ten times there is one."""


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


def notices_within(rule: Scaling) -> float:
    """Return by how many seconds a rule notices a load earlier or later in eight of ten cases.

    A metric is read once a period, so the reading that shows a rise comes at any moment of one, 0.4
    of it before or after the middle. A control loop looks by a clock of its own at what another one
    has read. Eight of ten sums of two such moments are within 0.55 of a period.
    """
    return (_TWO_CLOCKS if rule.looks_again else _ONE_CLOCK) * rule.period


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
        phase: The share of a period that has passed when it starts; 0 when the moments of its
            readings are known.
        practised: New instances have worked for a while when their figures begin to count.
        luck: By how much its readings come later than on average, from -1 to 1: the earliest that
            one of ten times beats, and the latest. So does one that is high by chance.
        steady: No reading of an even load is high by chance any more.
    """

    rule: Scaling
    whole: bool = True
    over: int = 0
    under: int = 0
    wish: float = 0.0
    value: float = 0.0
    by_chance: bool = False
    blind: bool = False
    phase: float = 0.0
    practised: bool = False
    luck: float = 0.0
    steady: bool = False
    _recent: deque[float] = field(default_factory=deque)
    _wobble: float = 0.0
    _before: float | None = None
    _seen: float = 0.0
    _sum: float = 0.0
    _seconds: float = 0.0
    _counted: float = 0.0
    _at_first: float = math.inf
    _moved: bool = False
    _pending: deque[tuple[float, float, float, float]] = field(default_factory=deque)
    _calm: float = 0.0
    _runs: list[float] = field(default_factory=list)
    _likely: float = 0.0
    _is_low: bool = False
    _wishes: deque[tuple[float, float]] = field(default_factory=deque)
    _parts: deque[float] = field(default_factory=deque)
    _panics_until: float = -math.inf

    @property
    def due(self) -> float:
        """When the next reading can be used."""
        return self._pending[0][0] if self._pending else math.inf

    @property
    def _delay(self) -> float:
        """Seconds after which a reading can be used.

        A load doesn't rise when a platform looks, so ``luck`` moves it (:func:`notices_within`).
        """
        rule = self.rule
        if not self.luck or self.phase <= 0:
            return rule.delay
        return max(rule.delay + self.luck * notices_within(rule), 0.0)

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
        if self._before is None:
            self._seconds = self.phase * rule.period
            self._sum = metric * self._seconds
            self._seen = metric
        left, before = step, metric if self._before is None else self._before
        self._before = metric
        seen, self._seen = self._seen, self._shows(metric, step)
        passes = seen <= self._limit < self._seen and self.over == 0 and not self._moved
        # What a control loop reads at one moment is there or not when it looks, whenever it came.
        by_moments = rule.looks_again and rule.metric in _AT_THE_MOMENT
        if passes and self.phase > 0 and step < rule.period and not by_moments:
            # Nobody knows where in a period the metric passes its limit. On average half of the
            # period is over then, wherever the last one began.
            until = self._sum / self._seconds if self._seconds > 0 else before
            self._seconds = rule.period / 2
            averaged = rule.metric not in _AT_THE_MOMENT and rule.average_out <= rule.period
            if rule.looks_again or averaged:
                # The first average that is over the limit is one that has enough of the higher load
                # in it.
                self._seconds *= 1 - min(2 * (self._limit - until) / (metric - until), 1.0)
            self._sum = until * self._seconds
            self._moved = True  # only once, or a metric around its limit would never be read
        while left > _SMALL:
            part = min(left, rule.period - self._seconds)
            left -= part
            if self._sum == self._seconds == 0:
                self._at_first = count
            # An instance that came late in the period has worked only for a part of it.
            # What a table consumed stays the same when it is made smaller too. And AWS removes no
            # more because of the seconds in which there were more: that would be a swing.
            each = not self.is_shared and rule.metric not in _LIKE_A_QUEUE
            late = not self.practised and each
            holds = rule.scale_in_ratio < 1 and each
            fewer = self._counted > count > 0 and (not self.whole or holds)
            joined = count > self._counted > 0
            # Who joins does so in the middle of a step on average, when this period may be over.
            if not joined or part > step / 2 or part == left:
                if (late and joined) or fewer:
                    self._sum *= self._counted / count
                self._counted = count
            self._sum += metric * part
            self._seconds += part
            if self._seconds + _SMALL < rule.period:
                break
            value = self._sum / self._seconds
            if rule.metric in _AT_THE_MOMENT:
                value = metric + (before - metric) * left / step
            # Who joined too late for this reading is not in it: its average is of those before.
            there = self._counted
            if rule.window > rule.period:
                value = self._over_window(value, there)
            wobble = math.sqrt(uneven / max(rule.period, rule.window))
            # A pod counts once a whole window of its CPU is there: it served when this one began.
            told = min(there, self._at_first) if rule.settles and rule.metric == "cpu" else there
            self._pending.append((now - left + self._delay, value, wobble, told))
            self._sum = self._seconds = self._counted = 0.0
            self._moved = False

    def _shows(self, metric: float, step: float) -> float:
        """Return what a reading would say at the end of a step, over its window if it has one."""
        period, window = self.rule.period, round(self.rule.average_out / self.rule.period)
        if window < 2:
            return metric
        kept = [*self._recent, *(value for _, value, _, _ in self._pending)]
        if len(kept) < window:
            return metric
        since = min(self._seconds + step, period)
        now = self._sum + metric * (since - self._seconds)
        oldest = kept[-window] * (period - since)
        return (math.fsum(kept[1 - window :]) * period + now + oldest) / (window * period)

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
        if not self.whole and group.wanted > 0:  # so many units, whatever the table has by now
            value, count = value * count / group.wanted, group.wanted
            group = Standing(count, count, count)
        if rule.looks_again and not rule.whole_group and group.ready > 0:
            # It adds up the figures of single instances. Who came since then has none yet.
            group = Standing(count, group.ready, group.wanted)
        elif rule.target is not None and value < rule.target:
            # What was removed since then has not made the others any busier in it.
            group = Standing(max(count, group.counted), group.ready, group.wanted)
        out, into = self._averaged(value)
        if rule.average_out > rule.period:
            wobble *= math.sqrt(rule.period / rule.average_out)
        self.value, self._wobble = value, wobble = out if out is not None else value, wobble
        high = out is not None and self._sides(out)[0]
        low = into is not None and self._sides(into)[1]
        self.over = self.over + 1 if high else 0
        self.under = self.under + 1 if low else 0
        self.wish = self._wish(into if low and into is not None else value, group)
        self._note_low(into, wobble, low=low, acts=self.wish < group.wanted - _SMALL)
        if rule.panic:
            self._panicked(now, group)
            return
        self.by_chance = self._chance(value, wobble)
        if self.by_chance:
            self.wish = max(self.wish, self._one_over(group))
        if rule.window_in:
            # Only a wish that no later one is above can become the highest of the window.
            while self._wishes and self._wishes[-1][1] <= self.wish:
                self._wishes.pop()
            self._wishes.append((now, self.wish))
            while self._wishes[0][0] <= now - rule.window_in + 1e-6:
                self._wishes.popleft()

    @property
    def _limit(self) -> float:
        """The figure over which it asks for more."""
        rule = self.rule
        if rule.target is None:
            return rule.steps[0].above if rule.steps else math.inf
        return rule.target * (1 + rule.tolerance)

    def _averaged(self, value: float) -> tuple[float | None, float | None]:
        """Return a reading as the rule sees it when adding and when removing.

        That is the average of its window, or None before the window is full.
        """
        rule = self.rule
        if not (rule.average_out or rule.average_in):
            return value, value
        out, into = (max(round(n / rule.period), 1) for n in (rule.average_out, rule.average_in))
        self._recent.append(value)
        while len(self._recent) > max(out, into):
            self._recent.popleft()
        kept = list(self._recent)
        return tuple(  # type: ignore[return-value]
            math.fsum(kept[-n:]) / n if len(kept) >= n else None for n in (out, into)
        )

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
            return high, value < self._low_limit
        return value > rule.target * (1 + rule.tolerance), value < self._low_limit

    @property
    def _low_limit(self) -> float:
        """The figure under which fewer would do."""
        rule = self.rule
        if rule.target is None:
            return max((s.under for s in rule.in_steps), default=rule.under)
        within = rule.tolerance if rule.tolerance_in is None else rule.tolerance_in
        return rule.target * min(rule.scale_in_ratio, 1 - within)

    @property
    def seen(self) -> float:
        """The last reading over the figure at which it asks for more; 0 when it never does."""
        rule = self.rule
        if self.blind or not (rule.target or rule.steps):
            return 0.0
        return self.value / max(rule.target or rule.steps[0].above, _SMALL)

    @property
    def runs_away(self) -> bool:
        """Whether its metric is as long as a queue, which one long step can carry far away."""
        return self.rule.metric in _LIKE_A_QUEUE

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
        if self._wobble > 0 and self.rule.points_in > 1:
            return not self.blind and self._is_low and self._likely >= 0.5
        return not self.blind and self.under >= self.rule.points_in

    def _note_low(
        self, value: float | None, wobble: float, *, low: bool, acts: bool
    ) -> None:  # fmt: skip
        """Work out how likely enough readings in a row have been low by now.

        An average just under the limit has readings over it, and each of them starts the count
        again. So fifteen in a row take much longer than fifteen readings. Those that were there
        before count only if the rule had removed something then (``acts``).
        """
        needed = self.rule.points_in
        if needed <= 1 or needed >= NEVER:
            return
        chance = float(low)
        if value is not None and value > 0 and wobble > 0:
            chance = 1 - _tail(wobble, self._low_limit / value)
        runs = self._runs or [1.0] + [0.0] * (needed - 1)
        self._likely = self._likely * (1.0 if acts and chance >= 0.5 else chance)
        self._likely += runs[-1] * chance
        longer = [n * chance for n in runs[:-1]]
        self._runs = [max(1 - self._likely - math.fsum(longer), 0.0), *longer]
        self._is_low = chance >= 0.5

    def fewest(self, group: Standing) -> float:
        """Return the count that would still do."""
        rule = self.rule
        floor = self._wishes[0][1] if self._wishes else self.wish
        if self._wobble > 0 and rule.target is not None and rule.window_in:
            # Fewer would do for the average, but the highest reading would add some again.
            most = 1 + self._wobble * _highest(self._remembers)
            most *= group.counted * self.value / rule.target / (1 + rule.tolerance)
            floor = max(floor, math.ceil(most - 1e-6) if self.whole else most)
        return floor

    @property
    def _due_by_chance(self) -> float:
        """How many high readings are due on average when the first one comes."""
        return -math.log(0.5 - 0.4 * self.luck) if self.luck else 1.0

    @property
    def may_be_due(self) -> bool:
        """Whether one of ten times one would have been high by chance since the last change."""
        return self._calm >= _SELDOM

    def acted(self) -> None:
        """Count the chance of a high reading anew after the group has changed.

        The readings themselves go on. An alarm that stays on acts once a minute, and whether that
        adds anything is up to the cooldown and the warm-up.
        """
        self._calm = 0.0

    def wakes(self, ready: float, above: float) -> bool:
        """Whether there is work for a first instance."""
        if self._before is None or self.blind or self.rule.metric in _NOT_WAKING:
            return False
        total = self._before * (1.0 if self.is_shared else max(ready, 1.0))
        return total > above

    @property
    def _remembers(self) -> int:
        """How many readings have to be low before instances are removed."""
        rule = self.rule
        lasts = max(rule.window_in, rule.average_in)
        return max(round(lasts / rule.period), rule.points_in)

    def _chance(self, value: float, wobble: float) -> bool:
        """Whether a reading has probably been over the target by chance, though the average isn't.

        A few pods that need 50% of their CPU on average need 55% in one quarter of a minute out of
        thirty. One such reading adds a pod, and it stays as long as the rule remembers. It comes
        when as many are due on average, counted from the last change.
        """
        rule = self.rule
        if wobble <= 0 or (rule.target is None and not rule.steps):
            return False
        limit = self._limit
        if not 0 < value <= limit:
            return False
        # Sums of work of any size lean to the high side, so more of them are far above the average.
        over = _tail(wobble, limit / value)
        if over <= 0:
            return False
        over = min(over, 0.999)
        together = rule.average_out / rule.period
        if together > 1:
            # Averages of windows that overlap are not one chance each, but one moves over the limit
            # more often than the windows follow each other when that is far away.
            far = -_NORMAL.inv_cdf(over)
            over *= max(1 / together, min(far / math.sqrt(math.pi * together), 1.0))
        # So many in a row come later than one of so many times: a run of them is told once.
        row = over**rule.points_out
        self._calm -= math.log1p(-row * (1 - over) / (1 - row))
        if self.steady or self._calm < self._due_by_chance:
            return False
        self._calm = 0.0
        return True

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
        # A control loop takes those that start as if they did nothing yet, and leaves the count
        # when the rest is close enough to the target for all of them.
        needed, starting = ratio * group.counted, group.wanted > group.counted
        if ratio > 1 and rule.window_in and starting and needed <= group.wanted * (1 + within):
            return min(math.ceil(needed - 1e-6), group.wanted)
        wish = group.counted if abs(ratio - 1) <= within else group.counted * value / rule.target
        if rule.crowded is not None and rule.metric == "cpu" and value > rule.crowded[0]:
            wish = min(wish, group.counted * (1 + rule.crowded[1]))
        return math.ceil(wish - 1e-6) if self.whole else wish

    def _stepped(self, value: float, group: Standing) -> float:
        """Return the count that the step rules ask for."""
        rule, current = self.rule, group.wanted
        there = current if rule.cooldown_all or rule.simple else group.counted
        step = next((s for s in reversed(rule.steps) if value >= s.above), None)
        if step is not None:
            if step.to is not None:
                return max(current, step.to)
            more = step.add
            if step.percent:
                more = max(step.least, math.floor(there * step.percent / 100))
            # What the last breach added is a part of what this one asks for, until its
            # instances count. Azure has only its cooldown for that.
            return max(current, there + more)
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


@lru_cache(maxsize=4096)
def _tail(deviation: float, limit: float) -> float:
    """Return the chance that a gamma figure that is 1 on average is over a limit."""
    return 1 - gamma_share(1.0, deviation * deviation, limit)
