"""What would hold: changes to a model, each played through the profile again.

A fix is never only computed. The change is made to the model and the whole profile is
simulated again; the result then says whether the problem is gone and what breaks next instead.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import partial
from typing import Final

from stackweight.timeline.findings import Problem, Reader, amount, causes
from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel, Pool
from stackweight.timeline.result import Fix, Survival
from stackweight.timeline.rules import Scaling
from stackweight.timeline.scaling import Plan
from stackweight.timeline.simulate import Run

__all__ = ["Tried", "survive", "try_fixes"]

_ROOM: Final = 0.7
"""A changed limit is sized so the peak uses this share of it."""
_MOST_STEPS: Final = 8
_MOST_FIXED: Final = 3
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


def _options(model: LoadModel, run: Run, problem: Problem) -> list[Tried]:
    """Return changes worth trying for a problem, the most likely to hold first."""
    if problem.station is not None:
        station = model.stations[problem.station]
        if station.kind == "queue" and station.dimension != "pool_connections":
            return _more_instances(model, run, station.pool, problem)
        return [_raise_limit(model, problem.station, problem.worst)]
    if problem.pool is None:
        return []
    pool = model.pools[problem.pool]
    if problem.kind == "no_instances":
        return [_never_empty(problem.pool, pool.label)]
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
        if found.grows is not None:
            found.grows, found.source = None, "warm throughput"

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


def _more_instances(model: LoadModel, run: Run, p: int, problem: Problem) -> list[Tried]:
    pool = model.pools[p]
    if pool.group.type == NODE_POOL:
        return [_more_nodes(model, p, problem.worst)]
    ready = run.series.ready[p]
    use = run.series.use[problem.station] if problem.station is not None else None
    if use is None:
        found = run.series.worker_use.get(p)
        use = found if found is not None else [0.0] * len(ready)
        if pool.cpu is not None:
            use = [max(a, b) for a, b in zip(use, run.series.use[pool.cpu], strict=True)]
    # While an event has stopped them all, their use says nothing about how many it takes.
    asks = [u * n if math.isfinite(u) else 0.0 for u, n in zip(use, ready, strict=True)]
    needed = max(asks, default=1.0)
    rule, elastic = pool.group.scaling, pool.group.elastic
    options: list[Tried] = []
    if elastic is not None:
        return [_raise_elastic(p, model, max(needed / max(elastic.high, 1e-9), 1.05))]
    if rule is not None and rule.acts:
        share = rule.target / 100 if rule.target and rule.metric == "cpu" else _ROOM
        most = float(math.ceil(needed / min(share, 0.9)))
        paid, watched = run.series.paid[p], run.series.watched.get(p)
        high = [rule.max if watched is None else watched[n].high for n in range(len(paid))]
        if any(most > high[n] and paid[n] >= high[n] - 1e-6 for n in problem.steps):
            both = _with_nodes(model, p, most)
            if both is not None:
                options.append(both)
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
        early = max(asks[first:], default=needed)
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


def _limit_of(pool: Pool) -> float:
    rule = pool.group.scaling
    return rule.max if rule is not None else pool.instances


def _let_grow(changed: LoadModel, p: int, most: float) -> None:
    """Let a node pool grow to ``most`` nodes, with an autoscaler when it has none."""
    pool = changed.pools[p]
    rule = pool.group.scaling
    if rule is None:
        rule = Scaling("cluster autoscaler", pool.instances, most)
    pool.group.scaling = replace(rule, max=max(rule.max, most))


def _more_nodes(model: LoadModel, p: int, worst: float) -> Tried:
    pool = model.pools[p]
    most = float(math.ceil(worst * _limit_of(pool) - 1e-6))
    return Tried(
        f"{pool.label}: let it grow to {amount(most)} nodes",
        "max nodes",
        most,
        lambda changed: _let_grow(changed, p, most),
    )


def _with_nodes(model: LoadModel, p: int, most: float) -> Tried | None:
    """Return more pods together with the nodes they need, when the nodes run out first."""
    pool = model.pools[p]
    for nodes in model.nodes:
        if len(pool.members) != 1 or nodes.workloads.get(pool.members[0]) != p:
            continue
        pods = {**nodes.pods, pool.members[0]: math.ceil(most)}
        needed = nodes.fitter.packed(nodes.number, pods, None, [0] * nodes.count).nodes
        short = {
            nodes.first + i: float(n)
            for i, n in enumerate(needed)
            if n > _limit_of(model.pools[nodes.first + i])
        }
        if not short:
            return None

        more = [f"{model.pools[q].label} to {amount(n)} nodes" for q, n in short.items()]
        words = f"{pool.label}: let it grow to {amount(most)} pods, and {' and '.join(more)}"
        return Tried(words, "max instances", most, partial(_grow_both, p, most, short))
    return None


def _grow_both(p: int, most: float, nodes: Mapping[int, float], changed: LoadModel) -> None:
    for q, count in nodes.items():
        _let_grow(changed, q, count)
    rule = changed.pools[p].group.scaling
    if rule is not None:
        changed.pools[p].group.scaling = replace(rule, max=max(rule.max, most))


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


def _never_empty(p: int, label: str) -> Tried:
    """Keep one instance of a group that goes to zero."""

    def apply(changed: LoadModel) -> None:
        rule = changed.pools[p].group.scaling
        if rule is not None:
            changed.pools[p].group.scaling = replace(rule, idle=None, min=max(rule.min, 1.0))

    return Tried(
        f"{label}: keep one instance when there is nothing to do", "min instances", 1, apply
    )


def _at_least(plan: Plan, least: float, most: float) -> Plan:
    """Return a plan whose bounds let a group have as many instances."""
    low = None if plan.min is None else max(plan.min, least)
    high = None if plan.max is None else max(plan.max, most, least)
    return replace(plan, min=low, max=high)


def _bounds(
    p: int, label: str, least: float, most: float, setting: str, value: float, words: str
) -> Tried:
    def apply(changed: LoadModel) -> None:
        pool = changed.pools[p]
        if pool.group.scaling is not None:
            rule = pool.group.scaling
            fewest = least if setting == "min instances" else 0.0
            plans = tuple(_at_least(plan, fewest, most) for plan in rule.plans)
            pool.group.scaling = replace(rule, min=least, max=max(most, least), plans=plans)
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


def _to_solve(reader: Reader) -> list[Problem]:
    """Return the limits that break, those that no other one led to first."""
    problems = reader.problems()
    led_by = causes(reader, problems)
    found = [
        (led_by[n] is not None, n, p)
        for n, p in enumerate(problems)
        if not p.actions and p.severity in ("breaks", "slows")
    ]
    return [p for _, _, p in sorted(found, key=lambda f: f[:2])]


def _still(problem: Problem, after: list[Problem]) -> bool:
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
    reader = Reader(model, run)
    problems = reader.problems()
    led_by = causes(reader, problems)
    out: dict[int, list[Fix]] = {}
    for n, problem in enumerate(problems):
        # A problem that another one led to goes away with its cause.
        if problem.actions or led_by[n] is not None or problem.severity not in ("breaks", "slows"):
            continue
        if len(out) >= _MOST_FIXED:
            break
        seen = any(_still(problems[m], [problem]) for m in out)
        if seen:
            continue
        for option in _options(model, run, problem):
            changed = _changed(model, [option])
            again = play(changed)
            after = Reader(changed, again)
            left = after.problems()
            next_break = next(iter(_to_solve(after)), None)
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
    """Find the changes that together carry the system through the profile, and no more of them.

    The first problem is fixed, the profile is played again, the next problem is fixed, and so
    on until nothing breaks. A limit that filled up only because something else was slow needs
    no change once that is fixed, so each change is then left out in turn, and stays out when
    the rest holds without it. Returns None when nothing breaks to begin with.
    """
    chosen: list[Tried] = []
    current, played = model, run
    problems = _to_solve(Reader(model, run))
    while problems and len(chosen) < _MOST_STEPS:
        options = [o for f in problems[:2] for o in _options(current, played, f)]
        best: tuple[tuple[int, int], Tried, LoadModel, Run, list[Problem]] | None = None
        for option in options[:3]:
            changed = _changed(current, [option])
            again = play(changed)
            left = _to_solve(Reader(changed, again))
            score = (len(left), sum(len(f.steps) for f in left))
            if best is None or score < best[0]:
                best = (score, option, changed, again, left)
        if best is None:
            break
        _, option, current, played, problems = best
        chosen.append(option)
    if not chosen:
        return None
    if not problems:
        chosen = _needed(model, play, chosen)
    return _told(model, play, chosen, _Bill(extra, bigger))


def _needed(model: LoadModel, play: Play, chosen: Sequence[Tried]) -> list[Tried]:
    """Leave out the changes that the others hold without, the first ones first."""
    kept = list(chosen)
    for change in chosen:
        rest = [c for c in kept if c is not change]
        if not rest:
            break
        without = _changed(model, rest)
        if not _to_solve(Reader(without, play(without))):
            kept = rest
    return kept


def _told(model: LoadModel, play: Play, chosen: Sequence[Tried], bill: _Bill) -> Survival:
    """Say what each change does on top of the ones before it, and what it adds to the bill."""
    steps: list[Fix] = []
    current, problems = model, list[Problem]()
    for change in chosen:
        current = _changed(current, [change])
        played = play(current)
        reader = Reader(current, played)
        problems = _to_solve(reader)
        usd, name = bill.add(change, current, played)
        steps.append(
            Fix(
                do=change.do,
                setting=change.setting,
                value=change.value,
                holds=not problems,
                then=reader.message(problems[0]) if problems else None,
                usd_per_month=usd,
                instance_class=name,
            )
        )
    return Survival(steps=steps, holds=not problems, usd_per_month=bill.total)
