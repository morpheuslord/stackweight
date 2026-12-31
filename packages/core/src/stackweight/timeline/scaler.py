"""Autoscaling through time: rules, bounds, plans, waits, launches and removals.

A :class:`Scaler` follows the :class:`~stackweight.timeline.scaling.Scaling` of one group. Each
step it is given the metric of each rule (:class:`~stackweight.timeline.tracker.Tracker`). The
rule that asks for most adds instances, which are paid for from their launch and serve
``ready_after`` seconds later. Instances are removed when every rule that has a say in it could do
with fewer, never faster than the group's limits allow. Plans change the bounds by the clock
(:mod:`stackweight.timeline.calendar`), a forecast starts instances ahead of the load, a warm
pool shortens their start, and a group without work may go to zero.
"""

from __future__ import annotations

import math
from bisect import insort
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, NamedTuple, Protocol

from stackweight.timeline.billed import Bill
from stackweight.timeline.calendar import Agenda, Turn
from stackweight.timeline.facts import value_of
from stackweight.timeline.scaling import Scaling, WarmPool
from stackweight.timeline.schema import HostsDef
from stackweight.timeline.stands import Change, Stand
from stackweight.timeline.tracker import Standing, Tracker

__all__ = ["Hosts", "Room", "Scaler", "Watch"]

_SMALL: Final = 1e-9
_HOUR: Final = 3600.0
_SELDOM: Final = 0.1
"""The share of the time from which a group is told to be at a count now and then."""
_AFTER_S: Final = 300.0
"""How long after a change the length of a queue is looked at closely."""


class Watch(NamedTuple):
    """What a group's scaling makes of one step.

    Attributes:
        low: The fewest instances it may have then.
        high: The most.
        asks: The count its rules ask for, more than ``high`` when that holds it back.
        metric: The metric of the rule that is closest to adding instances, or furthest past it.
        seen: That metric over the figure at which instances are added.
    """

    low: float
    high: float
    asks: float
    metric: str
    seen: float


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
    changes: list[Change] = field(default_factory=list)
    _bill: Bill = field(default_factory=Bill)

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

    @property
    def stand(self) -> Stand:
        """How many of them are where."""
        return Stand(self.fewest, self.most, self.count, self.paid - self.count)

    def bill(self, now: float) -> tuple[float, float]:
        """Return what is paid for since the last call, as :meth:`Scaler.bill`."""
        self._bill.pay(now, self.paid)
        return self._bill.take(self.paid)

    def ask(self, now: float, wanted: float) -> None:
        """Start or remove machines so ``wanted`` containers fit."""
        needed = math.ceil(wanted / self.per_host - _SMALL)
        self._bill.pay(now, self.paid)
        if needed > self.paid:
            more = min(needed, self.most) - self.paid
            if more > 0:
                ready = now + value_of("cluster_autoscaler.scan_s") + self.ready_after
                self.changes.append(Change(now, self.paid, self.paid + more, 0.0, "tasks"))
                self.launching.append((ready, more))
            self.unneeded_since = None
        elif needed < self.count and not self.launching:
            if self.unneeded_since is None:
                self.unneeded_since = now
            elif now - self.unneeded_since >= value_of("cluster_autoscaler.unneeded_s"):
                left = max(needed, self.fewest)
                if left < self.count:
                    self.changes.append(Change(now, self.count, left, 0.0, "idle"))
                self.count = left
                self.unneeded_since = None
        else:
            self.unneeded_since = None


@dataclass(slots=True)
class _Pool:
    """Instances that wait beside the group, prepared ahead."""

    rule: WarmPool
    ready_after: float
    there: float = 0.0
    filling: deque[tuple[float, float]] = field(default_factory=deque)

    def size(self, wanted: float) -> float:
        """Return how many it should hold beside ``wanted`` instances of the group."""
        rule = self.rule
        return max(rule.size, 0.0 if rule.prepared is None else rule.prepared - wanted)

    def arrive(self, now: float) -> None:
        """Take in the instances that are prepared by now."""
        while self.filling and self.filling[0][0] <= now:
            self.there += self.filling.popleft()[1]

    def fill(self, now: float, wanted: float) -> None:
        """Prepare more instances, or stop those that are too many."""
        coming = sum(n for _, n in self.filling)
        more = self.size(wanted) - self.there - coming
        if more > _SMALL:
            self.filling.append((now + self.ready_after, more))
        elif more < -_SMALL:
            self.there = max(0.0, self.there + more)

    @property
    def paid(self) -> float:
        """What it costs, in instances: those being prepared run and cost all of their price."""
        return self.there * self.rule.paid + sum(n for _, n in self.filling)


