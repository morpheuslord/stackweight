"""Reading a simulation: what goes wrong first, when, why, and what would hold.

Every step where a limit refuses work, a queue is over capacity, credits run out or a goal is
missed belongs to a problem; steps of one problem close together are one finding. A finding
that starts while an earlier one touches the same requests names it as its cause.

A fix is never only computed. The change is made to the model and the whole profile is played
again; the finding then says whether the problem is gone and what breaks next instead.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.model import LoadModel, Station
from stackweight.timeline.result import Finding, FindingKind, Fix, Severity, Survival
from stackweight.timeline.simulate import Run

__all__ = ["Tried", "find_problems", "survive", "try_fixes"]

_JOIN_S: Final = 900.0
"""Two stretches of one problem closer than this are one finding."""
_ROOM: Final = 0.7
"""A changed limit is sized so the peak uses this share of it."""
_LOST: Final = 0.005
_MOST_FIXED: Final = 3
_MOST_STEPS: Final = 8

type Play = Callable[[LoadModel], Run]
type Extra = Callable[[LoadModel, Run], Decimal | None]
type Bigger = Callable[[str, str, float], tuple[str, Decimal | None] | None]


@dataclass(frozen=True, slots=True)
class Tried:
    """A change to a model, in words and as a function."""

    do: str
    setting: str
    value: float
    apply: Callable[[LoadModel], None]
    bigger: tuple[str, str] | None = None
    """For a bigger size: the address and the limit it is for."""


@dataclass(slots=True)
class _Problem:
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
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def amount(value: float) -> str:
    """Write a figure with three digits and thousands separators."""
    if value >= 100:
        return f"{value:,.0f}"
    return f"{value:.3g}"


class _Reader:
    def __init__(self, model: LoadModel, run: Run) -> None:
        self.model = model
        self.run = run
        self.series = run.series
        self.count = len(run.times)
        self.gap = max(1, round(_JOIN_S / run.step_s))

    def problems(self) -> list[_Problem]:
        found: list[_Problem] = []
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
    ) -> list[_Problem]:
        return [
            _Problem(
                kind, severity, station, pool, actions, part, max(figures[n] for n in part), unit
            )
            for part in _runs(steps, self.gap)
        ]

    def _station(self, s: int, station: Station) -> list[_Problem]:
        use, lost = self.series.use[s], self.series.lost[s]
        peak = max(use, default=0.0)
        found: list[_Problem] = []
        if station.kind == "queue":
            pool = self.model.pools[station.pool]
            if peak > 1 or max(lost, default=0.0) > _LOST:
                steps = [n for n in range(self.count) if use[n] > 1.001 or lost[n] > _LOST]
                kind: FindingKind = "overloaded"
                severity: Severity = "slows" if pool.backlog_only else "breaks"
                found += self._split(kind, severity, steps, use, "share of capacity", station=s)
        elif max(lost, default=0.0) > _LOST:
            steps = [n for n in range(self.count) if lost[n] > _LOST]
            kind = "throttled" if station.kind == "rate" else "full"
            found += self._split(kind, "breaks", steps, use, "share of the limit", station=s)
        credits = self.series.credits.get(s)
        if credits is not None and station.burst is not None and station.kind == "queue":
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
                steps = [
                    n for n in range(self.count) if credits[n] <= 1e-6 and use[n] * ratio > 0.95
                ]
                found += self._split(
                    "credits_gone", "slows", steps, use, "share of capacity", station=s
                )
        return found

    def _pool(self, p: int) -> list[_Problem]:
        pool = self.model.pools[p]
        found: list[_Problem] = []
        elastic, rule = pool.group.elastic, pool.group.scaling
        in_use = self.series.worker_use.get(p)
        if in_use is not None and max(in_use, default=0.0) > 1:
            steps = [n for n in range(self.count) if in_use[n] > 1.001]
            kind: FindingKind = "throttled" if elastic is not None else "overloaded"
            severity: Severity = "slows" if pool.backlog_only else "breaks"
            # When the CPU is what fills the workers, the CPU's own finding says so.
            cpu = self.series.use[pool.cpu] if pool.cpu is not None else None
            steps = [n for n in steps if cpu is None or cpu[n] <= 1.001]
            found += self._split(kind, severity, steps, in_use, "share of the limit", pool=p)
        if rule is not None and rule.target is not None:
            busy = self._pressure(p)
            if busy is not None:
                level = rule.target / 100 * 1.1 if rule.metric in ("cpu", "memory") else math.inf
                paid = self.series.paid[p]
                steps = [
                    n for n in range(self.count) if paid[n] >= rule.max - 1e-6 and busy[n] > level
                ]
                if len(steps) * self.run.step_s >= 600:
                    found += self._split(
                        "at_most_instances", "risk", steps, busy, "share of capacity", pool=p
                    )
        ages = self.series.age.get(p)
        goal = self.model.goals.queue_age
        if ages is not None and max(ages, default=0.0) > goal:
            steps = [n for n in range(self.count) if ages[n] > goal]
            found += self._split("queue_age", "slows", steps, ages, "s", pool=p)
        for target, each in pool.connections.items():
            found += self._connections(p, target, each)
        if pool.group.type == "aws_lb":
            found += self._rise(p)
        return found

    def _pressure(self, p: int) -> list[float] | None:
        cpu = self.model.pools[p].cpu
        return self.series.use[cpu] if cpu is not None else None

    def _connections(self, p: int, target: int, each: int) -> list[_Problem]:
        most = self.model.connection_limits.get(target)
        if most is None:
            return []
        opened = [n * each for n in self.series.ready[p]]
        steps = [n for n in range(self.count) if opened[n] > most]
        return self._split("too_many_connections", "risk", steps, opened, "connections", pool=p)

    def _rise(self, p: int) -> list[_Problem]:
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

    def _goals(self) -> list[_Problem]:
        """Find the moments the callers see, one finding for all actions that suffer at once."""
        goals, found = self.model.goals, list[_Problem]()
        kinds: list[tuple[FindingKind, Severity, str, list[list[float]], float | None]] = [
            ("errors", "breaks", "share of requests", self.series.errors, goals.errors),
            ("slow", "slows", "ms", self.series.p95, goals.p95),
        ]
        for kind, severity, unit, figures, goal in kinds:
            if goal is None:
                continue
            broken = {
                i: [n for n, value in enumerate(figures[i]) if value > goal]
                for i, action in enumerate(self.model.actions)
                if action.external and max(figures[i], default=0.0) > goal
            }
            steps = sorted({n for each in broken.values() for n in each})
            for part in _runs(steps, self.gap):
                first, last = part[0], part[-1]
                who = [i for i, each in broken.items() if any(first <= n <= last for n in each)]
                worst = {i: max(figures[i][n] for n in part) for i in who}
                who.sort(key=worst.__getitem__, reverse=True)
                found.append(
                    _Problem(kind, severity, None, None, tuple(who), part, worst[who[0]], unit)
                )
        return found

    def touched(self, problem: _Problem) -> set[int]:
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

    def message(self, f: _Problem) -> str:
        """Say what happened and why, in a sentence or two."""
        run, first = self.run, f.steps[0]
        when, long = clock(run.times[first]), span(len(f.steps) * run.step_s)
        if f.kind in ("errors", "slow"):
            worst = self.model.actions[f.actions[0]].name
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
            return (
                f"{label}: work waits up to {span(f.worst)} in the queue from {when}, over the "
                f"goal of {span(self.model.goals.queue_age)}."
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
        if f.kind == "at_most_instances":
            rule = pool.group.scaling
            most = rule.max if rule is not None else pool.instances
            return (
                f"{label}: at its maximum of {amount(most)} instances from {when} for {long}, "
                "still above its scaling target."
            )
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

    def _station_message(self, f: _Problem, when: str, long: str) -> str:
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
        if f.kind == "overloaded":
            text = f"{what} is over capacity from {when} for {long}, needing {demand} at the worst."
            return text + self._scaling_note(station.pool, f)
        quota = "account quota" if station.is_account_limit else "limit"
        return (
            f"{what}: the {quota} of {amount(station.capacity)} {station.unit} is reached at "
            f"{when} for {long}; {demand} of it is needed and the rest is refused."
        )

    def _scaling_note(self, p: int, f: _Problem) -> str:
        rule = self.model.pools[p].group.scaling
        if rule is None:
            return " Nothing adds instances."
        start = self.run.times[f.steps[0]]
        later = [c for c in self.run.changes.get(p, []) if c.at >= start - 1]
        ready = self.model.pools[p].group.ready_after
        if self.series.paid[p][f.steps[0]] >= rule.max - 1e-6:
            return f" It already has its maximum of {amount(rule.max)} instances."
        if not later:
            return " Its scaling rule does not react."
        wait = later[0].at - start
        return (
            f" Scaling reacts {span(wait)} later and a new instance needs another "
            f"{span(ready)} to serve."
        )


_RANK: Final = {"breaks": 0, "slows": 1, "costs": 2, "risk": 3}


def _causes(reader: _Reader, problems: Sequence[_Problem]) -> list[int | None]:
    """Return the position of the earlier problem that led to each one, if one did."""
    touched = [reader.touched(p) for p in problems]
    out: list[int | None] = []
    for n, f in enumerate(problems):
        cause: int | None = None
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
    reader = _Reader(model, run)
    problems = reader.problems()
    causes = _causes(reader, problems)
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
                address=model.pools[pool].label if pool is not None else None,
                limit=station.dimension if station is not None else None,
                label=station.label if station is not None else None,
                message=reader.message(f),
                worst=min(f.worst, 1e9),
                unit=f.unit,
                actions=sorted(model.actions[i].name for i in reader.touched(f)),
                caused_by=causes[n],
                fixes=(fixes or {}).get(n, []),
            )
        )
    return out


# Fixes -----------------------------------------------------------------------------------------


def _options(model: LoadModel, run: Run, problem: _Problem) -> list[Tried]:
    """Return changes worth trying for a problem, the most likely to hold first."""
    if problem.station is not None:
        station = model.stations[problem.station]
        if station.kind == "queue" and station.dimension != "pool_connections":
            return _more_instances(model, run, station.pool, problem)
        return [_raise_limit(model, problem.station, problem.worst)]
    if problem.pool is None:
        return []
    pool = model.pools[problem.pool]
    if problem.kind == "throttled" and pool.group.elastic is not None:
        return [_raise_elastic(problem.pool, model, problem.worst)]
    if problem.kind in ("overloaded", "at_most_instances", "queue_age"):
        return _more_instances(model, run, problem.pool, problem)
    return []


def _nice(value: float) -> float:
    """Round a limit up to two digits, as a person would ask for it."""
    if value <= 10:
        return math.ceil(value)
    size = 10.0 ** (math.floor(math.log10(value)) - 1)
    return float(math.ceil(value / size - 1e-9) * size)


def _raise_limit(model: LoadModel, s: int, worst: float) -> Tried:
    station = model.stations[s]
    label = model.pools[station.pool].label
    value = _nice(station.capacity * worst / 0.8)

    def apply(changed: LoadModel) -> None:
        found = changed.stations[s]
        ratio = value / found.capacity
        found.capacity = value
        if found.burst is not None:
            found.burst = replace(found.burst, baseline=found.burst.baseline * ratio)
        if found.dimension == "pool_connections":
            found.servers = max(1, round(value / 1000))
        if found.autoscale is not None:
            most = max(found.autoscale.max, value)
            found.autoscale = replace(
                found.autoscale, max=most, min=max(found.autoscale.min, value)
            )
        if found.source == "on_demand":
            found.source = "warm throughput"

    if station.dimension == "pool_connections":
        size = max(1, round(value / 1000))
        return Tried(
            f"{label}: raise the {station.label} to {size} per instance",
            "connections per instance",
            size,
            apply,
        )
    what = "ask for a quota of" if station.is_account_limit else f"raise {station.label} to"
    return Tried(f"{label}: {what} {amount(value)} {station.unit}", station.label, value, apply)


def _raise_elastic(p: int, model: LoadModel, worst: float) -> Tried:
    elastic = model.pools[p].group.elastic
    high = elastic.high if elastic is not None else 1.0
    name = elastic.hard_limit if elastic is not None else "limit"
    value = _nice(high * worst / 0.8)

    def apply(changed: LoadModel) -> None:
        group = changed.pools[p].group
        if group.elastic is not None:
            group.elastic = replace(group.elastic, high=value)
        for s in changed.pools[p].stations:
            station = changed.stations[s]
            if station.dimension == "function_invocation_per_s":
                station.capacity *= value / high

    return Tried(f"{model.pools[p].label}: raise the {name} to {amount(value)}", name, value, apply)


def _more_instances(model: LoadModel, run: Run, p: int, problem: _Problem) -> list[Tried]:
    pool = model.pools[p]
    ready = run.series.ready[p]
    use = run.series.use[problem.station] if problem.station is not None else None
    if use is None:
        found = run.series.worker_use.get(p)
        use = found if found is not None else [0.0] * len(ready)
        if pool.cpu is not None:
            use = [max(a, b) for a, b in zip(use, run.series.use[pool.cpu], strict=True)]
    needed = max((u * n for u, n in zip(use, ready, strict=True)), default=1.0)
    rule, elastic = pool.group.scaling, pool.group.elastic
    options: list[Tried] = []
    if elastic is not None:
        return [_raise_elastic(p, model, max(needed / max(elastic.high, 1e-9), 1.05))]
    if rule is not None:
        share = rule.target / 100 if rule.target and rule.metric == "cpu" else _ROOM
        most = float(math.ceil(needed / min(share, 0.9)))
        paid = run.series.paid[p]
        if most > rule.max and any(paid[n] >= rule.max - 1e-6 for n in problem.steps):
            options.append(
                _bounds(
                    p,
                    pool.label,
                    rule.min,
                    most,
                    "max instances",
                    most,
                    f"let it grow to {amount(most)} instances",
                )
            )
        first = problem.steps[0]
        early = max(
            (u * n for u, n in zip(use[first:], ready[first:], strict=True)), default=needed
        )
        least = float(math.ceil(early / 0.85))
        options.append(
            _bounds(
                p,
                pool.label,
                least,
                max(rule.max, least),
                "min instances",
                least,
                f"keep at least {amount(least)} instances ready before the rise "
                "(a scheduled action)",
            )
        )
        return options
    if _single(pool.group.type):
        factor = 2.0 ** math.ceil(math.log2(max(needed / max(pool.instances, 1e-9) / _ROOM, 1.01)))
        options.append(_bigger(p, model, problem.station, factor))
        return options
    count = float(math.ceil(needed / _ROOM))

    def apply(changed: LoadModel) -> None:
        changed.pools[p].instances = count

    options.append(
        Tried(
            f"{pool.label}: run {amount(count)} instances instead of {amount(pool.instances)}",
            "instances",
            count,
            apply,
        )
    )
    return options


def _single(kind: str) -> bool:
    """Whether a resource is one machine by nature, so it grows by size and not by count."""
    return any(
        word in kind
        for word in (
            "db_instance",
            "rds_",
            "sql_",
            "postgresql",
            "mysql",
            "mssql",
            "elasticache",
            "redis",
            "volume",
            "efs",
            "nat_gateway",
            "service",
        )
    )


def _bounds(
    p: int, label: str, least: float, most: float, setting: str, value: float, words: str
) -> Tried:
    def apply(changed: LoadModel) -> None:
        pool = changed.pools[p]
        if pool.group.scaling is not None:
            pool.group.scaling = replace(pool.group.scaling, min=least, max=max(most, least))
        pool.instances = max(pool.instances, least)

    return Tried(f"{label}: {words}", setting, value, apply)


def _bigger(p: int, model: LoadModel, s: int | None, factor: float) -> Tried:
    stations = [s] if s is not None else list(model.pools[p].stations)

    def apply(changed: LoadModel) -> None:
        for index in stations:
            station = changed.stations[index]
            station.capacity *= factor
            if station.dimension == "queries":
                station.servers = max(1, round(station.servers * factor))
            if station.dimension == "cpu_ms_per_s":
                station.servers = max(1, -int(-station.capacity // 1000))
            if station.burst is not None:
                station.burst = replace(
                    station.burst,
                    baseline=station.burst.baseline * factor,
                    ceiling=station.burst.ceiling * factor,
                )

    what = model.stations[s].label if s is not None else "capacity"
    limit = model.stations[s].dimension if s is not None else ""
    return Tried(
        f"{model.pools[p].label}: a size with {factor:.0f} times the {what}",
        what,
        factor,
        apply,
        (model.pools[p].members[0], limit),
    )


def _changed(model: LoadModel, tried: Sequence[Tried]) -> LoadModel:
    out = copy.deepcopy(model)
    for change in tried:
        change.apply(out)
    return out


def _worst_first(problems: list[_Problem]) -> list[_Problem]:
    return [p for p in problems if not p.actions and p.severity in ("breaks", "slows")]


def _still(problem: _Problem, after: list[_Problem]) -> bool:
    return any(
        o.kind == problem.kind and o.station == problem.station and o.pool == problem.pool
        for o in after
    )


class _Bill:
    """Adds up what a series of changes costs: counts by estimate, classes by their price."""

    def __init__(self, extra: Extra | None, bigger: Bigger | None) -> None:
        self.added = extra
        self.bigger = bigger
        self.counts: Decimal | None = Decimal(0) if extra is not None else None
        self.classes: dict[tuple[str, str], tuple[float, Decimal | None]] = {}

    def add(self, option: Tried, changed: LoadModel, run: Run) -> tuple[Decimal | None, str | None]:
        """Return what ``option`` adds to the changes before it, and the class it needs."""
        if option.bigger is not None:
            times, before = self.classes.get(option.bigger, (1.0, Decimal(0)))
            times *= option.value
            found = self.bigger(*option.bigger, times) if self.bigger is not None else None
            usd = found[1] if found is not None else None
            self.classes[option.bigger] = (times, usd)
            step = usd - before if usd is not None and before is not None else None
            return step, found[0] if found is not None else None
        if self.added is None:
            return None, None
        total, before = self.added(changed, run), self.counts
        self.counts = total
        return (total - before if total is not None and before is not None else None), None

    @property
    def total(self) -> Decimal | None:
        """Everything the changes add, or None when some of it is not known."""
        parts = [self.counts, *(usd for _, usd in self.classes.values())]
        known = [p for p in parts if p is not None]
        return sum(known, Decimal(0)) if len(known) == len(parts) else None


def try_fixes(
    model: LoadModel, run: Run, play: Play, extra: Extra | None = None, bigger: Bigger | None = None
) -> dict[int, list[Fix]]:
    """Try changes for the first few problems, each by itself.

    Args:
        model: The model that was run.
        run: Its run.
        play: Runs a changed model through the same profile.
        extra: Returns what a changed model costs more per month, when prices are known.
        bigger: Finds a class with more of a limit, and what it adds per month.

    Returns:
        Fixes by the position of the finding they are for.
    """
    reader = _Reader(model, run)
    problems = reader.problems()
    causes = _causes(reader, problems)
    out: dict[int, list[Fix]] = {}
    for n, problem in enumerate(problems):
        # A problem that another one led to goes away with its cause.
        if problem.actions or causes[n] is not None or problem.severity not in ("breaks", "slows"):
            continue
        if len(out) >= _MOST_FIXED:
            break
        seen = any(_still(problems[m], [problem]) for m in out)
        if seen:
            continue
        for option in _options(model, run, problem):
            changed = _changed(model, [option])
            again = play(changed)
            after = _Reader(changed, again)
            left = after.problems()
            next_break = next(iter(_worst_first(left)), None)
            usd, name = _Bill(extra, bigger).add(option, changed, again)
            out.setdefault(n, []).append(
                Fix(
                    do=option.do,
                    setting=option.setting,
                    value=option.value,
                    holds=not _still(problem, left),
                    then=after.message(next_break) if next_break is not None else None,
                    usd_per_month=usd,
                    instance_class=name,
                )
            )
    return out


def survive(
    model: LoadModel, run: Run, play: Play, extra: Extra | None = None, bigger: Bigger | None = None
) -> Survival | None:
    """Find the changes that together carry the system through the profile.

    The first problem is fixed, the profile is played again, the next problem is fixed, and so
    on until nothing breaks. Returns None when nothing breaks to begin with.
    """
    steps: list[Fix] = []
    current, played = model, run
    bill = _Bill(extra, bigger)
    problems = _worst_first(_Reader(model, run).problems())
    while problems and len(steps) < _MOST_STEPS:
        options = [o for f in problems[:2] for o in _options(current, played, f)]
        best: tuple[tuple[int, int], Tried, LoadModel, Run, list[_Problem]] | None = None
        for option in options[:3]:
            changed = _changed(current, [option])
            again = play(changed)
            left = _worst_first(_Reader(changed, again).problems())
            score = (len(left), sum(len(f.steps) for f in left))
            if best is None or score < best[0]:
                best = (score, option, changed, again, left)
        if best is None:
            break
        _, chosen, current, played, problems = best
        usd, name = bill.add(chosen, current, played)
        steps.append(
            Fix(
                do=chosen.do,
                setting=chosen.setting,
                value=chosen.value,
                holds=not problems,
                then=_Reader(current, played).message(problems[0]) if problems else None,
                usd_per_month=usd,
                instance_class=name,
            )
        )
    if not steps:
        return None
    return Survival(steps=steps, holds=not problems, usd_per_month=bill.total)
