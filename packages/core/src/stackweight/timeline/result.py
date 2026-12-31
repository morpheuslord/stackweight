"""What a simulation gives back: series for charts, findings, cost and assumptions.

Series hold at most :data:`MOST_POINTS` points. When a simulation has more steps, several are
put into one point: rates are averaged, and utilisation, response times, errors and waits keep
the worst step, so a short problem never disappears from a chart.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import date
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.pricing.money import Amount
from stackweight.timeline.certainty import (
    Crowded,
    busiest,
    counted_from,
    limits_of,
    on_way,
    unsure_from,
)
from stackweight.timeline.distribution import time_quantiles
from stackweight.timeline.facts import FACTS
from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel
from stackweight.timeline.parts import Shown
from stackweight.timeline.profiles import Curve
from stackweight.timeline.scaled import tracks_of
from stackweight.timeline.scales import ScaleTrack
from stackweight.timeline.simulate import Run, Series
from stackweight.timeline.system import System

__all__ = [
    "MOST_POINTS",
    "ActionSeries",
    "Assumption",
    "CostSeries",
    "EventInfo",
    "Finding",
    "FindingKind",
    "Fix",
    "LimitSeries",
    "PoolSeries",
    "ProfileInfo",
    "Severity",
    "Survival",
    "Timeline",
    "TimelineSummary",
    "assumptions_of",
    "series_of",
]

MOST_POINTS: Final = 288
"""Most points of a series: five minutes each for a day."""
_QUIET_LIMIT: Final = 0.05
"""Limits that never use more than this share are left out of the series."""
_MOST_LIMITS: Final = 200
_TAIL: Final = 0.05
"""The share of the requests that take longer than the 95th percentile."""
_EVEN: Final = 1.05
"""Instances whose shares differ by less are as good as alike."""

type Severity = Literal["breaks", "slows", "costs", "risk"]
type FindingKind = Literal[
    "overloaded",
    "throttled",
    "full",
    "credits_gone",
    "surplus_credits",
    "at_most_instances",
    "slow",
    "errors",
    "queue_age",
    "too_many_connections",
    "sharp_rise",
    "no_instances",
    "flapping",
    "unseen_load",
    "uneven",
    "unnoticed",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ProfileInfo(_Model):
    """The load profile that was simulated.

    Attributes:
        kind: The kind of profile.
        duration_s: The time it covers.
        step_s: Length of a simulated step.
        repeats: Whether it starts again when it ends.
        mean: Its average, as a multiple of the drivers' average load.
        peak: Its highest value.
        peak_at_s: When that is.
    """

    kind: str
    duration_s: float
    step_s: float
    repeats: bool
    mean: float
    peak: float
    peak_at_s: float


class EventInfo(_Model):
    """Something that happens during the profile, to draw on a chart.

    Attributes:
        label: Its name.
        at_s: When it starts.
        lasts_s: How long it lasts.
        addresses: What it happens to; empty for a cache that starts empty.
        capacity: The share of their capacity that is left.
        slower: How many times longer they take to answer.
    """

    label: str
    at_s: float
    lasts_s: float
    addresses: list[str] = []
    capacity: float = 1.0
    slower: float = 1.0


class ActionSeries(_Model):
    """One action over time.

    Attributes:
        action: The action.
        external: Whether clients wait for it; False for work from a queue or a schedule.
        offered_per_s: Events a second that clients or jobs start.
        attempts_per_s: The same with every retry.
        served_per_s: Events a second that succeed.
        error_rate: Share of the events that fail after every retry.
        mean_ms: Average response time.
        p50_ms: Half of the requests are faster.
        p95_ms: 95% are faster.
        p99_ms: 99% are faster.
        p95_low_ms: The low end of the 95th percentile, where something on the action's way is more
            than 85% busy and chance decides; the same figure elsewhere. None when that never
            happens.
        p95_high_ms: The high end of it.
        routes: Who gets how many of its requests, when several groups do.
    """

    action: str
    external: bool = True
    offered_per_s: list[float]
    attempts_per_s: list[float]
    served_per_s: list[float]
    error_rate: list[float]
    mean_ms: list[float]
    p50_ms: list[float]
    p95_ms: list[float]
    p99_ms: list[float]
    p95_low_ms: list[float] | None = None
    p95_high_ms: list[float] | None = None
    routes: list[RouteSeries] = []


class RouteSeries(_Model):
    """The requests of an action that go to one of its groups, over time.

    Attributes:
        to: What handles them.
        is_copy: They are copies, whose answers nobody waits for.
        attempts_per_s: How many come a second, retries included.
        error_rate: Share of them that fail.
        p95_ms: 95% of their answers are faster.
    """

    to: str
    is_copy: bool = False
    attempts_per_s: list[float]
    error_rate: list[float]
    p95_ms: list[float]


class LimitSeries(_Model):
    """How much of one limit is used over time.

    Attributes:
        address: The resource, or the group it stands for: the first of them when they are
            written one by one.
        members: The resources, when there are several.
        limit: What is limited, as in the steady ``limits``.
        label: The same in words.
        use: Demand as a share of what the limit sustains with the instances serving then;
            above 1 the rest waits or is refused.
        lost: Share of the arriving work that was refused or given up.
        credits: Share of the burst credits left, for limits that have some.
        capacity: The capacity, for tables whose throughput scales.
    """

    address: str
    members: list[str] = []
    limit: str
    label: str
    use: list[float]
    lost: list[float]
    credits: list[float] | None = None
    capacity: list[float] | None = None


class PoolSeries(_Model):
    """The instances of one group over time.

    Attributes:
        address: The resource, or the group it stands for: the first of them when they are
            written one by one.
        members: The resources, when there are several.
        scales_by: The rule that changes the count, or None when nothing does.
        serving: Instances that serve requests.
        paid: Instances paid for, those still starting included.
        hosts: Machines behind its containers.
        in_use: Share of the workers, or of the runs allowed at once, that are taken.
        waiting: Events waiting, for work from a queue.
        oldest_s: How long the oldest of them waits.
        cold_share: Share of requests that start a new environment.
        busiest: The work of its busiest instance over that of an average one, where a balancer
            doesn't share it evenly.
        changes: Times at which the wanted count changed: ``[time, before, after, metric]``.
    """

    address: str
    members: list[str] = []
    scales_by: str | None = None
    serving: list[float]
    paid: list[float]
    hosts: list[float] | None = None
    in_use: list[float] | None = None
    waiting: list[float] | None = None
    oldest_s: list[float] | None = None
    cold_share: list[float] | None = None
    busiest: list[float] | None = None
    changes: list[tuple[float, float, float, float]] = []


class Fix(_Model):
    """One change that was tried by running the simulation again with it.

    Attributes:
        do: What to change, in words.
        setting: The setting it changes, such as ``max instances``.
        value: Its new value.
        holds: Whether this problem is gone with it.
        then: The first thing that still breaks with it, when something does.
        usd_per_month: What it adds to the monthly cost if the profile repeats all month;
            None when that is not known.
        instance_class: For a bigger size, the cheapest class known to be large enough.
    """

    do: str
    setting: str
    value: float
    instance_class: str | None = None
    holds: bool
    then: str | None = None
    usd_per_month: Amount | None = None


class Finding(_Model):
    """Something that goes wrong, or nearly, and when.

    Attributes:
        kind: What sort of problem it is.
        severity: ``breaks`` (requests fail or a queue grows without end), ``slows`` (a goal
            for time is missed), ``costs`` (an extra charge) or ``risk`` (nothing breaks, but
            a real system may).
        at_s: When it starts.
        lasts_s: How long it lasts in all.
        address: Where.
        members: The resources, when there are several.
        limit: The limit, as in ``limits``.
        label: The limit in words.
        message: What happens and why.
        worst: The worst figure reached, in ``unit``.
        unit: Its unit.
        actions: The actions it touches.
        caused_by: The position in ``findings`` of the problem that led to it, if one did.
        fixes: Changes that were tried.
    """

    kind: FindingKind
    severity: Severity
    at_s: float
    lasts_s: float
    address: str | None = None
    members: list[str] = []
    limit: str | None = None
    label: str | None = None
    message: str
    worst: float
    unit: str
    actions: list[str] = []
    caused_by: int | None = None
    fixes: list[Fix] = []


class Survival(_Model):
    """The changes that together carry the system through the profile.

    Attributes:
        steps: The changes in the order they were found, each needed after the ones before.
        holds: Whether nothing breaks with all of them.
        usd_per_month: What they add to the monthly cost together, when known.
    """

    steps: list[Fix]
    holds: bool
    usd_per_month: Amount | None = None


class CostSeries(_Model):
    """What the simulated time costs, hour by hour.

    Attributes:
        starts_s: The start of each hour (or of the last, shorter part).
        usd: The cost of each.
        total_usd: Their sum.
        usd_per_month: The monthly cost when the profile repeats all month, from the same
            prices, tiers and allowances as the estimate.
        steady_usd_per_month: The estimate without a profile, for comparison.
        extra_usd: For a profile that does not repeat, what it costs beyond the same time at
            the usual load.
        average_instances: Average instances paid for, by group that scales.
        per_instance_hour: What one more instance adds to the cost of an hour, by group.
        note: How to read it.
    """

    starts_s: list[float]
    usd: list[Amount]
    total_usd: Amount
    usd_per_month: Amount | None
    steady_usd_per_month: Amount | None
    extra_usd: Amount | None = None
    average_instances: dict[str, float] = {}
    per_instance_hour: dict[str, Amount] = {}
    note: str


class Assumption(_Model):
    """A figure the simulation used that the stack's code does not say.

    Attributes:
        id: The fact's name in the load model reference.
        what: What it is.
        value: The figure.
        unit: Its unit.
        basis: ``documented``, ``derived`` or ``assumed``.
        note: How it was derived or why it was assumed.
        url: The page it was read on.
        read: When it was read.
    """

    id: str
    what: str
    value: float
    unit: str
    basis: Literal["documented", "derived", "assumed"]
    note: str | None = None
    url: str | None = None
    read: date | None = None


class TimelineSummary(_Model):
    """The simulation in a few figures.

    Attributes:
        requests: Requests that clients made, retries left out.
        failed: How many of them failed after every retry.
        error_rate: The share that failed.
        worst_p95_ms: The slowest action's worst 95th percentile.
        worst_action: That action.
        first_problem: The first thing that breaks, in words.
        holds: Whether nothing breaks.
    """

    requests: float
    failed: float
    error_rate: float
    worst_p95_ms: float
    worst_action: str | None
    first_problem: str | None
    holds: bool


class Timeline(_Model):
    """A load profile played through the stack.

    Attributes:
        profile: The profile.
        summary: The outcome in a few figures.
        events: What happens on the way.
        times_s: The start of each point of every series.
        actions: Series per action.
        limits: Series per limit, the fullest first; limits that stay under 5% are left out.
        pools: Series per group of instances that changes, waits or has workers.
        findings: What goes wrong, in time order.
        survival: The changes that would hold, when something breaks.
        cost: The cost over the same time, when prices are known.
        assumptions: The figures used that the code does not say.
        gaps: ``[address, limit, reason]`` for what could not be assessed.
        scaling: Every part that can scale: where its instances are over the time, and each change
            with its reason and what it costs.
    """

    profile: ProfileInfo
    summary: TimelineSummary
    events: list[EventInfo] = []
    times_s: list[float]
    actions: list[ActionSeries]
    limits: list[LimitSeries]
    pools: list[PoolSeries]
    findings: list[Finding] = []
    survival: Survival | None = None
    cost: CostSeries | None = None
    assumptions: list[Assumption] = []
    gaps: list[tuple[str, str, str]] = Field(default_factory=list)
    scaling: list[ScaleTrack] = []


def _rounded(value: float) -> float:
    """Keep five digits, which is more than the model is good for, and small files."""
    if value == 0 or not math.isfinite(value):
        return 0.0 if value == 0 else 1e9
    return float(f"{value:.5g}")


def _mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def _pack(
    values: Sequence[float], size: int, how: Callable[[Sequence[float]], float]
) -> list[float]:
    if size == 1:
        return [_rounded(v) for v in values]
    return [_rounded(how(values[i : i + size])) for i in range(0, len(values), size)]


def assumptions_of(facts: set[str]) -> list[Assumption]:
    """Return the facts used as they are shown: assumed first, then derived, then documented."""
    order = {"assumed": 0, "derived": 1, "documented": 2}
    chosen = sorted((FACTS[f] for f in facts), key=lambda f: (order[f.basis], f.id))
    return [
        Assumption(
            id=f.id,
            what=f.what,
            value=f.value,
            unit=f.unit,
            basis=f.basis,
            note=f.note,
            url=f.url,
            read=f.read,
        )
        for f in chosen
    ]


def _action(
    action: Shown,
    ends: tuple[list[float], list[float]] | None,
    size: int,
    routes: list[RouteSeries],
) -> ActionSeries:
    offered, attempts, served, errors, mean, p50, p95, p99 = action.figures
    return ActionSeries(
        action=action.name,
        external=action.external,
        offered_per_s=_pack(offered, size, _mean),
        attempts_per_s=_pack(attempts, size, _mean),
        served_per_s=_pack(served, size, _mean),
        error_rate=_pack(errors, size, max),
        mean_ms=_pack(mean, size, max),
        p50_ms=_pack(p50, size, max),
        p95_ms=_pack(p95, size, max),
        p99_ms=_pack(p99, size, max),
        # A measurement may fall on any of the steps behind a point.
        p95_low_ms=_pack(ends[0], size, min) if ends else None,
        p95_high_ms=_pack(ends[1], size, max) if ends else None,
        routes=routes,
    )


def _routes(model: LoadModel, series: Series, action: Shown, size: int) -> list[RouteSeries]:
    """Return who gets how many of an action's requests, when it is more than one group."""
    if len(action.members) < 2:
        return []
    return [
        RouteSeries(
            to=model.pools[handler].label
            if (handler := model.actions[i].handler) >= 0
            else model.actions[i].name,
            is_copy=model.actions[i].is_copy,
            attempts_per_s=_pack(series.attempts[i], size, _mean),
            error_rate=_pack([1 - kept for kept in series.split[i].kept], size, max),
            p95_ms=_pack(series.p95[i], size, max),
        )
        for i in action.members
        if model.actions[i].is_copy or not model.actions[i].is_aside
    ]


