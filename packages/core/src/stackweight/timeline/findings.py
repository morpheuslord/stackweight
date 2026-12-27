"""Reading a simulation: what goes wrong first, when, why, and what would hold.

Every step where a limit refuses work, a queue is over capacity, credits run out or a goal is
missed belongs to a problem; steps of one problem close together are one finding. A finding
that starts while an earlier one touches the same requests names it as its cause.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel, Station
from stackweight.timeline.result import Finding, FindingKind, Fix, Severity
from stackweight.timeline.simulate import Run

__all__ = [
    "NOTHING_ADDS",
    "Problem",
    "Reader",
    "amount",
    "causes",
    "clock",
    "find_problems",
    "instances",
    "span",
]

NOTHING_ADDS: Final = "Nothing adds instances."
"""What a finding says of a group whose code has no rule to add any."""

_JOIN_S: Final = 900.0
"""Two stretches of one problem closer than this are one finding."""
_LOST: Final = 0.005
_LASTS_S: Final = 600.0
"""Shorter than this, a group at its maximum or a rule that sees nothing is not told."""
_HOUR_S: Final = 3600.0
_TURNS: Final = 4
"""Times a group has to turn from adding to removing or back within an hour to be unsteady."""
_UNEVEN: Final = 1.25
"""An instance with this many times the work of an average one is worth telling."""
_MATTERS: Final = 0.7
"""And only when it is this busy."""


@dataclass(slots=True)
class Problem:
    """One stretch of steps in which something is wrong.

    Attributes:
        kind: What is wrong.
        severity: How bad it is.
        station: The position of the limit, if it is one.
        pool: The position of the group, if it is about a group as a whole.
        actions: The actions that miss a goal, the worst first; empty for a limit.
        steps: The steps.
        worst: The worst figure in them.
        unit: Its unit.
    """

    kind: FindingKind
    severity: Severity
    station: int | None
    pool: int | None
    actions: tuple[int, ...]
    steps: list[int]
    worst: float
    unit: str


def _runs(steps: Sequence[int], gap: int) -> list[list[int]]:
    """Split step numbers into stretches with less than ``gap`` steps between them."""
    out: list[list[int]] = []
    for step in steps:
        if out and step - out[-1][-1] <= gap:
            out[-1].append(step)
        else:
            out.append([step])
    return out


def clock(seconds: float) -> str:
    """Write a time of the simulation: ``18:05`` within a day, ``day 3 18:05`` after it."""
    minutes = round(seconds / 60)
    day, rest = divmod(minutes, 1440)
    text = f"{rest // 60:02d}:{rest % 60:02d}"
    return text if day == 0 else f"day {day + 1} {text}"


def span(seconds: float) -> str:
    """Write a length of time in words."""
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    if seconds < 600:
        return f"{round(seconds / 60, 1):g} min"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def amount(value: float) -> str:
    """Write a figure with three digits and thousands separators."""
    if value >= 100:
        return f"{value:,.0f}"
    return f"{value:.3g}"


def instances(count: float) -> str:
    """Write a number of instances: ``1 instance``, ``2.5 instances``."""
    return f"{amount(count)} instance{'' if count == 1 else 's'}"


class Reader:
    """Finds the problems of a run and says them in words."""

    def __init__(self, model: LoadModel, run: Run) -> None:
        """Read ``run`` of ``model``."""
        self.model = model
        self.run = run
        self.series = run.series
        self.count = len(run.times)
        self.gap = max(1, round(_JOIN_S / run.step_s))

    def problems(self) -> list[Problem]:
        """Return every problem in time order, the worst first where they start together."""
        found: list[Problem] = []
        for s, station in enumerate(self.model.stations):
            found += self._station(s, station)
        for p in range(len(self.model.pools)):
            found += self._pool(p)
        found += self._goals()
        found.sort(key=lambda f: (f.steps[0], _RANK[f.severity], -f.worst))
        return found

    def _split(
        self,
        kind: FindingKind,
        severity: Severity,
        steps: list[int],
        figures: Sequence[float],
        unit: str,
        *,
        station: int | None = None,
        pool: int | None = None,
        actions: tuple[int, ...] = (),
    ) -> list[Problem]:
        return [
            Problem(
                kind, severity, station, pool, actions, part, max(figures[n] for n in part), unit
            )
            for part in _runs(steps, self.gap)
        ]

    def _station(self, s: int, station: Station) -> list[Problem]:
        use, lost = self.series.use[s], self.series.lost[s]
        peak = max(use, default=0.0)
        found: list[Problem] = []
        if station.kind == "queue":
            pool = self.model.pools[station.pool]
            if peak > 1 or max(lost, default=0.0) > _LOST:
                steps = [n for n in range(self.count) if use[n] > 1.001 or lost[n] > _LOST]
                if station.towards >= 0:
                    steps = self._not_behind(steps, {station.towards})
                kind: FindingKind = "overloaded"
                severity: Severity = "slows" if pool.backlog_only else "breaks"
                found += self._split(kind, severity, steps, use, "share of capacity", station=s)
        elif max(lost, default=0.0) > _LOST:
            steps = [n for n in range(self.count) if lost[n] > _LOST]
            kind = "throttled" if station.kind == "rate" else "full"
            found += self._split(kind, "breaks", steps, use, "share of the limit", station=s)
        saved = self.series.credits.get(s)
        if saved is not None and station.burst is not None and station.kind == "queue":
            surplus = self.series.surplus.get(s)
            if surplus is not None and max(surplus, default=0.0) > 0:
                steps = [n for n in range(self.count) if surplus[n] > 0]
                hours = [v / 3_600_000 for v in surplus]
                parts = self._split(
                    "surplus_credits", "costs", steps, hours, "vCPU hours", station=s
                )
                for part in parts:
                    part.worst = math.fsum(hours[n] for n in part.steps)
                found += parts
            elif not station.unlimited:
                ratio = station.capacity / station.burst.baseline
                steps = [n for n in range(self.count) if saved[n] <= 1e-6 and use[n] * ratio > 0.95]
                found += self._split(
                    "credits_gone", "slows", steps, use, "share of capacity", station=s
                )
        return found

    def _pool(self, p: int) -> list[Problem]:
        pool = self.model.pools[p]
        found: list[Problem] = []
        elastic = pool.group.elastic
        in_use = self.series.worker_use.get(p)
        if pool.group.type == NODE_POOL:
            steps = [n for n in range(self.count) if in_use is not None and in_use[n] > 1.001]
            words = "nodes needed over the most it may have"
            return self._split("at_most_instances", "risk", steps, in_use or [], words, pool=p)
        if in_use is not None and max(in_use, default=0.0) > 1:
            steps = [n for n in range(self.count) if in_use[n] > 1.001]
            kind: FindingKind = "throttled" if elastic is not None else "overloaded"
            severity: Severity = "slows" if pool.backlog_only else "breaks"
            # When the CPU is what fills the workers, the CPU's own finding says so.
            cpu = self.series.use[pool.cpu] if pool.cpu is not None else None
            steps = [n for n in steps if cpu is None or cpu[n] <= 1.001]
            here = {i for i, a in enumerate(self.model.actions) if a.handler == p}
            behind = {
                st.pool
                for st in self.model.stations
                if st.pool != p and st.kind == "queue" and not here.isdisjoint(st.work)
            }
            steps = self._not_behind(steps, behind)
            found += self._split(kind, severity, steps, in_use, "share of the limit", pool=p)
        if p in self.series.watched:
            found += self._scaling(p)
        ages = self.series.age.get(p)
        goal = self.model.goals.queue_age
        if ages is not None and max(ages, default=0.0) > goal:
            steps = [n for n in range(self.count) if ages[n] > goal]
            found += self._split("queue_age", "slows", steps, ages, "s", pool=p)
        for target, each in pool.connections.items():
            found += self._connections(p, target, each)
        if pool.group.type == "aws_lb":
            found += self._rise(p)
        found += self._shares(p)
        return found

    def _shares(self, p: int) -> list[Problem]:
        """Find instances that get much more than others, and dead ones that still get requests."""
        found: list[Problem] = []
        blind = self.series.blind.get(p, [])
        if max(blind, default=0.0) > _LOST:
            steps = [n for n, share in enumerate(blind) if share > 0]
            found += self._split("unnoticed", "breaks", steps, blind, "share of requests", pool=p)
        uneven = self.series.uneven.get(p, [])
        if max(uneven, default=1.0) >= _UNEVEN:
            stations = [s for s in self.model.pools[p].stations
                        if self.model.stations[s].kind == "queue"]  # fmt: skip
            use = [max((self.series.use[s][n] for s in stations), default=0.0)
                   for n in range(self.count)]  # fmt: skip
            if p in self.series.worker_use:
                use = [max(a, b) for a, b in zip(use, self.series.worker_use[p], strict=True)]
            steps = [n for n, most in enumerate(uneven) if most >= _UNEVEN and use[n] >= _MATTERS]
            found += self._split("uneven", "risk", steps, uneven, "times the average", pool=p)
        return found

    def _scaling(self, p: int) -> list[Problem]:
        """Find where a group's scaling holds it back, sees nothing, or goes back and forth."""
        watched, series = self.series.watched[p], self.series
        found: list[Problem] = []
        busy, rule = self._pressure(p), self.model.pools[p].group.scaling
        paid, ready = series.paid[p], series.ready[p]
        # A CPU target gives the share of the CPU itself, which says more than what was asked for.
        by_cpu = rule is not None and rule.metric == "cpu" and rule.target and not rule.also
        if by_cpu and rule is not None and rule.target and busy is not None:
            level = rule.target / 100 * 1.1
            figures, unit = busy, "share of capacity"
            steps = [n for n in range(self.count) if paid[n] >= watched[n].high - 1e-6
                     and busy[n] > level]  # fmt: skip
        else:
            figures, unit = [w.asks / max(w.high, 1.0) for w in watched], "share of the maximum"
            steps = [n for n in range(self.count) if figures[n] > 1.001]
            # What only one reading asks for, the next one has taken back.
            one = (max(r.period for r in rule.rules) if rule is not None else 0) + self.run.step_s
            parts = [part for part in _runs(steps, 1) if len(part) * self.run.step_s > one]
            steps = [n for part in parts for n in part]
        if len(steps) * self.run.step_s >= _LASTS_S:
            found += self._split("at_most_instances", "risk", steps, figures, unit, pool=p)
        crowd = self._crowd(p)
        steps = [n for n, w in enumerate(watched) if crowd[n] > 1.001 and ready[n] > 0
                 and w.seen < 1 and paid[n] < w.high - 1e-6 and w.metric]  # fmt: skip
        lasting = [part for part in _runs(steps, 1) if len(part) * self.run.step_s >= _LASTS_S]
        for part in lasting:
            found += self._split("unseen_load", "risk", part, crowd, "share of capacity", pool=p)
        actions = [i for i, a in enumerate(self.model.actions) if a.handler == p and a.external]
        steps = [n for n in range(self.count) if ready[n] <= 0
                 and any(series.offered[a][n] > 0 for a in actions)]  # fmt: skip
        if steps:
            lost = [max((series.errors[a][n] for a in actions), default=0.0)
                    for n in range(self.count)]  # fmt: skip
            fails = max(lost[n] for n in steps) > _LOST
            found += self._split("no_instances", "breaks" if fails else "slows", steps, lost,
                                 "share of requests", pool=p)  # fmt: skip
        return found + self._flapping(p)

    def _crowd(self, p: int) -> list[float]:
        """Return how far the fullest limit of a group's own instances is used at each step."""
        rows = [
            self.series.use[s]
            for s in self.model.pools[p].stations
            if self.model.stations[s].kind == "queue" and self.model.stations[s].towards < 0
        ]
        if p in self.series.worker_use:
            rows.append(self.series.worker_use[p])
        return [max(values) for values in zip(*rows, strict=True)] if rows else [0.0] * self.count

    def _flapping(self, p: int) -> list[Problem]:
        """Find hours in which a group keeps adding and removing, more often than the load turns."""
        changes = [
            c for c in self.run.changes.get(p, [])
            if c.why not in ("plan", "forecast") and not c.chance
        ]  # fmt: skip
        turns = [b for a, b in pairwise(changes) if (a.after > a.before) != (b.after > b.before)]
        load = [sum(values) for values in zip(*self.series.offered, strict=True)]
        steps: set[int] = set()
        for first, last in zip(turns, turns[_TURNS - 1 :], strict=False):
            if last.at - first.at > _HOUR_S:
                continue
            begin, end = (min(int(c.at / self.run.step_s), self.count - 1) for c in (first, last))
            part = load[begin : end + 1]
            if max(part) <= 1.2 * min(part):
                steps.update(range(begin, end + 1))
        return self._split("flapping", "risk", sorted(steps), self.series.ready[p], "instances",
                           pool=p)  # fmt: skip

    def _not_behind(self, steps: list[int], pools: set[int]) -> list[int]:
        """Leave out the steps in which a full service in ``pools`` is what takes the places."""
        full = [
            self.series.use[s]
            for s, station in enumerate(self.model.stations)
            if station.pool in pools and station.kind == "queue"
        ]
        return [n for n in steps if all(use[n] <= 1.001 for use in full)]

    def _pressure(self, p: int) -> list[float] | None:
        cpu = self.model.pools[p].cpu
        return self.series.use[cpu] if cpu is not None else None

    def _connections(self, p: int, target: int, each: int) -> list[Problem]:
        most = self.model.connection_limits.get(target)
        if most is None:
            return []
        opened = [n * each for n in self.series.ready[p]]
        steps = [n for n in range(self.count) if opened[n] > most]
        return self._split("too_many_connections", "risk", steps, opened, "connections", pool=p)

    def _rise(self, p: int) -> list[Problem]:
        """A load balancer grows by itself, but only so fast."""
        window = max(1, round(value_of("alb.growth_s") / self.run.step_s))
        passing = [0.0] * self.count
        for i, action in enumerate(self.model.actions):
            if any(leg.in_path for leg in action.legs) or action.external:
                passing = [a + b for a, b in zip(passing, self.series.attempts[i], strict=True)]
        # Small loads fit in what a new load balancer starts with.
        floor = value_of("alb.lcu_connections") * 40
        steps = [
            n
            for n in range(window, self.count)
            if passing[n] > max(floor, 2.05 * passing[n - window])
        ]
        return self._split("sharp_rise", "risk", steps, passing, "requests/s", pool=p)

    def _goals(self) -> list[Problem]:
        """Find the moments the callers see, one finding for all actions that suffer at once."""
        goals, found = self.model.goals, list[Problem]()
        # By the first group that handles it: an action that goes to several is still one.
        actions = {a.members[0]: a for a in self.series.shown(self.model) if a.external}
        kinds: list[tuple[FindingKind, Severity, str, int, float | None]] = [
            ("errors", "breaks", "share of requests", 3, goals.errors),
            ("slow", "slows", "ms", 6, goals.p95),
        ]
        for kind, severity, unit, column, goal in kinds:
            if goal is None:
                continue
            figures = {i: action.figures[column] for i, action in actions.items()}
            broken = {
                i: [n for n, value in enumerate(figures[i]) if value > goal]
                for i in actions
                if max(figures[i], default=0.0) > goal
            }
            steps = sorted({n for each in broken.values() for n in each})
            for part in _runs(steps, self.gap):
                first, last = part[0], part[-1]
                who = [i for i, each in broken.items() if any(first <= n <= last for n in each)]
                worst = {i: max(figures[i][n] for n in part) for i in who}
                who.sort(key=worst.__getitem__, reverse=True)
                found.append(
                    Problem(kind, severity, None, None, tuple(who), part, worst[who[0]], unit)
                )
        return found

    def touched(self, problem: Problem) -> set[int]:
        """Return the actions a problem touches."""
        if problem.actions:
            return set(problem.actions)
        if problem.station is not None:
            return set(self.model.stations[problem.station].work) or self._handled(
                self.model.stations[problem.station].pool
            )
        return self._handled(problem.pool if problem.pool is not None else -1)

    def _handled(self, p: int) -> set[int]:
        here = {i for i, a in enumerate(self.model.actions) if a.handler == p}
        for s in self.model.pools[p].stations if p >= 0 else ():
            here |= set(self.model.stations[s].work)
        return here or set(range(len(self.model.actions)))

    # Words -----------------------------------------------------------------------------------

    def message(self, f: Problem) -> str:
        """Say what happened and why, in a sentence or two."""
        run, first = self.run, f.steps[0]
        when, long = clock(run.times[first]), span(len(f.steps) * run.step_s)
        if f.kind in ("errors", "slow"):
            worst = self.model.actions[f.actions[0]].label
            more = len(f.actions) - 1
            also = f" ({more} other action{'s' if more > 1 else ''} too)" if more else ""
            if f.kind == "errors":
                share = f"{f.worst:.0%}" if f.worst >= 0.01 else f"{f.worst:.2%}"
                return f"{worst}: up to {share} of requests fail from {when} for {long}{also}."
            goal = self.model.goals.p95 or 0
            return (
                f"{worst}: 95% of requests take up to {amount(f.worst)} ms from {when} for {long}, "
                f"over the goal of {amount(goal)} ms{also}."
            )
        if f.station is not None:
            return self._station_message(f, when, long)
        pool = self.model.pools[f.pool or 0]
        label = pool.label
        if f.kind == "queue_age":
            goal = self.model.goals.queue_age
            waits = span(f.worst) if span(f.worst) != span(goal) else f"a little over {span(goal)}"
            return (
                f"{label}: work waits up to {waits} in the queue from {when}, over the goal of "
                f"{span(goal)}."
            )
        if f.kind == "too_many_connections":
            target = next(iter(pool.connections))
            return (
                f"{label}: its connection pools can open {amount(f.worst)} connections from "
                f"{when}, more than {self.model.pools[target].label} accepts."
            )
        if f.kind == "sharp_rise":
            return (
                f"{label}: traffic more than doubles within {span(value_of('alb.growth_s'))} "
                f"at {when}; a load balancer needs about that long to double what it "
                "carries, so some connections may fail."
            )
        if f.kind in ("no_instances", "unseen_load", "flapping"):
            return self._scaling_message(f, when, long)
        if f.kind == "unnoticed":
            given = pool.group.dispatch
            health = given.health if given is not None else None
            takes = f" takes about {span(health.notices)}" if health is not None else " takes time"
            return (
                f"{label}: the health check{takes} to notice at {when} that instances are gone; "
                f"until then up to {f.worst:.0%} of its requests fail."
            )
        if f.kind == "uneven":
            return self._uneven_message(f, label, when, long)
        if f.kind == "at_most_instances":
            rule = pool.group.scaling
            most = rule.max if rule is not None else pool.instances
            watched = self.series.watched.get(f.pool or 0)
            if watched is not None:
                most = watched[first].high
            if pool.group.type == NODE_POOL:
                can = "at its maximum of" if rule is not None else "has a fixed size of"
                return (
                    f"{label}: {can} {amount(most)} nodes, and from {when} for {long} the pods "
                    f"need up to {amount(math.ceil(f.worst * most - 1e-6))}, so some wait."
                )
            text = f"{label}: at its maximum of {instances(most)} from {when} for {long}, "
            if f.unit == "share of the maximum":
                return f"{text}while its scaling asks for up to {amount(f.worst * most)}."
            return f"{text}still above its scaling target."
        elastic = pool.group.elastic
        if elastic is not None:
            return (
                f"{label}: {elastic.hard_limit} of {amount(elastic.high)} is reached at {when} "
                f"for {long}; it needs {f.worst:.1f} times that."
            )
        return (
            f"{label}: every worker is taken from {when} for {long}; the work needs "
            f"{f.worst:.0%} of them."
        )

    def _scaling_message(self, f: Problem, when: str, long: str) -> str:
        p, first = f.pool or 0, f.steps[0]
        label = self.model.pools[p].label
        if f.kind == "no_instances":
            what = "fail" if f.severity == "breaks" else "wait"
            return (
                f"{label}: it has gone to zero, and the requests that come at {when} {what} for "
                f"{long}, until the first instance serves."
            )
        if f.kind == "unseen_load":
            seen = max((self.series.watched[p][n] for n in f.steps), key=lambda w: w.seen)
            return (
                f"{label}: needs {f.worst:.0%} of what it can do from {when} for {long}, and its "
                f"scaling doesn't see it: {seen.metric} is at most at "
                f"{seen.seen:.0%} of the figure at which it adds instances."
            )
        ends = self.run.times[f.steps[-1]] + self.run.step_s
        inside = [c for c in self.run.changes[p] if self.run.times[first] <= c.at <= ends]
        ups = {c.why.replace("_", " ") for c in inside if c.after > c.before}
        downs = {c.why.replace("_", " ") for c in inside if c.after < c.before}
        text = (
            f"{label}: goes back and forth between {amount(min(c.after for c in inside))} and "
            f"{amount(max(c.after for c in inside))} instances from {when} for {long}, though the "
            "load hardly changes"
        )
        if ups and downs and ups != downs:
            both = f"{' and '.join(sorted(ups))} adds them, {' and '.join(sorted(downs))}"
            return f"{text}: {both} takes them away."
        return f"{text}: its rules add and remove at figures that are too close."

    def _uneven_message(self, f: Problem, label: str, when: str, long: str) -> str:
        """Say which instances have more work than others, and what makes it so."""
        given = self.model.pools[f.pool or 0].group.dispatch
        why = self.series.why.get(f.pool or 0, "zone")
        times = f"{f.worst:.1f} times the work of an average one from {when} for {long}"
        if why == "new" and given is not None and given.sticky > 0:
            return (
                f"{label}: clients stay with their instance, so new ones stay idle and the older "
                f"ones have up to {times}."
            )
        if why == "new":
            return (
                f"{label}: new instances get their share slowly, so the older ones have up to "
                f"{times}."
            )
        if why == "clients":
            return (
                f"{label}: every client belongs to one instance and there are few of them, so the "
                f"busiest instance has {times}."
            )
        if given is not None and given.weights:
            return f"{label}: by its weights the busiest instance has {times}."
        return (
            f"{label}: every zone gets the same share, whatever its number of instances, so those "
            f"in the smallest zone have {times}."
        )

    def _station_message(self, f: Problem, when: str, long: str) -> str:
        station = self.model.stations[f.station or 0]
        pool = self.model.pools[station.pool]
        what = f"{pool.label}: {station.label}"
        if f.kind == "surplus_credits":
            return (
                f"{pool.label}: its CPU credits are used up at {when} and it goes on for a "
                f"charge, {f.worst:.1f} vCPU hours in all."
            )
        if f.kind == "credits_gone":
            burst = station.burst
            share = burst.baseline / station.capacity if burst is not None else 1.0
            return (
                f"{what}: the burst credits are used up at {when}; it slows down to "
                f"{share:.0%} of its speed for {long}."
            )
        demand = f"{f.worst:.0%}" if f.worst < 100 else f"{f.worst:,.0f} times"
        if f.kind == "overloaded" and f.worst <= 1:
            text = (
                f"{what} turns work away from {when} for {long}, though it is {demand} busy at "
                "most: the work that waits for it is gone before its turn."
            )
        elif f.kind == "overloaded":
            text = f"{what} is over capacity from {when} for {long}, needing {demand} at the worst."
            return text + self._scaling_note(station.pool, f)
        quota = "account quota" if station.is_account_limit else "limit"
        return (
            f"{what}: the {quota} of {amount(station.capacity)} {station.unit} is reached at "
            f"{when} for {long}; {demand} of it is needed and the rest is refused."
        )

    def _scaling_note(self, p: int, f: Problem) -> str:
        rule = self.model.pools[p].group.scaling
        if rule is None:
            return f" {NOTHING_ADDS}"
        if not rule.acts:
            return (
                f" Its {rule.name} is not followed here: {rule.unread[0].why}."
                if rule.unread
                else (" Nothing adds instances for more load.")
            )
        start = self.run.times[f.steps[0]]
        later = [c for c in self.run.changes.get(p, []) if c.at >= start - 1]
        ready = self.model.pools[p].group.ready_after
        watched = self.series.watched.get(p)
        most = watched[f.steps[0]].high if watched is not None else rule.max
        if self.series.paid[p][f.steps[0]] >= most - 1e-6:
            return f" It already has its maximum of {instances(most)}."
        if not later:
            return " Its scaling rule does not react."
        wait = later[0].at - start
        few = ""
        if watched is not None and self.series.ready[p][f.steps[0]] <= watched[f.steps[0]].low:
            few = f" It was at its minimum of {amount(watched[f.steps[0]].low)} when the load rose."
        return (
            f"{few} Scaling reacts {span(wait)} later and a new instance needs another "
            f"{span(ready)} to serve."
        )


