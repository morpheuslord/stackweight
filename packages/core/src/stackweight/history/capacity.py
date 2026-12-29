"""What a system holds, and what one edit did to it."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Final

from stackweight.benchmarks.source import NO_SPEC
from stackweight.history.measure import State
from stackweight.history.model import Capacity, Limit, LoadFix
from stackweight.history.system import live_stack
from stackweight.history.words import labels_of
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadResult
from stackweight.load.schema import PEAK_FACTOR_DRIVER, DefinitionDoc
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario
from stackweight.timeline.names import base_of, group_words
from stackweight.timeline.steady import LimitUse

__all__ = [
    "capacity_of",
    "evaluation_capacity",
    "fix_of",
    "full_at_peak",
    "holds_users",
    "limit_of",
    "members_of",
    "people_driver",
    "unsized",
    "users_of",
]

_MOVED: Final = 0.01
"""A limit moved when its use at peak changed by more than one point in a hundred of itself."""
_SMALL: Final = 0.005
"""Use below half a percent says nothing."""
_WORTH_SAYING: Final = 0.05
"""A limit that stays under this on both sides is nobody's problem."""
_USER_NAMES: Final = re.compile(r"(^|_)(users?|customers?|visitors?|players?|members?|people)$")


def people_driver(doc: DefinitionDoc) -> str | None:
    """Return the count driver named for people, or the only one there is.

    ``users`` comes first, then a name such as ``daily_active_users``.
    """
    counts = [n for n, d in doc.drivers.items() if d.kind == "count" and n != PEAK_FACTOR_DRIVER]
    named = [name for name in counts if _USER_NAMES.search(name)]
    if "users" in counts:
        return "users"
    if named:
        return named[0]
    return counts[0] if len(counts) == 1 else None


def users_of(definitions: CompiledDefinitions | None, inputs: LoadInputs) -> float | None:
    """Return the users a scenario asks for, or None when no driver counts people.

    The count driver named for people is used (``users``, ``daily_active_users``); without
    one, the only count driver there is.
    """
    if definitions is None:
        return None
    chosen = people_driver(definitions.doc)
    if chosen is None:
        return None
    return inputs.driver_values.get(chosen, definitions.doc.drivers[chosen].value) * inputs.scale


def full_at_peak(limit: LimitUse, peak: float) -> float:
    """Return the share of a limit in use at peak, with every instance scaling may add."""
    if limit.holds_until is not None and limit.holds_until > 0:
        calm = limit.steady
        return (calm + (1 - calm) * peak) / (calm + (1 - calm) * limit.holds_until)
    return limit.use_peak


def _by_users(use: float, limit: LimitUse) -> float:
    """Return the share of what a limit leaves for the users that they use at peak.

    Work that is always there takes its part first. The limit is full when the rest has grown
    into what is left, so a system holds the users divided by this.
    """
    if limit.fixed <= 0:
        return use
    left = 1 - limit.fixed * use
    return use * (1 - limit.fixed) / left if left > 0 else math.inf


def _ranked(state: State) -> list[tuple[float, LimitUse]]:
    """Return the limits with their use at peak, the one that more users fill first on top."""
    found = [(full_at_peak(u, state.peak), u) for u in state.limits.values()]
    return sorted(found, key=lambda f: (-_by_users(*f), -f[0], f[1].address, f[1].limit))


def limit_of(use: float, limit: LimitUse, labels: Mapping[str, str]) -> Limit:
    """Return a limit as the history shows it, ``use`` of it taken at the peak."""
    return Limit(
        address=limit.address,
        label=group_words(limit.address, limit.members, label_for(limit.address, labels)),
        dimension=limit.limit,
        title=limit.label,
        used=use,
        demand=use * limit.capacity,
        capacity=limit.capacity,
        unit=limit.unit,
        members=limit.members,
    )


def label_for(address: str, labels: Mapping[str, str]) -> str:
    """Return the short name of an address, or of the group it stands for."""
    found = labels.get(address)
    if found is not None:
        return found
    first = labels.get(f"{address}[0]")
    if first is not None:
        return first.removesuffix("-1")
    text = address.rpartition(".")[2] or address
    return text.replace("_", "-")


def unsized(load: LoadResult | None) -> list[str]:
    """Return the servers that do some of the work and whose size nobody knows.

    A server's size comes from the price list, with its price.
    """
    if load is None:
        return []
    return list(
        dict.fromkeys(
            u.address
            for u in load.utilisation
            if u.capacity is None and u.demand.per_s_peak > 0 and (u.reason or "").endswith(NO_SPEC)
        )
    )


def holds_users(state: State, users: float | None) -> float | None:
    """Return the users a system holds at peak before its first limit is reached.

    ``None`` when a server that does some of the work has no known size: the limits that are
    known would then make the system look much stronger than it may be.
    """
    ranked = _ranked(state)
    if users is None or not ranked or unsized(state.load):
        return None
    use = _by_users(*ranked[0])
    return users / use if use > 0 else None