def _ranges(
    model: LoadModel, series: Series, action: Shown
) -> tuple[list[float], list[float]] | None:
    """Return the low and the high end of an action's 95th percentile at each step."""
    if len(action.members) == 1:
        return _range(model, series, action.members[0])
    each = [(i, _range(model, series, i)) for i in action.members if not model.actions[i].is_aside]
    if all(found is None for _, found in each):
        return None
    p95 = action.figures[6]
    low, high = list(p95), list(p95)
    for n, time in enumerate(p95):
        total = math.fsum(series.served[i][n] for i, _ in each)
        for i, found in each:
            own = series.p95[i][n]
            if found is None or total <= 0 or own <= 0:
                continue
            # Each group's own chance moves the mix by the share it has in it.
            share = series.served[i][n] / total
            low[n] += share * time * (found[0][n] / own - 1)
            high[n] += share * time * (found[1][n] / own - 1)
    return low, high


def _with_luck(
    action: Shown, ends: tuple[list[float], list[float]] | None, luck: Sequence[Shown],
    *, by_chance: bool = False,
) -> tuple[list[float], list[float]] | None:  # fmt: skip
    """Widen the ends by what it makes when scaling notices a load early, or late.

    Args:
        action: The action.
        ends: Its ends without that; None when nothing is close to full.
        luck: The same action in the usual, the early and the late case; nothing when that makes no
            difference.
        by_chance: Its group may have had another count before the load moved.
    """
    if not luck:
        return ends
    p95 = action.figures[6]
    low, high = ends if ends is not None else (list(p95), list(p95))
    plays = list(zip(*(play.figures[6] for play in luck), strict=True))
    joined = max(round(len(p95) / len(plays)), 1)
    for n, time in enumerate(p95):
        usual, *others = plays[min(n // joined, len(plays) - 1)]
        if usual <= 0:
            continue
        least, most = (time * end(usual, *others) / usual for end in (min, max))
        # What waits by chance and when it is noticed have nothing to do with each other.
        # Both together make it no shorter than one after the other does.
        both = low[n] * least / time if time > 0 else 0.0
        if by_chance and time > 0:
            # With another count it is another queue, and what waits in it varies as much.
            low[n], high[n] = both, high[n] * most / time
            continue
        low[n] = max(time - math.hypot(time - low[n], time - least), both)
        high[n] = time + math.hypot(high[n] - time, most - time)
    return [max(x, 0.0) for x in low], high


def _worked_off(model: LoadModel, series: Series, i: int, count: int) -> list[Crowded | None]:
    """Return the queue that old instances still work off at each step, when others have joined.

    The group isn't close to full then, but these are.
    """
    out: list[Crowded | None] = [None] * count
    own = {leg.station for leg in model.actions[i].legs if leg.station >= 0}
    varies = max((model.stations[s].spread for s in own), default=0.0)
    for leg in series.beside.get(i, ()):
        for n, one in enumerate(leg):
            if one.left > 0 and one.older > _TAIL:
                out[n] = Crowded(1.0, 1.0, wobble=one.wobble, count=one.left, varies=varies)
    return out


def _range(model: LoadModel, series: Series, i: int) -> tuple[list[float], list[float]] | None:
    """Return the low and the high end of the 95th percentile of one of the model's actions."""
    times = series.p95[i]
    own = {leg.station for leg in model.actions[i].legs if leg.station >= 0}
    busy = [(series.use[s], model.stations[s].pool) for s in own]
    handler = model.actions[i].handler
    if handler in series.worker_use:
        busy.append((series.worker_use[handler], handler))
    starts = [unsure_from(model, p, max(series.ready[p], default=1.0)) for _, p in busy]
    unsure = [
        any(use[n] >= start for (use, _), start in zip(busy, starts, strict=True))
        for n in range(len(times))
    ]
    older = _worked_off(model, series, i, len(times))
    if not any(unsure) and not any(older):
        return None
    # A profile may be busy from its first step to its last, so its quietest step says nothing.
    rest = System(model)
    idle = time_quantiles(rest.at_rest[i], rest.rest_variance[i], (0.95,))[0]
    everyone = range(len(model.pools))
    low, high, changed = list(times), list(times), False
    for n, time in enumerate(times):
        crowded = older[n]
        if crowded is None and not unsure[n]:
            continue
        crowded = crowded or busiest(
            on_way(
                model,
                i,
                [attempts[n] for attempts in series.attempts],
                [use[n] for use in series.use],
                [series.worker_use[p][n] if p in series.worker_use else 0.0 for p in everyone],
                [ready[n] for ready in series.ready],
                [wobble[n] for wobble in series.wobble],
                [wobble[n] for wobble in series.door_wobble],
            )
        )
        if crowded is not None:
            few = counted_from(series.served[i][n], 0.95)
            low[n], high[n] = limits_of(time, idle, crowded, counted=few, tail=True)
            changed = True
    return (low, high) if changed else None


def series_of(model: LoadModel, run: Run, curve: Curve, kind: str) -> Timeline:
    """Turn a run into its public form, without findings and cost."""
    series, count = run.series, len(run.times)
    size = max(1, math.ceil(count / MOST_POINTS))
    seen = series.shown(model)
    actions = [
        _action(
            action,
            _with_luck(
                action,
                _ranges(model, series, action),
                [play.shown(model)[n] for play in (run.luck or ())[:3]],
                by_chance=run.luck is not None
                and not run.luck.by_chance.isdisjoint(action.members),
            ),
            size,
            _routes(model, series, action, size),
        )
        for n, action in enumerate(seen)
    ]
    peaks = sorted(((max(u, default=0.0), s) for s, u in enumerate(series.use)), reverse=True)
    limits = []
    for peak, s in peaks[:_MOST_LIMITS]:
        if peak < _QUIET_LIMIT:
            break
        station = model.stations[s]
        saved, capacity = series.credits.get(s), series.capacity.get(s)
        limits.append(
            LimitSeries(
                address=model.pools[station.pool].address,
                members=model.pools[station.pool].several,
                limit=station.dimension,
                label=station.label,
                use=_pack(series.use[s], size, max),
                lost=_pack(series.lost[s], size, max),
                credits=_pack(saved, size, min) if saved is not None else None,
                capacity=_pack(capacity, size, min) if capacity is not None else None,
            )
        )
    pools = [p for p in range(len(model.pools)) if _shown(model, run, p)]
    total, failed = 0.0, 0.0
    worst, slowest = 0.0, None
    for action in seen:
        if not action.external:
            continue
        asked, _, _, errors, _, _, p95, _ = action.figures
        for offered, error in zip(asked, errors, strict=True):
            total += offered * run.step_s
            failed += offered * error * run.step_s
        high = max(p95, default=0.0)
        if high > worst:
            worst, slowest = high, action.name
    peak = curve.peak
    return Timeline(
        profile=ProfileInfo(
            kind=kind,
            duration_s=curve.duration_s,
            step_s=curve.step_s,
            repeats=curve.repeats,
            mean=curve.mean,
            peak=peak,
            peak_at_s=curve.values.index(peak) * curve.step_s if curve.values else 0.0,
        ),
        summary=TimelineSummary(
            requests=_rounded(total),
            failed=_rounded(failed),
            error_rate=_rounded(failed / total) if total else 0.0,
            worst_p95_ms=_rounded(worst),
            worst_action=slowest,
            first_problem=None,
            holds=True,
        ),
        times_s=[_rounded(t) for t in run.times[::size]],
        actions=actions,
        limits=limits,
        pools=[_pool(model, run, p, size) for p in pools],
        assumptions=assumptions_of(model.facts),
        gaps=model.gaps,
        scaling=tracks_of(model, run),
    )


def _shown(model: LoadModel, run: Run, p: int) -> bool:
    pool, series = model.pools[p], run.series
    if max(series.uneven.get(p, []), default=1.0) > _EVEN:
        return True
    if min(series.ready[p], default=0.0) < max(series.ready[p], default=0.0):
        return True  # an event took some of them for a while
    if pool.group.scaling is not None or pool.group.elastic is not None:
        return pool.group.elastic is None or pool.group.elastic.kind != "on_demand"
    if pool.group.type == NODE_POOL:
        return True
    return pool.workers is not None or p in series.age or p in series.hosts


def _pool(model: LoadModel, run: Run, p: int, size: int) -> PoolSeries:
    pool, series = model.pools[p], run.series

    def packed(
        values: list[float] | None, how: Callable[[Sequence[float]], float]
    ) -> list[float] | None:
        return _pack(values, size, how) if values is not None else None

    rule, elastic = pool.group.scaling, pool.group.elastic
    named = rule.name if rule is not None else (elastic.hard_limit if elastic else None)
    return PoolSeries(
        address=pool.address,
        members=pool.several,
        scales_by=named,
        serving=_pack(series.ready[p], size, min),
        paid=_pack(series.paid[p], size, max),
        hosts=packed(series.hosts.get(p), max),
        in_use=packed(series.occupied.get(p), max),
        waiting=packed(series.waiting.get(p), max),
        oldest_s=packed(series.age.get(p), max),
        cold_share=packed(series.cold.get(p), max),
        busiest=packed(series.uneven[p], max)
        if max(series.uneven.get(p, []), default=1.0) > _EVEN
        else None,
        changes=[
            (_rounded(c.at), _rounded(c.before), _rounded(c.after), _rounded(c.metric))
            for c in run.changes.get(p, [])[:500]
        ],
    )