_RANK: Final = {"breaks": 0, "slows": 1, "costs": 2, "risk": 3}


def _filled_by(
    reader: Reader, problems: Sequence[Problem], touched: Sequence[set[int]], n: int
) -> int | None:
    """Return the slow part whose waiting requests fill the limit of problem ``n``, if one does.

    What requests hold while they run (memory, connections) fills up when something they wait
    for falls behind, and in a short while: it can be full a step or two before the queue itself
    is over capacity. So the part that falls behind is the cause, also when it is told later.
    """
    f = problems[n]
    if f.station is None or f.kind != "full":
        return None
    for m, other in enumerate(problems):
        if other.station is None or other.kind != "overloaded" or not touched[m] & touched[n]:
            continue
        soon = other.steps[0] <= f.steps[0] + reader.gap
        if soon and other.steps[-1] >= f.steps[0]:
            return m
    return None


def causes(reader: Reader, problems: Sequence[Problem]) -> list[int | None]:
    """Return the position of the problem that led to each one, if one did."""
    touched = [reader.touched(p) for p in problems]
    filled = [_filled_by(reader, problems, touched, n) for n in range(len(problems))]
    out: list[int | None] = []
    for n, f in enumerate(problems):
        cause = filled[n]
        if cause is not None:
            out.append(cause)
            continue
        for m, other in enumerate(problems):
            # What callers see is never the cause of a full limit, and a risk causes nothing.
            if m == n or other.actions or other.severity == "risk":
                continue
            # Response times suffer a little before a limit is full; a limit comes after its
            # cause.
            if other.steps[0] > f.steps[-1] if f.actions else m > n:
                continue
            if other.station == f.station and other.pool == f.pool:
                continue
            if filled[m] is not None:
                continue  # it is full because of another part, which is the one to name
            if other.steps[-1] + reader.gap >= f.steps[0] and touched[m] & touched[n]:
                cause = m
                break
        out.append(cause)
    return out


def find_problems(
    model: LoadModel, run: Run, fixes: dict[int, list[Fix]] | None = None
) -> list[Finding]:
    """Return what goes wrong in ``run``, in time order.

    Args:
        model: The model that was run.
        run: The run.
        fixes: Fixes to add, by position in the result.
    """
    reader = Reader(model, run)
    problems = reader.problems()
    led_by = causes(reader, problems)
    out: list[Finding] = []
    for n, f in enumerate(problems):
        station = model.stations[f.station] if f.station is not None else None
        pool = station.pool if station is not None else f.pool
        out.append(
            Finding(
                kind=f.kind,
                severity=f.severity,
                at_s=run.times[f.steps[0]],
                lasts_s=len(f.steps) * run.step_s,
                address=model.pools[pool].address if pool is not None else None,
                members=model.pools[pool].several if pool is not None else [],
                limit=station.dimension if station is not None else None,
                label=station.label if station is not None else None,
                message=reader.message(f),
                worst=min(f.worst, 1e9),
                unit=f.unit,
                actions=sorted({model.actions[i].label for i in reader.touched(f)}),
                caused_by=led_by[n],
                fixes=(fixes or {}).get(n, []),
            )
        )
    return out
