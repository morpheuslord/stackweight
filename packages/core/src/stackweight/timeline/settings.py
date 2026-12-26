"""What a definition says about scaling, put over what the code says.

:func:`~stackweight.timeline.rules.with_settings` replaces the figures of a group's rule. This
adds the parts that a group has beside one rule: more rules, a schedule, a warm pool, how fast it
may change. What the definition leaves out stays as in the code.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from stackweight.timeline import rules
from stackweight.timeline.scaling import Limit, Plan, Scaling, Step, WarmPool
from stackweight.timeline.schema import (
    BehaviorDef,
    PaceDef,
    PlanDef,
    RuleDef,
    ScaleInDef,
    ScaleStepDef,
    ScalingDef,
)

__all__ = ["with_settings"]

_NAME = "scaling of the definition"


def with_settings(
    found: Scaling | None, given: ScalingDef, provider: str, kind: str, instances: float
) -> Scaling | None:
    """Return the scaling of a group with the definition's own figures in place of the code's.

    Args:
        found: What the code says; None when it says nothing.
        given: What the definition says.
        provider: The cloud, whose usual delays count for what neither says.
        kind: The type of the resource.
        instances: Instances at the start.
    """
    base = rules.with_settings(found, given, provider, kind, instances)
    beside = given.schedule or given.warm_pool or given.spot or given.rules
    if base is None:
        kept = found is not None and found.moves
        if not beside and not kept:
            return None
        low = given.min if given.min is not None else found.min if found else instances
        high = given.max if given.max is not None else found.max if found else low
        base = Scaling(_NAME, 0.0, 0.0) if found is None else found
        base = replace(base, min=min(low, high), max=high)
    elif given.metric is not None or given.steps is not None:
        base = replace(base, also=())  # the definition says what the group follows
    changes: dict[str, Any] = {}
    if given.schedule is not None:
        changes["plans"] = tuple(_plan(n, plan) for n, plan in enumerate(given.schedule, 1))
    if given.warm_pool is not None:
        pool = given.warm_pool
        changes["warm_pool"] = WarmPool(pool.size, pool.ready_after, pool.paid, pool.reuse)
    if given.spot is not None:
        changes["spot"] = given.spot
    base = replace(base, **changes)
    if given.behavior is not None:
        base = _paced(base, given.behavior)
        base = replace(base, also=tuple(_paced(r, given.behavior) for r in base.also))
    if given.rules is not None:
        base = replace(base, also=tuple(_rule(base, rule) for rule in given.rules))
    return base


def _plan(number: int, plan: PlanDef) -> Plan:
    return Plan(
        cron=plan.cron or "",
        once=plan.at or "",
        timezone=plan.timezone,
        min=plan.min,
        max=plan.max,
        count=plan.count,
        until=plan.until or "",
        lasts=plan.lasts,
        label=f"schedule {number}",
    )


def _steps(steps: Sequence[ScaleStepDef]) -> tuple[Step, ...]:
    found = (Step(s.above, s.add or 0.0, s.add_percent or 0.0) for s in steps)
    return tuple(sorted(found, key=lambda s: s.above))


def _rule(base: Scaling, given: RuleDef) -> Scaling:
    """Return a further rule: the group's first one with its own metric, target and timing."""
    less = given.scale_in or ScaleInDef(under=0)
    own = {name: getattr(given, name) for name in ("period", "delay", "points_out", "points_in")}
    return replace(
        base,
        metric=given.metric,
        target=given.target,
        steps=_steps(given.steps or ()),
        in_steps=(),
        alone=base.alone and given.target is None,
        under=less.under if given.steps else 0.0,
        remove=less.remove,
        whole_group=False,
        rated=0.0,
        measures="",
        source=None,
        also=(),
        plans=(),
        idle=None,
        forecast=None,
        warm_pool=None,
        **{name: value for name, value in own.items() if value is not None},
    )


def _limits(pace: PaceDef) -> tuple[Limit, ...]:
    out: list[Limit] = []
    if pace.instances is not None:
        out.append(Limit(pace.every, count=pace.instances))
    if pace.percent is not None:
        out.append(Limit(pace.every, share=pace.percent / 100))
    return tuple(out)


def _paced(rule: Scaling, given: BehaviorDef) -> Scaling:
    """Return a rule whose changes are held back as the definition says."""
    changes: dict[str, Any] = {}
    if (out := given.out) is not None:
        changes["out_limits"] = _limits(out) or rule.out_limits
        if "choose" in out.model_fields_set:
            changes["out_select"] = out.choose
        if out.window is not None:
            changes["window_out"] = out.window
        if out.tolerance is not None:
            before = rule.tolerance if rule.tolerance_in is None else rule.tolerance_in
            changes |= {"tolerance": out.tolerance, "tolerance_in": before}
    if (less := given.in_) is not None:
        changes["in_limits"] = _limits(less) or rule.in_limits
        if "choose" in less.model_fields_set:
            changes["in_select"] = less.choose
        if less.window is not None:
            changes["window_in"] = less.window
        if less.tolerance is not None:
            changes["tolerance_in"] = less.tolerance
    return replace(rule, **changes)