@dataclass(slots=True)
class _Diary:
    """The load of each hour, from which a forecast tells that of the same hour next time.

    Attributes:
        every: Seconds after which the load repeats; 0 when it is not known to.
        offset: Seconds into an hour of the clock at the simulation's second 0.
    """

    every: float = 0.0
    offset: float = 0.0
    hours: dict[int, tuple[float, float]] = field(default_factory=dict)

    def note(self, now: float, seconds: float, total: float) -> None:
        """Add ``seconds`` of a load, in instances at their target, that end at ``now``."""
        hour = math.floor((now - seconds / 2 + self.offset) / _HOUR)
        load, long = self.hours.get(hour, (0.0, 0.0))
        self.hours[hour] = (load + total * seconds, long + seconds)

    def expects(self, moment: float) -> float:
        """Return the instances that the hour of ``moment`` needs; 0 when nothing is known."""
        hour = math.floor((moment + self.offset) / _HOUR + _SMALL)
        if self.every > 0:
            found = self.hours.get(hour - round(self.every / _HOUR))
        else:  # nobody foresees what happens once, so the days before were like the start
            found = self.hours.get(math.floor(self.offset / _HOUR) - 1)
        return found[0] / found[1] if found is not None and found[1] > 0 else 0.0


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
        interrupted: The instances a provider took away, and at once started again.
        drain: Seconds an instance that leaves finishes its requests and is still paid for.
        agenda: Its plans, laid over the simulation.
        repeats: Seconds after which the load repeats, for a forecast; 0 when it doesn't.
        admits: The last seconds of ``ready_after``, in which a balancer checks an instance.
        phase: The share of a period that has passed when a rule begins to read. Nothing ties
            its readings to the clock, so half of one is what there is on average.
        luck: How much later than on average the readings come (:class:`Tracker`).
    """

    rule: Scaling
    ready_after: float
    ready: float
    whole: bool = True
    hosts: Room | None = None
    changes: list[Change] = field(default_factory=list)
    interrupted: list[Change] = field(default_factory=list)
    drain: float = 0.0
    agenda: Agenda = field(default_factory=Agenda)
    repeats: float = 0.0
    admits: float = 0.0
    phase: float = 0.0
    luck: float = 0.0
    asleep: bool = False
    _trackers: list[Tracker] = field(default_factory=list)
    _profiles: dict[int, list[Tracker]] = field(default_factory=dict)
    _active: dict[int, float] = field(default_factory=dict)
    _turns: deque[Turn] = field(default_factory=deque)
    _low: float = 0.0
    _high: float = 0.0
    _raised: float = 0.0
    _foreseen: float = 0.0
    _launching: list[tuple[float, float, float]] = field(default_factory=list)
    _cold: list[tuple[float, float, float]] = field(default_factory=list)
    _leaving: deque[tuple[float, float]] = field(default_factory=deque)
    _placeless: float = 0.0
    _lucky: bool = False
    _leans: bool = False
    _now: float = -math.inf
    _last_out: float = -math.inf
    _last_change: float = -math.inf
    _last_active: float | None = None
    _asked: deque[tuple[float, float]] = field(default_factory=deque)
    _events: deque[tuple[float, float]] = field(default_factory=deque)
    _added: deque[tuple[float, float]] = field(default_factory=deque)
    _pool: _Pool | None = None
    _bill: Bill = field(default_factory=Bill)
    _diaries: dict[int, _Diary] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Start with the bounds and the plans that hold at the first moment."""
        rule = self.rule
        self._low, self._high = rule.min, rule.max
        self._trackers = self._track(rule)
        zero = self.agenda.into_hour
        self._diaries = {
            n: _Diary(self.repeats, zero)
            for n, t in enumerate(self._trackers)
            if t.rule.forecast is not None and t.rule.aim
        }
        for turn in self.agenda.before:
            self._note(turn)
            if not rule.acts:  # nothing removes what one added when the next has a lower minimum
                self.ready = min(max(self.ready, self.bounds[0]), self.bounds[1])
        self._turns.extend(self.agenda.turns)
        if self.agenda.before:
            low, high = self.bounds
            last = self.agenda.before[-1]
            count = self.agenda.plans[last.plan].count if last.starts else None
            self.ready = min(max(count if count is not None else self.ready, low), high)
        if rule.warm_pool is not None:
            self._pool = _Pool(rule.warm_pool, self.ready_after)
            self._pool.there = self._pool.size(self.ready)

    def _track(self, rule: Scaling) -> list[Tracker]:
        """Follow each rule. One with a warm-up shorter than the start leaves nobody out."""
        starts = self.ready_after
        return [
            Tracker(r, self.whole, phase=self.phase, luck=self.luck,
                    practised=self._counts_from(r, starts, 0.0) > starts
                    or (r.settles > 0 and r.metric == "cpu"))
            for r in _followed(rule)
        ]  # fmt: skip

    # What it is made of -------------------------------------------------------------------------

    @property
    def rules(self) -> tuple[Scaling, ...]:
        """The rules it follows now, in the order :meth:`observe` takes their metrics."""
        return tuple(t.rule for t in self._followed)

    @property
    def _followed(self) -> list[Tracker]:
        """The trackers of the rules that count now: those of a profile, or the group's own."""
        if not self._active:
            return self._trackers
        profile = self._profile
        rules = self.agenda.plans[profile].rules if profile is not None else None
        if profile is None or rules is None:
            return self._trackers
        if profile not in self._profiles:
            self._profiles[profile] = self._track(rules)
        return self._profiles[profile]

    @property
    def _profile(self) -> int | None:
        """The plan that takes the place of the group's bounds: with a date first, then the last."""
        if not self._active:
            return None
        plans = self.agenda.plans
        found = [i for i in self._active if plans[i].max is not None]
        return max(found, key=lambda i: (bool(plans[i].once), self._active[i]), default=None)

    @property
    def _floor(self) -> float:
        """The instances that plans without a maximum ask for now."""
        if not self._active:
            return 0.0
        plans = self.agenda.plans
        mins = (plans[i].min or 0.0 for i in self._active if plans[i].max is None)
        return max(mins, default=0.0)

    @property
    def bounds(self) -> tuple[float, float]:
        """The fewest and the most instances now."""
        low, high = self._planned
        return low, max(high, self._raised)

    @property
    def _planned(self) -> tuple[float, float]:
        """The bounds of the code and its plans, without what a forecast adds to the maximum."""
        low, high = self._low, self._high
        if not self._active and self.rule.idle is None:
            return min(low, high), high
        profile = self._profile
        if profile is not None:
            plan = self.agenda.plans[profile]
            low = plan.min if plan.min is not None else low
            high = plan.max if plan.max is not None else high
        floor = self._floor
        low = max(low, floor)
        if self.rule.idle is not None:
            low = 0.0 if self.asleep and floor <= 0 else max(low, 1.0)
        return min(low, high), high

    @property
    def wanted(self) -> float:
        """Instances wanted: ready, on their way or waiting for a place."""
        coming = sum(n for _, _, n in self._launching) if self._launching else 0.0
        return self.ready + coming + self._placeless

    @property
    def paid(self) -> float:
        """Instances paid for: wanted, still finishing their requests, or waiting in a pool."""
        beside = self._pool.paid if self._pool is not None else 0.0
        leaving = sum(n for _, n in self._leaving) if self._leaving else 0
        return self.wanted + leaving + beside

    def bill(self, now: float) -> tuple[float, float]:
        """Return what is paid for since the last call: the most at a moment, and the sum.

        The sum is in instance-seconds. A step ends with fewer instances than it began with when
        some are removed on the way, and each is paid for until the moment it goes.
        """
        self._pay(now)
        return self._bill.take(self.paid)

    def _pay(self, now: float) -> None:
        """Pay for the instances there are until a moment."""
        begin = self._bill.until
        beside = self._pool.paid if self._pool is not None else 0.0
        gone = 0.0
        if self._leaving:
            gone = math.fsum(max(min(ends, now) - begin, 0.0) * n for ends, n in self._leaving)
        self._bill.most = max(self._bill.most, self.paid)
        if self._bill.pay(now, self.wanted + beside, gone):
            while self._leaving and self._leaving[0][0] <= now:
                self._leaving.popleft()

    def warm(self, rule: Scaling | None = None, at: float | None = None) -> float:
        """Return the ready instances whose figures count in the metric of a rule."""
        rule = self.rule if rule is None else rule
        at = self._now if at is None else at + _SMALL
        if not self._cold:
            return self.ready
        cold = sum(n for due, begun, n in self._cold if self._counts_from(rule, due, begun) > at)
        return max(self.ready - cold, min(self.ready, 1.0))

    @property
    def watch(self) -> Watch:
        """What the rules make of the last step."""
        low, high = self.bounds
        trackers = self._followed
        asks = max((t.wish for t in trackers if t.pressing), default=0.0)
        nearest = max(trackers, key=lambda t: t.seen, default=None)
        if nearest is None or nearest.seen <= 0:
            return Watch(low, high, max(asks, self.wanted), "", 0.0)
        name, called = nearest.rule.metric.replace("_", " "), nearest.rule.measures
        name = f"{name} ({called})" if called and called != name else name
        return Watch(low, high, max(asks, self.wanted), name, nearest.seen)

    @property
    def stand(self) -> Stand:
        """How many of its instances are where."""
        low, high = self.bounds
        starting = sum(n for _, _, n in self._launching)
        draining = sum(n for _, n in self._leaving)
        warm = self._pool.there if self._pool is not None else 0.0
        return Stand(low, high, self.ready, starting, draining, self._placeless, warm)

    # Instances that come and go -----------------------------------------------------------------

    def arrive(self, now: float, step: float = 0.0) -> None:
        """Put the instances that finish starting in the first half of a step into service.

        Those of the second half serve from the next step on, so on average they come on time. The
        same goes for the machines that others wait for.
        """
        self._place(now, step / 2 + _SMALL)
        while self._launching and self._launching[0][0] <= now + step / 2 + _SMALL:
            joined = self._launching.pop(0)
            self.ready += joined[2]
            self._cold.append(joined)
        self._pay(now)
        if self._pool is not None:
            self._pool.arrive(now + step / 2 + _SMALL)

    def interrupt(self, now: float, share: float) -> float:
        """Let the provider take a share of the spot instances away; the group replaces them.

        Returns:
            How many are gone.
        """
        gone = self.ready * self.rule.spot * share
        gone = min(float(round(gone)) if self.whole else gone, self.ready)
        if gone > 0:
            self._pay(now)
            self.interrupted.append(Change(now, self.ready, self.ready - gone, 0.0, "interrupt"))
            self.ready -= gone
            self._launch(now, gone)
        return gone

    def _place(self, now: float, ahead: float = 0.0) -> None:
        """Start the instances that waited for a machine with room, now or ``ahead`` seconds on."""
        if self._placeless <= 0 or self.hosts is None:
            return
        running = self.ready + sum(n for _, _, n in self._launching)
        fits = max(0.0, min(self._placeless, self.hosts.room(now + ahead, running) - running))
        if fits > 0:
            self._placeless -= fits
            self._begin(now, fits)

    def _begin(self, now: float, count: float) -> None:
        """Let instances start that have a place: together, or each after the one before it."""
        if not self.rule.one_by_one:
            insort(self._launching, (now + self.ready_after, now, count))
            return
        due = max(self._launching[-1][0] if self._launching else now, now)
        while count > _SMALL:
            begun, due, part = due, due + self.ready_after, min(count, 1.0)
            count -= part
            self._launching.append((due, begun, part))

    def _launch(self, now: float, count: float) -> None:
        if self.hosts is not None:
            self._placeless += count
            self.hosts.ask(now, self.wanted)
            self._place(now)
            return
        if self._pool is not None:
            self._pool.arrive(now)
            prepared = min(count, self._pool.there)
            if prepared > 0:
                self._pool.there -= prepared
                count -= prepared
                insort(self._launching, (now + self._pool.rule.ready_after, now, prepared))
        if count > 0:
            self._begin(now, count)

    def _remove(self, now: float, count: float) -> None:
        """Take instances away: those without a place first, then the newest that still start."""
        part = min(count, self._placeless)
        self._placeless -= part
        count -= part
        while count > _SMALL and self._launching:
            due, begun, coming = self._launching.pop()
            part = min(count, coming)
            count -= part
            if coming > part:
                self._launching.append((due, begun, coming - part))
        if count <= _SMALL:
            return
        count = min(count, self.ready)
        self.ready -= count
        if self._pool is not None and self._pool.rule.reuse:
            room = self._pool.size(self.wanted) - self._pool.there
            self._pool.there += min(max(room, 0.0), count)
        if self.drain > 0:
            self._leaving.append((now + self.drain, count))

    def _set(
        self, now: float, count: float, metric: float, why: str, label: str = "", *,
        chance: bool = False,
    ) -> None:  # fmt: skip
        """Change the wanted count at once."""
        current = self.wanted
        if abs(count - current) <= _SMALL:
            return
        self._pay(now)
        if count > current:
            self._launch(now, count - current)
            self._added.append((now, count - current))
        else:
            self._remove(now, current - count)
        self.changes.append(Change(now, current, count, metric, why, chance, label))

    # The clock ----------------------------------------------------------------------------------

    def _note(self, turn: Turn) -> None:
        """Take the bounds of a plan that starts or ends."""
        plan = self.agenda.plans[turn.plan]
        if not turn.starts:
            self._active.pop(turn.plan, None)
        elif plan.until or plan.lasts is not None:
            self._active[turn.plan] = turn.at
        else:
            self._low = plan.min if plan.min is not None else self._low
            self._high = plan.max if plan.max is not None else self._high
            self._low = min(self._low, self._high)

    def _turn(self, turn: Turn) -> None:
        self._note(turn)
        low, high = self.bounds
        plan = self.agenda.plans[turn.plan]
        count = self.wanted
        if turn.starts and plan.count is not None:
            count = plan.count
        self._set(turn.at, min(max(count, low), high), 0.0, "plan", plan.label)

    def _foresee(self, now: float) -> None:
        """Have the instances that the forecast asks for, some time before its hour."""
        foreseen = 0.0
        for n, diary in self._diaries.items():
            forecast = self._trackers[n].rule.forecast
            if forecast is None:
                continue
            wanted = max(diary.expects(now), diary.expects(now + forecast.ahead))
            wanted = math.ceil(wanted - 1e-6) if self.whole else wanted
            high = self._planned[1]
            if wanted > high and forecast.beyond_max > 0:  # the maximum stays raised
                self._raised = max(self._raised, min(wanted, high * (1 + forecast.beyond_max)))
            wanted = min(wanted, self.bounds[1])
            foreseen = max(foreseen, wanted)
            if wanted > self.wanted + _SMALL:
                self._set(now, wanted, 0.0, "forecast")
        self._foreseen = foreseen

    def _doze(self, begin: float, now: float) -> None:
        """Go to zero when there has been nothing to do for a while, and come back for work."""
        idle = self.rule.idle
        if idle is None:
            return
        if self._last_active is None:
            self._last_active = begin
        busy = self._floor > 0 or any(
            t.wakes(self.ready, (t.rule.idle or idle).wakes_at) for t in self._followed
        )
        if busy:
            self._last_active = now
            looks = math.ceil(begin / idle.poll - _SMALL) * idle.poll if idle.poll > 0 else begin
            if self.asleep and looks <= now + _SMALL:
                self.asleep = False
                self._set(max(looks, begin), max(self.bounds[0], self.wanted), 0.0, "work")
        elif not self.asleep and now - self._last_active >= idle.after:
            self.asleep = True
            self._set(now, 0.0, 0.0, "idle")

    # The metrics --------------------------------------------------------------------------------

    def observe(
        self,
        now: float,
        step: float,
        metric: float | Sequence[float | None] | None,
        uneven: float | Sequence[float] = 0.0,
    ) -> None:
        """Take the metrics of the step that ends at ``now`` into account.

        Args:
            now: When the step ends.
            step: Its length.
            metric: The average of the metric of each of :attr:`rules`; None for one that can't
                be told.
            uneven: The relative variance of each over one second, by chance.
        """
        trackers = self._followed
        # The metrics are those of the instances that counted while the step went by.
        counts = [self.warm(t.rule) for t in trackers]
        self._now = now
        metrics = metric if isinstance(metric, Sequence) else (metric,) * len(trackers)
        chance = uneven if isinstance(uneven, Sequence) else (uneven,) * len(trackers)
        for n, (tracker, value) in enumerate(zip(trackers, metrics, strict=True)):
            count = counts[n]
            tracker.take(now, step, value, chance[n], count)
            if trackers is self._trackers and n in self._diaries and value is not None:
                self._diaries[n].note(now, step, value / (tracker.rule.aim or 1.0) * count)
        self._doze(now - step, now)
        while True:
            due = min(t.due for t in self._followed) if self._followed else math.inf
            turn = self._turns[0] if self._turns else None
            if turn is not None and turn.at <= min(due, now + _SMALL):
                self._turn(self._turns.popleft())
                continue
            if due > now + _SMALL:
                break
            self._foresee(due)
            reading = [t for t in self._followed if t.due <= due + _SMALL]
            for tracker in reading:
                tracker.read(self._standing(tracker.rule, due))
            if not self.asleep:
                self._decide(due, reading)
        self._cold = [c for c in self._cold if self._is_cold(c)]
        self._foresee(now)
        if self.hosts is not None:
            self.hosts.ask(now, self.wanted)
        if self._pool is not None:
            self._pool.fill(now, self.wanted)

    def _warm_at(self, rule: Scaling, due: float, begun: float) -> float:
        """Return when the warm-up of an instance ends that began then and serves from ``due``."""
        return (due - self.admits if rule.in_service else begun) + rule.warm_up

    def _counts_from(self, rule: Scaling, due: float, begun: float) -> float:
        """Return from when a period with such an instance counts it.

        The window that a new pod's CPU has to fill is one of those periods and not one before it.
        """
        warm = self._warm_at(rule, due, begun) if rule.warm_up else due
        waits = max(rule.settles - rule.period, 0.0)
        settled = due + waits if rule.settles and rule.metric == "cpu" else -math.inf
        return max(warm if warm > due else -math.inf, settled)

    @property
    def is_moving(self) -> bool:
        """Whether instances start, or a rule is about to add some."""
        if self._launching or abs(self.wanted - self.ready) > _SMALL:
            return True
        if self.is_quick:
            return True
        return self.wanted < self.bounds[1] and any(t.over > 0 for t in self._followed)

    @property
    def is_quick(self) -> bool:
        """Whether the next moments decide a lot: a queue is soon long or gone after a change."""
        changed = self._now - self._last_change < _AFTER_S
        return changed and any(t.runs_away for t in self._followed)

    def _is_cold(self, joined: tuple[float, float, float]) -> bool:
        due, begun, _ = joined
        return any(self._counts_from(r, due, begun) > self._now for r in (self.rule, *self.rules))

    def _standing(self, rule: Scaling, now: float) -> Standing:
        """Return the group at a moment of the step, with who has joined between its start and then.

        Who joins at that very moment does not count yet, as nobody has seen it.
        """
        joined = [x for x in self._launching if x[0] < now - _SMALL]
        # Some serve from the start of the step though they join in the middle of it.
        early = [x for x in self._cold if x[0] >= now - _SMALL]
        ready = self.ready + sum(n for _, _, n in joined) - sum(n for _, _, n in early)
        # Before the first instance serves, what waits is counted as if one had it.
        counted = min(self.wanted, 1.0)
        if self.ready > 0:
            counted = self.warm(rule, now) + sum(
                n for due, begun, n in joined if self._counts_from(rule, due, begun) <= now + _SMALL
            )
            counted -= sum(
                n for due, begun, n in early if self._counts_from(rule, due, begun) <= now + _SMALL
            )
        asked = rule.target is not None and rule.cooldown_out > 0 and not rule.warm_up
        if asked and not rule.looks_again:
            counted = max(counted, self.wanted)
        if rule.last_counts and rule.cooldown_out > 0:
            # Application Auto Scaling goes by the count that is asked for, without what it added
            # last while the cooldown lasts: "the previous increase is considered part of" the next.
            begin = now - rule.cooldown_out + _SMALL
            while self._added and self._added[0][0] <= begin:
                self._added.popleft()
            counted = max(self.wanted - math.fsum(n for _, n in self._added), 0.0)
        return Standing(counted, ready, self.wanted)

    def _decide(self, now: float, reading: Sequence[Tracker]) -> None:
        """Follow the rules: whoever asks for most, and fewer only when nobody objects."""
        current, trackers = self.wanted, self._followed
        low, high = self.bounds
        asked = [t for t in trackers if not t.blind]
        if self.rule.window_out:
            most = max((t.wish for t in asked), default=current)
            self._asked.append((now, most))
            while self._asked[0][0] <= now - self.rule.window_out + 1e-6:
                self._asked.popleft()
        adding = [t for t in reading if t.pressing and self._has_waited(now, t.rule)]
        if adding:
            first = max(adding, key=lambda t: t.wish)
            least = _least(first.rule, current) if first.wish > current + _SMALL else 0.0
            after = min(max(first.wish, current + least), high)
            after = self._paced(now, current, after, first.rule)
            if self.rule.window_out:
                after = min(after, max(current, min(n for _, n in self._asked)))
            if after > current + _SMALL:
                self._lucky = first.by_chance and first.over < first.rule.points_out
                self._set(now, after, first.value, first.rule.metric, chance=self._lucky)
                self._events.append((now, after - current))
                self._last_out = self._last_change = now
                for tracker in trackers:
                    tracker.acted()
                    tracker.steady = tracker.steady or (self._leans and self._lucky)
            return
        if any(t.pressing for t in trackers):
            return
        # What a forecast asks for counts like the wish of any other rule.
        after = max(min(self._fewest(now, reading), current), low, min(self._foreseen, high))
        after = self._paced(now, current, after, self.rule)
        if after < current - _SMALL and not (self._leans and self._lucky):
            value = min(reading, key=lambda t: t.wish).value
            self._set(now, after, value, reading[0].rule.metric, chance=self._lucky)
            self._lucky = False
            self._events.append((now, after - current))
            self._last_change = now
            for tracker in trackers:
                tracker.acted()

    def differs(self, now: float) -> str:
        """Say whether chance may have given it another count by ``now`` under the same load.

        Returns:
            ``swings`` when it goes up and down by itself and is often at either count, ``grows``
            when it may have grown earlier or not yet, else nothing.
        """
        by_chance = [c for c in self.changes if c.chance]
        more = self.wanted < self.bounds[1] - _SMALL
        if not any(c.after < c.before for c in by_chance):
            return (
                "grows" if by_chance or (more and any(t.may_be_due for t in self._followed)) else ""
            )
        ends = [*(c.at for c in by_chance[1:]), now]
        lasts = [(c.after > c.before, end - c.at) for c, end in zip(by_chance, ends, strict=True)]
        above = math.fsum(seconds for up, seconds in lasts if up)
        share = above / max(now - by_chance[0].at, _SMALL)
        return "swings" if _SELDOM <= share <= 1 - _SELDOM else ""

    def lean(self) -> None:
        """Stay at the lower of the counts it swings between; at the higher when it is early."""
        self._leans = self.luck < 0
        for tracker in self._trackers:
            tracker.steady = self.luck > 0

    def _has_waited(self, now: float, rule: Scaling) -> bool:
        if rule.one_at_a_time and any(due > now + _SMALL for due, _, _ in self._launching):
            return False
        if rule.last_counts and rule.cooldown_out > 0:
            return True  # it only asks for more when what it added was not enough
        last = self._last_out
        if rule.cooldown_all or rule.simple:
            last = self._changed(rule)
        return now - last >= rule.cooldown_out - _SMALL

    def _changed(self, rule: Scaling) -> float:
        """Return when the last change was over, as the cooldown of a rule sees it."""
        served = self._last_out + self.ready_after if rule.simple else -math.inf
        return max(self._last_change, served)

    def _fewest(self, now: float, reading: Sequence[Tracker]) -> float:
        """Return the count that every rule with a say in it could do with; no limit yet."""
        voters = [t for t in self._followed if t.removes]
        alone = [t for t in voters if t.rule.alone]
        others = [t for t in voters if not t.rule.alone]
        acting = [t for t in alone if t in reading and t.spares]
        if others and all(t.spares for t in others) and any(t in reading for t in others):
            acting += others
        if not acting:
            return math.inf
        for tracker in acting:
            rule = tracker.rule
            starting = self.wanted > self.ready and not rule.looks_again
            warming = any(self._warm_at(rule, due, begun) > max(due, self._now)
                          for due, begun, _ in self._cold)  # fmt: skip
            if starting or warming or now - self._changed(rule) < rule.cooldown_in - _SMALL:
                return math.inf
        return self._unmoved(max(t.fewest(self._standing(t.rule, now)) for t in acting))

    def _unmoved(self, count: float) -> float:
        """Raise a lower count until no rule would add to it again, where they look at that."""
        there = self.wanted
        for tracker in self._followed:
            rule = tracker.rule
            if not (rule.steady and rule.steps) or tracker.is_shared:
                continue
            most = rule.steps[0].above
            while count < there and tracker.value * there > most * max(count, _SMALL):
                count += 1
        return count

    def _paced(self, now: float, current: float, after: float, rule: Scaling) -> float:
        """Hold a change back to what the limits allow in their time."""
        adds, own = after > current, self.rule
        if abs(after - current) <= _SMALL:
            return after
        limits = own.out_limits if adds else own.in_limits
        select = own.out_select if adds else own.in_select
        if select == "off":
            return current
        if not limits:
            if adds and rule.burst_out is not None:
                count, share = rule.burst_out
                periods = max(1.0, 60.0 / rule.period) if rule.period > 15 else 1.0
                most = current + max(count, current * share) * periods
                return min(after, math.ceil(most - 1e-6) if self.whole else most)
            return after
        longest = max(limit.seconds for limit in (*own.out_limits, *own.in_limits))
        while self._events and self._events[0][0] <= now - longest:
            self._events.popleft()
        allowed: list[float] = []
        for limit in limits:
            recent = math.fsum(n for at, n in self._events if at > now - limit.seconds + _SMALL)
            begun = current - recent  # how many there were when its time began
            size = max(limit.count, begun * limit.share)
            each = begun + size if adds else begun - size
            if self.whole:
                each = math.ceil(each - 1e-6) if adds else math.floor(each + 1e-6)
            allowed.append(each)
        # "most" is the largest change: the highest count when adding, the lowest when removing.
        if adds:
            return max(current, min(after, max(allowed) if select == "most" else min(allowed)))
        return min(current, max(after, min(allowed) if select == "most" else max(allowed)))


def _followed(rule: Scaling) -> tuple[Scaling, ...]:
    return rule.rules if rule.combine == "most" else (rule,)


def _least(rule: Scaling, current: float) -> float:
    """Return the instances that adding any means at the least, where a provider sets that."""
    return float(math.ceil(current * rule.least_out - 1e-6)) if rule.least_out else 0.0
