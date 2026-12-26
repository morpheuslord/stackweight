"""From a load profile and a model to the result: simulate, read, try fixes, price."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final, Protocol

from stackweight.load.targets import resolve_target, target_key
from stackweight.models.resource import Resource
from stackweight.timeline.findings import find_problems
from stackweight.timeline.fixes import survive, try_fixes
from stackweight.timeline.infra import Group
from stackweight.timeline.model import ActionModel, LoadModel
from stackweight.timeline.pace import Pace
from stackweight.timeline.profiles import Curve, ProfileError, curve_of
from stackweight.timeline.result import CostSeries, EventInfo, Finding, Timeline
from stackweight.timeline.result import series_of as lay_out
from stackweight.timeline.scaled import with_prices
from stackweight.timeline.schema import LoadProfileDef
from stackweight.timeline.separate import Separately
from stackweight.timeline.simulate import Happening, Run, simulate
from stackweight.timeline.unfollowed import note_unfollowed

__all__ = ["CapacityCost", "Costing", "busiest", "hourly_shape", "play_profile"]

_DAY_HOURS: Final = 24
_CENT: Final = Decimal("0.01")
_TRIAL_STEPS: Final = 800
"""Changes are tried with steps joined to about this many."""


@dataclass(frozen=True, slots=True)
class CapacityCost:
    """The monthly cost of the instances of a run, and the groups that have no price."""

    usd: Decimal
    unpriced: dict[str, float]


class Costing(Protocol):
    """Prices a run; the evaluator has one, because pricing needs the whole stack."""

    def series(self, model: LoadModel, run: Run, curve: Curve) -> CostSeries | None:
        """Return the cost over the profile."""
        ...

    def capacity(
        self, model: LoadModel, run: Run, rates: Mapping[str, float], repeats: bool
    ) -> CapacityCost:
        """Return the monthly cost of the instances in ``run`` under the load ``rates``.

        With a profile that repeats that is its average number of instances; with an event that
        happens once, the number before it.
        """
        ...

    def bigger_class(
        self, address: str, limit: str, times: float
    ) -> tuple[str, Decimal | None] | None:
        """Return a class with ``times`` the capacity and what it adds a month."""
        ...


def _relative(curve: Curve, total: float, what: str) -> Curve:
    """Turn a curve of requests a second into one of multiples of the average load."""
    if not curve.absolute:
        return curve
    if total <= 0 and curve.peak <= 0:  # nobody comes, and nobody was said to
        return replace(curve, absolute=False)
    if total <= 0:
        msg = f"the profile gives requests per second, but {what} no requests to share them among"
        raise ProfileError(msg)
    return curve.over(total)


def _asked(model: LoadModel, action: ActionModel) -> float:
    """Return the requests a second of a whole action, wherever they go."""
    if action.part is None:
        return action.rate
    return sum(a.rate for a in model.actions if a.label == action.label and not a.is_copy)


def _curves(
    profile: LoadProfileDef,
    model: LoadModel,
    hours: Sequence[float] | None,
    peak_factor: float | None,
) -> tuple[Curve, dict[int, Curve]]:
    offset = profile.clock.into_week
    main = curve_of(profile, hours=hours, peak_factor=peak_factor, offset_s=offset)
    total = sum(a.rate for a in model.actions if a.external and not a.is_copy)
    main = _relative(main, total, "the definitions have")
    own: dict[int, Curve] = {}
    for i, action in enumerate(model.actions):
        shape = profile.per_action.get(action.name)
        if shape is None:
            continue
        curve = curve_of(
            shape,
            hours=hours,
            peak_factor=peak_factor,
            duration_s=main.duration_s,
            step_s=main.step_s,
            offset_s=offset,
        )
        own[i] = _relative(curve, _asked(model, action), f"{action.label} has")
    return main, own


def busiest(
    profile: LoadProfileDef,
    model: LoadModel,
    hours: Sequence[float] | None = None,
    peak_factor: float | None = None,
) -> float:
    """Return the highest load of a profile as a multiple of the average load.

    Raises:
        ProfileError: When the profile gives requests per second and there are none.
    """
    main, own = _curves(profile, model, hours, peak_factor)
    return max([main.peak, *(c.peak for c in own.values())])


def _happenings(
    profile: LoadProfileDef, model: LoadModel, resources: Mapping[str, Resource]
) -> tuple[list[Happening], list[EventInfo], list[tuple[str, str, str]]]:
    """Return the events by pool, as they are shown, and those that touch nothing under load."""
    out: list[Happening] = []
    shown: list[EventInfo] = []
    missed: list[tuple[str, str, str]] = []
    for event in profile.events:
        addresses = set(resources)
        what = event.zone or ""
        if event.target is not None:
            addresses, what = set(resolve_target(event.target, resources)), target_key(event.target)
        pools = tuple(
            p for p, pool in enumerate(model.pools) if not addresses.isdisjoint(pool.members)
        )
        if event.zone is not None:
            pools = tuple(p for p in pools if zone_of(model.pools[p].group, event.zone)[0])
        if not pools:
            reason = "this event has no effect: nothing it matches is under load"
            if event.zone is not None:
                reason = "no group under load is known to have instances in this zone"
            missed.append((what, "event", reason))
            continue
        if 0 < event.capacity < 1 and not any(model.pools[p].stations for p in pools):
            reason = "less capacity has no effect: no limit of it is known"
            missed.append((what, "event", reason))
        end = event.at + event.lasts
        for p in pools:  # of a group, an event may hit only some
            members = model.pools[p].members
            hit = len(addresses.intersection(members)) / len(members)
            left = 1 - hit * (1 - event.capacity)
            zone = ""
            if event.zone is not None:
                zone, left = zone_of(model.pools[p].group, event.zone)
            slower, spot = 1 + hit * (event.slower - 1), hit * event.interrupt
            out.append(Happening((p,), event.at, end, left, slower, spot, zone))
        rules = [model.pools[p].group.scaling for p in pools]
        if (
            event.target is not None
            and event.interrupt > 0
            and not any(r is not None and r.spot > 0 for r in rules)
        ):
            reason = "no interruption: none of its instances are known to be spot (scaling.spot)"
            missed.append((target_key(event.target), "event", reason))
        labels = [model.pools[p].label for p in pools]
        shown.append(
            EventInfo(
                label=event.label or (f"Zone {event.zone}" if event.zone else labels[0]),
                at_s=event.at,
                lasts_s=event.lasts,
                addresses=labels,
                capacity=event.capacity
                if event.zone is None
                else min(zone_of(model.pools[p].group, event.zone)[1] for p in pools),
                slower=event.slower,
            )
        )
    if profile.cold_cache is not None:
        cold = profile.cold_cache
        shown.append(EventInfo(label="Empty cache", at_s=cold.at, lasts_s=cold.warms_in))
    return out, shown, missed


def zone_of(group: Group, asked: str) -> tuple[str, float]:
    """Return a group's zone that an event names, and the share of its instances elsewhere.

    ``a`` is the zone ``eu-west-1a`` too, and ``1`` the zone ``westeurope-1``. The name is empty
    when the group has no such zone.
    """
    zones = group.dispatch.zones if group.dispatch is not None else ()
    total = sum(count for _, count in zones)
    exact = [z for z in zones if z[0] == asked]
    ends = [z for z in zones if len(asked) == 1 and z[0].endswith(asked)]
    for name, count in exact or ends:
        if total > 0:
            return name, 1 - count / total
    return "", 1.0


def _coarser(curve: Curve) -> Curve:
    """Join steps in pairs until few enough are left to try many changes quickly."""
    while len(curve.values) > _TRIAL_STEPS and len(curve.values) % 2 == 0:
        curve = curve.halved()
    return curve


def play_profile(
    profile: LoadProfileDef,
    model: LoadModel,
    resources: Mapping[str, Resource],
    *,
    hours: Sequence[float] | None = None,
    peak_factor: float | None = None,
    costing: Costing | None = None,
    with_fixes: bool = True,
) -> Timeline:
    """Simulate ``profile`` and report what happens.

    Args:
        profile: The load over time.
        model: The model of the stack under its average load.
        resources: The stack's resources, to find what events happen to.
        hours: The definitions' 24 hourly multipliers.
        peak_factor: The peak of a day when the profile does not say.
        costing: Prices the runs; without it the result has no cost.
        with_fixes: Whether to try changes for what breaks.

    Raises:
        ProfileError: When the profile gives requests per second and there are none.
    """
    curve, own = _curves(profile, model, hours, peak_factor)
    happenings, events, missed = _happenings(profile, model, resources)

    rough = {i: _coarser(c) for i, c in own.items()}
    trials = Separately(model, profile, _coarser(curve), rough, happenings)
    # The steps are noted, so that a run that is as fine as the trials can be the first of them.
    run = simulate(
        model, curve, per_action=own, happenings=happenings,
        cold_cache=profile.cold_cache, clock=profile.clock, pace=trials.pace,
    )  # fmt: skip
    if len(trials.curve.values) == len(curve.values):
        trials.usual = run
    else:
        trials.pace = Pace()
    if waiting := run.wait_for_scaling(model):
        run.luck = trials.lucky(waiting)
    note_unfollowed(model, profile.clock, curve.duration_s)
    timeline = lay_out(model, run, curve, profile.kind)
    extra: Callable[[LoadModel, Run], Decimal | None] | None = None
    if costing is not None:
        usual = {a.name: a.rate * (curve.mean if curve.repeats else 1.0) for a in model.actions}
        before: list[CapacityCost] = []

        def added(changed: LoadModel, trial: Run) -> Decimal | None:
            # The stack as it is, played as the trials are: what doesn't change costs the same.
            if not before:
                before.append(costing.capacity(model, trials.usual, usual, curve.repeats))
            now = before[0]
            then = costing.capacity(changed, trial, usual, curve.repeats)
            # A group without a price adds an unknown amount as soon as its size changes.
            return (then.usd - now.usd).quantize(_CENT) if then.unpriced == now.unpriced else None

        extra = added
    bigger = costing.bigger_class if costing is not None else None
    fixes = try_fixes(model, run, trials.play, extra, bigger) if with_fixes else {}
    findings = find_problems(model, run, fixes)
    first = _first(findings)
    cost = costing.series(model, run, curve) if costing is not None else None
    summary = timeline.summary.model_copy(
        update={
            "first_problem": first.message if first is not None else None,
            "holds": first is None,
        }
    )
    return timeline.model_copy(
        update={
            "events": events,
            "findings": findings,
            "gaps": [*timeline.gaps, *missed],
            "summary": summary,
            "survival": survive(model, run, trials.play, extra, bigger) if with_fixes else None,
            "cost": cost,
            "scaling": with_prices(timeline.scaling, cost.per_instance_hour)
            if cost is not None
            else timeline.scaling,
        }
    )


def _first(findings: Sequence[Finding]) -> Finding | None:
    """Return the first thing that breaks: the part itself before what fills up or fails for it."""
    broken = [f for f in findings if f.severity == "breaks"]
    if not broken:
        return None
    limits = [f for f in broken if f.kind != "errors" and f.at_s <= broken[0].at_s + 600]
    first = limits[0] if limits else broken[0]
    while first.caused_by is not None and findings[first.caused_by].severity == "breaks":
        first = findings[first.caused_by]
    return first


def hourly_shape(curve: Curve) -> tuple[float, ...] | None:
    """Return 24 multipliers that average 1 for a curve of whole days, else None."""
    if not curve.repeats or curve.duration_s % 86_400 > 1 or curve.mean <= 0:
        return None
    totals, seen = [0.0] * _DAY_HOURS, [0] * _DAY_HOURS
    for n, value in enumerate(curve.values):
        hour = int((n * curve.step_s + curve.offset_s) % 86_400 // 3600)
        totals[hour] += value
        seen[hour] += 1
    if not all(seen):
        return None
    hours = [t / s for t, s in zip(totals, seen, strict=True)]
    average = sum(hours) / _DAY_HOURS
    return tuple(h / average for h in hours)
