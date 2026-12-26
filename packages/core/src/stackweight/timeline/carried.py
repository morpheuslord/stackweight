"""The steady state with the instances that scaling gives a group by then.

What a system carries at its peak is not up to the number of instances it starts with. Each rule of
a group is asked, as in a simulation, how many it wants at the load that it sees, until none
wants more. A group never gets fewer here than it starts with: what it saves at a quiet hour
is for the played load to say.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from typing import Final

from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.signals import Signals
from stackweight.timeline.steady import Settled, most_instances, steady_state
from stackweight.timeline.system import System

__all__ = ["needed_containers", "settled_with_scaling"]

_ROUNDS: Final = 30
_SMALL: Final = 1e-6


def needed_containers(system: System, model: LoadModel, p: int, offered: Sequence[float]) -> float:
    """Return the instances that a platform wants for the requests in progress and their CPU.

    Args:
        system: The state of the system.
        model: Its model.
        p: The group.
        offered: Events per second by action.
    """
    pool = model.pools[p]
    elastic = pool.group.elastic
    if elastic is None:
        return 0.0
    here = [i for i, a in enumerate(model.actions) if a.handler == p]
    at_once = sum(offered[i] * system.at_rest[i] / 1000 for i in here)
    of_cpu = elastic.share if elastic.cpu_share is None else elastic.cpu_share
    need = at_once / ((pool.group.concurrency or 1.0) * (elastic.share or 1.0))
    if elastic.share <= 0 < of_cpu:
        need = 0.0
    if pool.cpu is not None and of_cpu > 0:
        each = system.capacity[pool.cpu]
        busy = sum(offered[a] * u for a, u in model.stations[pool.cpu].work.items())
        need = max(need, busy / (each * of_cpu))
    return need


def _wish(signals: Signals, p: int, rule: Scaling, found: Settled, rates: Sequence[float]) -> float:
    """Return the instances that one rule asks for."""
    system, pool = found.system, signals.model.pools[p]
    ready = system.ready[p]
    aim = rule.target if rule.target is not None else rule.aim
    if not aim or rule.panic or rule.out_select == "off":
        return 0.0
    value = signals.of(p, rule, ready, found.outcome, rates)
    if value is None:
        return 0.0
    if rule.metric == "cpu" and pool.cpu is not None and value > 0:
        value *= max(system.use[pool.cpu], 1.0)  # one reading says no more than fully used
    if value <= aim * (1 + rule.tolerance):
        return 0.0
    if rule.whole_group and rule.target is not None:
        return value / aim
    return ready * value / aim


def _asked(
    model: LoadModel, found: Settled, rates: Sequence[float], fixed: Collection[int]
) -> tuple[dict[int, float], dict[int, float]]:
    """Return the groups that want more instances, and the tables that want more units."""
    system, signals, most = found.system, Signals(model, found.system), most_instances(model)
    groups: dict[int, float] = {}
    for p, pool in enumerate(model.pools):
        group = pool.group
        if p in fixed or group.type == NODE_POOL:
            continue
        there, elastic, rule = system.ready[p], group.elastic, group.scaling
        if elastic is not None and elastic.kind == "acu":
            use = max((system.use[s] for s in pool.stations
                       if model.stations[s].kind == "queue"), default=0.0)  # fmt: skip
            wish = there * use / elastic.share
        elif elastic is not None and elastic.kind == "container":
            wish = math.ceil(needed_containers(system, model, p, rates) - _SMALL)
        elif rule is not None and rule.acts and rule.jobs is None:
            wish = max(_wish(signals, p, r, found, rates) for r in rule.rules)
            wish = math.ceil(wish - _SMALL)
        else:
            continue
        wish = min(wish, most[p])
        if wish > there * (1 + _SMALL):
            groups[p] = wish
    tables: dict[int, float] = {}
    for s, station in enumerate(model.stations):
        rule = station.autoscale
        if rule is None or rule.at_once or not rule.target:
            continue
        wish = min(system.use[s] * system.capacity[s] / rule.target * 100, rule.max)
        if wish > system.capacity[s] * (1 + _SMALL):
            tables[s] = wish
    return groups, tables


def _started(model: LoadModel, rates: Sequence[float], counts: list[float]) -> None:
    """Start one instance of each group that has none at rest and work to do.

    With hardly any instance to divide the work by, one would have a billion requests at once.
    """
    most = most_instances(model)
    working = {a.handler for a, rate in zip(model.actions, rates, strict=True) if rate > 0}
    for p in working:
        if p >= 0 and counts[p] < 1 <= most[p]:
            counts[p] = 1.0


def settled_with_scaling(
    model: LoadModel,
    rates: Sequence[float],
    instances: Sequence[float] | None = None,
    fixed: Collection[int] = (),
) -> Settled:
    """Work out the steady state at ``rates`` with every group as large as its scaling makes it.

    Args:
        model: The model.
        rates: Events per second by action.
        instances: The instances each group starts with; those of the model when None.
        fixed: Groups whose number is known already, such as pods that a cluster has counted.
    """
    counts = list(instances) if instances is not None else [p.instances for p in model.pools]
    _started(model, rates, counts)
    units: dict[int, float] = {}
    found = steady_state(model, rates, counts, units)
    for _ in range(_ROUNDS):
        groups, tables = _asked(model, found, rates, fixed)
        if not groups and not tables:
            break
        for p, count in groups.items():
            counts[p] = count
        units |= tables
        found = steady_state(model, rates, counts, units)
    return found