def capacity_of(
    state: State,
    users: float | None,
    profile: list[float] | None,
    labels: Mapping[str, str],
) -> Capacity:
    """Return what one side holds.

    Args:
        state: The system's costs and limits.
        users: The users the scenario asks for.
        profile: 24 hourly multipliers of average load, when they are known.
        labels: Short names by address.
    """
    ranked = _ranked(state)
    limits = [limit_of(use, limit, labels) for use, limit in ranked if use >= _SMALL]
    first = ranked[0] if ranked and ranked[0][0] > 0 else None
    hours: float | None = None
    if profile is not None and first is not None:
        # The multiple of average load that fills the first limit.
        full = first[1].holds_until or state.peak / first[0]
        hours = float(sum(1 for hour in profile if hour > full))
    return Capacity(
        users=users or 0.0,
        holds_users=holds_users(state, users),
        first=limit_of(*first, labels) if first is not None else None,
        limits=limits,
        hours_over=hours,
    )


def evaluation_capacity(
    evaluation: Evaluation,
    definitions: CompiledDefinitions | None,
    scenario: Scenario,
    stack: ParsedStack | None = None,
) -> Capacity | None:
    """Return what an evaluated system holds, or None without a load.

    Args:
        evaluation: The evaluation.
        definitions: The load definition it was made with, for the users.
        scenario: The scenario it was made with.
        stack: For the short names of resources.
    """
    if evaluation.load is None:
        return None
    state = State(
        total=Decimal(0),
        costs={},
        lines={},
        unpriced={},
        limits={(u.address, u.limit): u for u in evaluation.load.limits},
        peak=evaluation.load.routing.peak_factor,
        load=evaluation.load,
    )
    inputs = scenario.load_inputs
    profile = inputs.time_profile or (definitions.doc.time_profile if definitions else None)
    labels = labels_of(live_stack(stack).resources) if stack is not None else {}
    return capacity_of(state, users_of(definitions, inputs), profile, labels)


def _still_there(address: str, state: State) -> bool:
    return address in state.resources or f"{address}[0]" in state.resources


def members_of(limit: LimitUse) -> set[str]:
    """Return the resources a limit is about, without their index."""
    return {base_of(m) for m in limit.members or [limit.address]}


def _pairs(before: State, after: State) -> list[tuple[LimitUse | None, LimitUse | None]]:
    """Pair the limits of two states by the resources they belong to.

    Servers that are alike work as one group, and an edit can change who is in it: the group of
    ``a`` and ``b`` is the group of ``a``, ``b`` and ``c`` once ``c`` is there. A group that falls
    apart is paired with each part, since that is what became of its members.
    """
    now: dict[tuple[str, str], list[LimitUse]] = {}
    for limit in after.limits.values():
        for member in members_of(limit):
            now.setdefault((member, limit.limit), []).append(limit)
    out: list[tuple[LimitUse | None, LimitUse | None]] = []
    met: set[int] = set()
    for old in before.limits.values():
        found = {id(n): n for m in sorted(members_of(old)) for n in now.get((m, old.limit), ())}
        met |= found.keys()
        out += [(old, new) for new in found.values()] or [(old, None)]
    out += [(None, new) for new in after.limits.values() if id(new) not in met]
    return out


def fix_of(
    before: State,
    after: State,
    users: tuple[float | None, float | None],
    labels: Mapping[str, str],
    step: str | None,
    title: str,
    why: str,
    usd: Decimal | None,
) -> LoadFix | None:
    """Return what one change did to the load, or None when no limit moved."""
    moved: list[tuple[float, float, LimitUse]] = []
    for old, new in _pairs(before, after):
        a = full_at_peak(old, before.peak) if old is not None else 0.0
        b = full_at_peak(new, after.peak) if new is not None else 0.0
        if new is None and old is not None and _still_there(old.address, after):
            continue  # what it can take is not known any more, which is no improvement
        if max(a, b) < _WORTH_SAYING or abs(a - b) <= _MOVED * max(a, b):
            continue
        limit = new if new is not None else old
        if limit is not None:
            moved.append((a, b, limit))
    if not moved:
        return None
    # The limit that was closest to full on either side comes first.
    moved.sort(key=lambda m: (-max(m[0], m[1]), m[2].address, m[2].limit))
    held = holds_users(before, users[0]), holds_users(after, users[1])
    if held[0] is not None and held[1] is not None and abs(held[1] - held[0]) > 1e-6 * held[0]:
        helps = held[1] > held[0]
        chosen = next((m for m in moved if (m[1] < m[0]) == helps), moved[0])
    else:
        chosen = moved[0]
        helps = chosen[1] < chosen[0]
    label = limit_of(chosen[1], chosen[2], labels).label
    return LoadFix(
        step=step,
        title=title,
        why=why,
        address=chosen[2].address,
        label=label,
        helps=helps,
        before=[limit_of(a, limit, labels) for a, _, limit in moved],
        after=[limit_of(b, limit, labels) for _, b, limit in moved],
        holds_before=held[0],
        holds_after=held[1],
        usd=usd,
    )
