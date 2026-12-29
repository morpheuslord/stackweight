"""The steady state: response times and limits at one level of load.

:func:`steady_state` answers "how long do requests take at this load, and what is the most this
system carries" without a simulation. It is worked out twice for every evaluation, at average
and at peak load.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from stackweight.load.always import Staying
from stackweight.load.parts import STANDBY
from stackweight.timeline.awaiting import reached
from stackweight.timeline.certainty import busiest, counted_from, limits_of, on_way
from stackweight.timeline.distribution import Part, percentiles, time_quantiles
from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel
from stackweight.timeline.names import group_words
from stackweight.timeline.parts import one_of, parts_of
from stackweight.timeline.respond import distribution, leg_moments
from stackweight.timeline.spreading import busiest_over
from stackweight.timeline.system import Outcome, System

__all__ = [
    "ActionLatency",
    "HandedOut",
    "LatencyPart",
    "LimitUse",
    "RouteLatency",
    "Settled",
    "handed_out",
    "limits_at",
    "most_instances",
    "steady_latency",
    "steady_state",
]

_LEVELS: Final = (0.5, 0.95, 0.99)
_PASSES: Final = 4
_FILLED: Final = 0.97
"""Places that run out this close to something behind them are filled by it."""
MOST_SCALE: Final = 1000.0


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class LatencyPart(_Model):
    """One part of an action's average response time.

    Attributes:
        name: What it is.
        work_ms: What it takes when nothing else is running.
        queue_ms: What queueing adds.
        share: The part of requests that take it.
    """

    name: str
    work_ms: float
    queue_ms: float
    share: float


class RouteLatency(_Model):
    """How long the requests take that go to one of an action's groups.

    Attributes:
        to: What handles them.
        share: The part of the action's requests that goes there.
        mean_ms: Their average; None when some limit on the way is over 100%.
        p95_ms: 95% of them are faster.
        is_copy: They are copies, whose answers nobody waits for.
        limited_by: The limits over 100%.
    """

    to: str
    share: float
    mean_ms: float | None
    p95_ms: float | None
    is_copy: bool = False
    limited_by: list[str] = []


class ActionLatency(_Model):
    """How long an action takes at one level of load.

    Attributes:
        action: The action.
        load: ``average`` or ``peak``.
        per_s: Events per second at that load.
        idle_ms: The average when nothing else is running.
        mean_ms: The average; None when some limit is over 100% and the time grows without
            end.
        p50_ms: Half of the requests are faster.
        p95_ms: 95% are faster.
        p99_ms: 99% are faster.
        parts: Where the average comes from, in order.
        limited_by: The limits over 100%, when there is no steady state.
        complete: False when the definition does not say how long the action waits for other
            services, so only CPU work and queueing are counted.
        certain: False when something on its way is more than 85% busy. Then the times depend on
            chance, and the ``low`` and ``high`` ones say how far: eight of ten measurements of
            ten minutes should be between them.
        mean_low_ms: The low end of the average.
        mean_high_ms: The high end of it.
        p95_low_ms: The low end of the 95th percentile.
        p95_high_ms: The high end of it.
        routes: The same by group, when the requests go to several.
    """

    action: str
    load: str
    per_s: float = Field(ge=0)
    idle_ms: float
    mean_ms: float | None
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    parts: list[LatencyPart] = []
    limited_by: list[str] = []
    complete: bool = True
    certain: bool = True
    mean_low_ms: float | None = None
    mean_high_ms: float | None = None
    p95_low_ms: float | None = None
    p95_high_ms: float | None = None
    routes: list[RouteLatency] = []


class LimitUse(_Model):
    """One limit of the system and how much of it a load uses.

    Attributes:
        address: The resource. For several that share the work, the address of their group, or of
            the first when they are written one by one.
        members: The resources, when there are several.
        limit: What is limited, such as ``cpu_ms_per_s`` or ``ports to service.mail``.
        label: The same in words.
        use_average: The share used at average load, with the instances its scaling has then.
        use_peak: The same at peak load.
        holds_until: The multiple of average load at which it is full, with every instance
            its scaling may add. What is steady stays as it is. None when it is beyond 1,000
            times.
        capacity: What it takes, in ``unit``, with the instances there are.
        unit: The unit.
        source: Where the capacity comes from.
        account_wide: Whether the limit belongs to the account, not to this resource alone.
        instances: The instances, or the units of a table, that its scaling has at the peak; None
            when these are as many as it starts with.
        use_at_start: The share used at peak load if it stayed at the number it starts with.
        steady: The part of the average use that is no higher at the peak.
        fixed: The part of the use at the peak that stays when the users grow, such as that of
            containers that are always there.
    """

    address: str
    limit: str
    label: str
    use_average: float
    use_peak: float
    holds_until: float | None
    capacity: float
    unit: str
    source: str
    account_wide: bool = False
    members: list[str] = []
    instances: float | None = None
    use_at_start: float | None = None
    steady: float = 0.0
    fixed: float = 0.0

    @property
    def where(self) -> str:
        """The address as people read it: ``aws_instance.a and 2 like it``."""
        return group_words(self.address, self.members)


class HandedOut(_Model):
    """How the requests of one group reach its instances.

    Attributes:
        address: The group.
        members: The resources, when there are several.
        by: What hands them out.
        algorithm: ``random``, ``round_robin``, ``least_requests``, ``two_choices``,
            ``two_draws`` or ``hash``.
        source: The resource it was read from; None when the definition says it.
        zones: Instances by zone, where they are known.
        cross_zone: Whether the share of a zone goes to all instances.
        sticky_s: How long a client stays with its instance; 0 when it doesn't.
        notices_s: How long an instance that is gone still gets requests, on average.
        drain_s: How long an instance that leaves keeps the requests it has.
        busiest: The work of the busiest instance over that of an average one.
        unread: What the code says about it that can't be followed, each with the reason.
    """

    address: str
    members: list[str] = []
    by: str
    algorithm: str
    source: str | None = None
    zones: dict[str, float] = {}
    cross_zone: bool = True
    sticky_s: float = 0.0
    notices_s: float | None = None
    drain_s: float = 0.0
    busiest: float = 1.0
    unread: list[str] = []

    @property
    def where(self) -> str:
        """The address as people read it."""
        return group_words(self.address, self.members)


@dataclass(slots=True)
class Settled:
    """The steady state of a model at some rates.

    Attributes:
        system: The state of its stations.
        saturated: Names of the limits over 100%.
        mean: Average response time by action; infinite when it has no steady state.
        blocked: The limits over 100% on each action's way.
        outcome: What the last pass served.
    """

    system: System
    saturated: list[str]
    mean: list[float]
    blocked: list[list[str]]
    outcome: Outcome


def steady_state(
    model: LoadModel,
    rates: Sequence[float],
    instances: Sequence[float] | None = None,
    units: Mapping[int, float] | None = None,
) -> Settled:
    """Work out the steady state at ``rates`` events per second.

    Args:
        model: The model.
        rates: Events per second by action.
        instances: Instances by pool; those of the model when None.
        units: The capacity of tables that have another than the model's, by station.
    """
    system = System(model)
    if instances is not None:
        system.ready = [max(n, 1e-9) for n in instances]
    for s, capacity in (units or {}).items():
        system.capacity[s] = capacity
    system.split_at_rest()
    outcome = system.step(rates, None)
    # Waiting for a worker or a connection depends on how long the others hold theirs, which
    # depends on the waits behind them; a few passes settle it.
    for _ in range(_PASSES):
        before = list(outcome.mean)
        outcome = system.step(rates, None)
        if all(
            abs(a - b) <= 1e-3 * max(b, 1e-9) for a, b in zip(outcome.mean, before, strict=True)
        ):
            break
    full = set(outcome.saturated)
    names = {
        s: f"{model.pools[model.stations[s].pool].label}: {model.stations[s].label}"
        for s in range(len(model.stations))
    }
    blocked: list[list[str]] = []
    mean: list[float] = []
    for i in range(len(model.actions)):
        way = {i, *reached(model, i)}
        passed = {leg.station for a in way for leg in model.actions[a].legs if leg.station >= 0}
        passed |= {s for s, st in enumerate(model.stations) if not way.isdisjoint(st.work)}
        over = sorted(s for s in passed if s in full)
        refused = [s for s in passed if model.stations[s].kind != "queue" and system.use[s] > 1]
        doors = [h for a in sorted(way) if (h := model.actions[a].handler) >= 0]
        crowded = next((h for h in doors if system.waiting[h][1] >= 1e9), None)
        labels = [names[s] for s in [*over, *sorted(refused)]]
        if crowded is not None and not over:
            labels.append(f"{model.pools[crowded].label}: workers")
        blocked.append(labels)
        mean.append(math.inf if over or crowded is not None else outcome.mean[i])
    return Settled(system, [names[s] for s in sorted(full)], mean, blocked, outcome)


def steady_latency(
    model: LoadModel, rates: Sequence[float], load: str, settled: Settled | None = None
) -> list[ActionLatency]:
    """Return every action's response time at ``rates``.

    Args:
        model: The model.
        rates: Events per second by action.
        load: The name of this level of load.
        settled: The steady state, when it is already known.
    """
    found = settled or steady_state(model, rates)
    at = found.system.conditions()
    out: list[ActionLatency] = []
    wholes: dict[int, Part] = {}
    for i, action in enumerate(model.actions):
        idle = found.system.at_rest[i]
        base = ActionLatency(
            action=action.name,
            load=load,
            per_s=rates[i],
            idle_ms=idle,
            mean_ms=None,
            p50_ms=None,
            p95_ms=None,
            p99_ms=None,
            limited_by=found.blocked[i],
            complete=action.timed,
        )
        if not math.isfinite(found.mean[i]):
            out.append(base)
            continue
        whole = wholes[i] = distribution(action, i, model.stations, at)
        p50, p95, p99 = percentiles(whole, _LEVELS)
        parts: list[LatencyPart] = []
        if action.handler >= 0:
            chance, wait, _ = at.workers[action.handler]
            if chance * wait > 1e-6:
                parts.append(
                    LatencyPart(
                        name="waiting for a worker", work_ms=0.0, queue_ms=chance * wait, share=1.0
                    )
                )
        for leg in action.legs:
            mean, _ = leg_moments(leg, model.stations, i, at)
            if leg.base_ms > 0 or mean > 1e-6:
                parts.append(
                    LatencyPart(
                        name=leg.name,
                        work_ms=leg.base_ms,
                        queue_ms=max(0.0, mean - leg.base_ms),
                        share=leg.share,
                    )
                )
        figures: dict[str, float | bool] = {"mean_ms": whole.mean, "p50_ms": p50, "p95_ms": p95}
        figures["p99_ms"] = p99
        state = found.system
        crowded = busiest(on_way(model, i, rates, state.use, state.worker_use, state.ready))
        if crowded is not None:
            figures["certain"] = False
            rest = time_quantiles(idle, state.rest_variance[i], (0.95,))[0]
            for name, value, level, quiet in (
                ("mean", whole.mean, None, idle),
                ("p95", p95, 0.95, rest),
            ):
                few = counted_from(rates[i], level)
                low, high = limits_of(value, quiet, crowded, counted=few, tail=level is not None)
                figures |= {f"{name}_low_ms": low, f"{name}_high_ms": high}
        out.append(base.model_copy(update={**figures, "parts": parts}))
    groups = parts_of(model)
    if not groups:
        return out
    inside = {i: name for name, members in groups.items() for i in members}
    joined: list[ActionLatency] = []
    for i, entry in enumerate(out):
        owner = inside.get(i)
        if owner is None:
            joined.append(entry)
        elif groups[owner][0] == i:
            joined.append(_joined(model, owner, groups[owner], out, wholes))
    return joined


def _joined(
    model: LoadModel,
    name: str,
    members: Sequence[int],
    each: Sequence[ActionLatency],
    wholes: Mapping[int, Part],
) -> ActionLatency:
    """Return the response time of an action whose requests go to several groups."""
    asked = [i for i in members if not model.actions[i].is_aside] or list(members)
    total = math.fsum(each[i].per_s for i in asked)
    share = {i: each[i].per_s / total if total > 0 else 1 / len(asked) for i in members}
    members = [i for i in members if i in asked or model.actions[i].is_copy]
    routes = [
        RouteLatency(
            to=model.pools[h].label if (h := model.actions[i].handler) >= 0 else each[i].action,
            share=0.0 if share[i] <= 2 * STANDBY else share[i],
            mean_ms=each[i].mean_ms,
            p95_ms=each[i].p95_ms,
            is_copy=model.actions[i].is_copy,
            limited_by=each[i].limited_by,
        )
        for i in members
    ]
    used = [i for i in asked if share[i] > 2 * STANDBY] or asked
    base = ActionLatency(
        action=name,
        load=each[asked[0]].load,
        per_s=total,
        idle_ms=math.fsum(share[i] * each[i].idle_ms for i in used),
        mean_ms=None,
        p50_ms=None,
        p95_ms=None,
        p99_ms=None,
        limited_by=list(dict.fromkeys(x for i in used for x in each[i].limited_by)),
        complete=all(each[i].complete for i in used),
        routes=routes,
    )
    if any(each[i].mean_ms is None for i in used):
        return base
    whole = one_of([(share[i], wholes[i]) for i in used])
    figures: dict[str, object] = {"mean_ms": whole.mean}
    figures |= zip(("p50_ms", "p95_ms", "p99_ms"), percentiles(whole, _LEVELS), strict=True)
    if any(not each[i].certain for i in used):
        figures["certain"] = False
        for figure in ("mean", "p95"):
            now = float(str(figures[f"{figure}_ms"]))
            ends = [_ends(each[i], figure) for i in used]
            # Each group's own chance moves the mix by the share it has in it.
            weights = [share[i] for i in used]
            low = math.fsum(w * a for w, (a, _) in zip(weights, ends, strict=True))
            high = math.fsum(w * b for w, (_, b) in zip(weights, ends, strict=True))
            figures |= {f"{figure}_low_ms": now * low, f"{figure}_high_ms": now * high}
    parts = [
        part.model_copy(update={"share": part.share * share[i], "name": _said(part.name, route)})
        for i, route in zip(members, routes, strict=True)
        if i in used
        for part in each[i].parts
    ]
    return base.model_copy(update={**figures, "parts": parts})


def _said(part: str, route: RouteLatency) -> str:
    return part if route.to in part else f"{part} ({route.to})"


def _ends(entry: ActionLatency, figure: str) -> tuple[float, float]:
    """Return the low and the high end of a figure over the figure itself."""
    value = getattr(entry, f"{figure}_ms")
    low, high = getattr(entry, f"{figure}_low_ms"), getattr(entry, f"{figure}_high_ms")
    if not value or low is None or high is None:
        return 1.0, 1.0
    return low / value, high / value


def handed_out(model: LoadModel) -> list[HandedOut]:
    """Return how the requests of every group with a balancer reach its instances."""
    out: list[HandedOut] = []
    for p, pool in enumerate(model.pools):
        given = pool.group.dispatch
        if given is None or pool.backlog_only:
            continue
        out.append(
            HandedOut(
                address=pool.address,
                members=pool.several,
                by=given.name,
                algorithm=given.algorithm,
                source=given.source,
                zones={zone: round(count, 3) for zone, count in given.zones},
                cross_zone=given.cross_zone,
                sticky_s=given.sticky,
                notices_s=given.health.notices if given.health is not None else None,
                drain_s=given.drain,
                busiest=round(busiest_over(given, pool.instances, model.rate_at(p)), 3),
                unread=[f"{u.what}: {u.why}" for u in given.unread],
            )
        )
    return out


def most_instances(model: LoadModel) -> list[float]:
    """Return the most instances that each group may have, those of its machines counted."""
    out: list[float] = []
    for pool in model.pools:
        rule, elastic = pool.group.scaling, pool.group.elastic
        # A node pool's rule has bounds only; any other without a figure to follow stays put.
        grows = rule is not None and (rule.acts or pool.group.type == NODE_POOL)
        most = rule.max if rule is not None and grows else pool.instances
        if pool.group.hosts is not None:
            hosts = pool.group.hosts
            most = min(most, (hosts.max or hosts.count) * hosts.per_host)
        if pool.group.managed is not None:
            most = min(most, pool.group.managed.most * pool.group.managed.per_host)
        out.append(elastic.high if elastic is not None and elastic.kind != "function" else most)
    return out


def _grown(model: LoadModel, p: int, now: float, most: float) -> float:
    """Return how many times the load of ``now`` instances a group carries with ``most``.

    The busiest instance decides, and with more of them the shares are others.
    """
    now, dispatch = max(now, 1e-9), model.pools[p].group.dispatch
    if dispatch is None:
        return most / now
    rate = model.rate_at(p)
    return most / now * busiest_over(dispatch, now, rate) / busiest_over(dispatch, most, rate)


def _taken_until(
    model: LoadModel, state: System, users: set[int], at_rest: float, counted: float
) -> float:
    """Return the load at which every place (a worker, a connection) is taken.

    Requests hold their place longer the busier everything behind it is, so places run out
    earlier than their number at rest says. They are only the limit when nothing they wait for is
    about to be full itself: otherwise that is what fills them.

    Args:
        model: The model.
        state: Its steady state at average load.
        users: The actions that need a place.
        at_rest: The multiple of average load at which places run out when nothing queues.
        counted: The same with the queues there are.
    """
    behind = math.inf
    most = most_instances(model)
    for s, station in enumerate(model.stations):
        if station.towards >= 0 or station.kind != "queue" or users.isdisjoint(station.work):
            continue
        p = station.pool
        grown = _grown(model, p, state.ready[p], most[p]) if station.per_instance else 1.0
        if state.use[s] > 0:
            behind = min(behind, grown / state.use[s])
    return min(at_rest, counted) if counted < _FILLED * behind else at_rest


def _with_more(use: float, added: float, count: float) -> dict[str, float]:
    """Return what a limit says of the instances that scaling adds until the peak, if any."""
    if added <= 1 + 1e-6:
        return {}
    return {"instances": count, "use_at_start": min(use * added, 1e9)}


def _staying(
    model: LoadModel, staying: Staying | None, taken: Mapping[int, float]
) -> dict[str, float]:
    """Return what a limit says of the work that stays while the rest grows, if any.

    Args:
        model: The model.
        staying: What stays.
        taken: What one event of each action takes of the limit, by action position.
    """
    if staying is None:
        return {}
    actions = model.actions
    parts = [(actions[i].name, actions[i].rate * each) for i, each in taken.items()]
    steady, fixed = staying.shares(parts)
    return {k: v for k, v in (("steady", steady), ("fixed", fixed)) if v > 1e-9}


def _until(all_of_it: float, steady: float) -> float | None:
    """Return the multiple of the average at which a limit is full while its steady part stays.

    Args:
        all_of_it: The multiple if everything grew.
        steady: The part of the average use that stays.
    """
    if steady >= 1 - 1e-9:
        return None if all_of_it >= 1 else 0.0
    until = max(all_of_it - steady, 0.0) / (1 - steady) if steady > 0 else all_of_it
    return until if until <= MOST_SCALE else None


def limits_at(
    model: LoadModel, average: Settled, peak: Settled, staying: Staying | None = None
) -> list[LimitUse]:
    """Return every limit with its use at average and peak load, the fullest first.

    Args:
        model: The model.
        average: The steady state at average load.
        peak: The steady state at peak load.
        staying: What of the load stays while the rest grows; nothing when not given.
    """
    low, high = average.system, peak.system
    most = most_instances(model)
    connections = [math.inf] * len(model.pools)
    out: list[LimitUse] = []
    for s, station in enumerate(model.stations):
        pool = model.pools[station.pool]
        use_low, use_high = low.use[s], high.use[s]
        if station.burst is not None and station.kind == "queue" and not station.unlimited:
            # What lasts is the baseline; the credits only help for a while.
            ratio = station.capacity / station.burst.baseline
            use_low, use_high = use_low * ratio, use_high * ratio
        now, then = low.ready[station.pool], high.ready[station.pool]
        if station.towards >= 0:
            # How many connections are taken, not how full the service behind them is.
            use_low = min(low.used[s] / (station.capacity * now), 1.0)
            use_high = min(high.used[s] / (station.capacity * then), 1.0)
        if use_low <= 0 and use_high <= 0:
            continue
        p = station.pool
        grown = _grown(model, p, now, most[p]) if station.per_instance else 1.0
        # The same between the instances that the group starts with and those at the peak.
        added = _grown(model, p, pool.instances, then) if station.per_instance else 1.0
        if station.autoscale is not None:
            grown = max(1.0, station.autoscale.max / low.capacity[s])
            added = high.capacity[s] / station.capacity
        until = grown / use_low if use_low > 0 else math.inf
        if station.towards >= 0:
            held = sum(
                a.rate * low.held_at_rest[i].get(s, 0.0) for i, a in enumerate(model.actions)
            )
            until = grown * station.capacity * now / held if held > 0 else math.inf
            if pool.workers is None:
                until = _taken_until(model, low, set(low.model.stations[s].work), until,
                                     grown / max(low.use[s], 1e-12))  # fmt: skip
            connections[station.pool] = min(connections[station.pool], until)
        count = pool.instances if station.per_instance else 1.0
        taken = station.work
        if station.towards >= 0:
            taken = {i: low.held_at_rest[i].get(s, 0.0) for i in range(len(model.actions))}
        stays = _staying(model, staying, taken)
        out.append(
            LimitUse(
                address=pool.address,
                members=pool.several,
                limit=station.dimension,
                label=station.label,
                use_average=min(use_low, 1e9),
                use_peak=min(use_high, 1e9),
                holds_until=_until(until, stays.get("steady", 0.0)),
                capacity=station.capacity * count,
                unit=station.unit,
                source=station.source,
                account_wide=station.is_account_limit,
                **_with_more(use_high, added, high.capacity[s] if station.autoscale else then),
                **stays,
            )
        )
    for p, pool in enumerate(model.pools):
        elastic = pool.group.elastic
        named = pool.workers is not None or (elastic is not None and elastic.kind == "function")
        if not named or low.worker_use[p] <= 0:
            continue
        function = elastic is not None and elastic.kind == "function"
        now, then = low.ready[p], high.ready[p]
        grown = 1.0 if function else _grown(model, p, now, most[p])
        added = 1.0 if function else _grown(model, p, pool.instances, then)
        room = elastic.high if function and elastic else (pool.workers or 1) * now
        # What is full first may be the CPU; this is how far the places for requests go.
        busy = sum(
            a.rate * low.at_rest[i] / 1000 for i, a in enumerate(model.actions) if a.handler == p
        )
        until = grown * room / busy if busy > 0 else math.inf
        if not function:
            here = {i for i, a in enumerate(model.actions) if a.handler == p}
            here |= {j for i in here for j in reached(model, i, closed=True)}
            until = _taken_until(model, low, here, until, grown / low.worker_use[p])
            if until > _FILLED * connections[p]:
                # Requests that wait for a connection are what takes the places.
                until = max(until, connections[p])
        handled = {i: low.at_rest[i] for i, a in enumerate(model.actions) if a.handler == p}
        stays = _staying(model, staying, handled)
        out.append(
            LimitUse(
                address=pool.address,
                members=pool.several,
                limit="concurrency",
                label=elastic.hard_limit if function and elastic else "requests at once",
                use_average=low.occupied[p],
                use_peak=high.occupied[p],
                holds_until=_until(until, stays.get("steady", 0.0)),
                capacity=room,
                unit="requests at once",
                source="lambda.account_concurrency" if function else "runtime setting",
                account_wide=function,
                **_with_more(high.occupied[p], added, then),
                **stays,
            )
        )
    # At the same load, what fills the places comes before the places.
    last = {"pool_connections": 1, "concurrency": 2}
    out.sort(
        key=lambda u: (
            u.holds_until is None,
            u.holds_until or 0.0,
            last.get(u.limit, 0),
            u.address,
            u.limit,
        )
    )
    return out
