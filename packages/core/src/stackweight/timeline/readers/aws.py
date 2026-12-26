"""How AWS scales Auto Scaling groups, ECS services and what Application Auto Scaling covers.

An Auto Scaling group may have several policies: each one is a rule of its own, and the group
follows the one that asks for most. The threshold of a step or simple policy is in the CloudWatch
alarm that runs it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.cloudwatch import Reading, metric_of, predefined
from stackweight.timeline.readers.parts import (
    NO_STEP,
    blocks,
    bounds,
    by_reference_or_name,
    days_from_one,
    joined,
    unknown_why,
    whole,
)
from stackweight.timeline.scaling import (
    NEVER,
    Forecast,
    Plan,
    Scaling,
    Step,
    StepIn,
    Unread,
    WarmPool,
)

__all__ = [
    "Triggered",
    "application",
    "auto_scaling_group",
    "aws_target",
    "group_weight",
    "table_scaling",
    "triggered",
]

AWS_FACTS: Final = (
    "aws.alarm_points_out",
    "aws.metric_delay_s",
    "aws.alarm_points_in",
    "aws.scale_in_ratio",
)
_QUICK: Final = 10.0
"""Seconds until a metric of high resolution can be read."""


def aws_target(name: str, low: float, high: float, period: float) -> Scaling:
    """AWS target tracking: alarms of three minutes out and fifteen in."""
    out = max(1, round(value_of("aws.alarm_points_out") * 60 / period))
    if period < 60:  # high resolution metrics: three points of the shorter period
        out = int(value_of("aws.alarm_points_out"))
    return Scaling(
        name=name,
        min=low,
        max=high,
        period=period,
        delay=value_of("aws.metric_delay_s") if period >= 60 else _QUICK,
        points_out=out,
        points_in=max(1, round(value_of("aws.alarm_points_in") * 60 / period)),
        scale_in_ratio=value_of("aws.scale_in_ratio"),
        facts=AWS_FACTS,
    )


@dataclass(slots=True)
class _Owner:
    """What a group or a scalable target gives each of its rules.

    Attributes:
        name: The name of target tracking on it; step policies add their own word.
        low: Fewest instances.
        high: Most instances.
        monitored: Seconds between the data points that its instances publish.
        warm_up: Seconds a new instance is left out of the metric.
        cooldown: Seconds a simple policy waits when it says nothing.
        waits: Seconds target tracking waits after a change.
        facts: Ids of the facts it rests on.
        service: It is a target of Application Auto Scaling.
        weight: Units of capacity that one instance counts for.
        unread: What could not be used.
    """

    name: str
    low: float
    high: float
    monitored: float = 60.0
    warm_up: float = 0.0
    cooldown: float = 0.0
    waits: float = 0.0
    facts: tuple[str, ...] = ()
    weight: float = 1.0
    service: bool = False
    unread: list[Unread] = field(default_factory=list)

    @property
    def bounds(self) -> Scaling:
        """The group without any rule."""
        return Scaling(name=self.name, min=self.low, max=self.high)

    def rule(self, found: Reading, source: str) -> Scaling:
        """Return a rule on a metric, with nothing to act on yet."""
        period = max(found.period or 60.0, 1.0)
        if found.by_instance:
            period = max(self.monitored, found.period or 0.0)
        base = aws_target(self.name, self.low, self.high, period)
        if found.note:
            self.skip("the statistic of its metric", found.note, source)
        return replace(
            base,
            metric=found.metric,
            measures=found.named,
            whole_group=found.group,
            warm_up=self.warm_up,
            in_service=self.warm_up > 0,
            last_counts=self.service,
            facts=(*base.facts, *self.facts),
            source=source,
        )

    def skip(self, what: str, why: str, source: str | None) -> None:
        """Note a part that can't be used."""
        self.unread.append(Unread(what, why, source))


# Policies -----------------------------------------------------------------------------------------


def _tracked(owner: _Owner, config: object, source: str) -> Scaling | None:
    """Return target tracking from its configuration block."""
    if not isinstance(config, Mapping):
        return None
    what = "a target tracking policy"
    target = number(at(config, "target_value"))
    if target is None or target <= 0:
        why = unknown_why(config.get("target_value")) or "it has no target"
        owner.skip(what, f"its target is not known: {why}", source)
        return None
    custom = blocks(config, "customized_metric_specification")
    if custom:
        found = metric_of(custom[0], owner.monitored)
    else:
        kind = at(config, "predefined_metric_specification", "predefined_metric_type")
        found = predefined(text(kind), owner.monitored)
    if isinstance(found, str):
        owner.skip(what, found, source)
        return None
    base = owner.rule(found, source)
    out, in_ = number(at(config, "scale_out_cooldown")), number(at(config, "scale_in_cooldown"))
    return replace(
        base,
        target=target * found.factor,
        points_in=NEVER if at(config, "disable_scale_in") is True else base.points_in,
        cooldown_out=out if out is not None else owner.waits,
        cooldown_in=in_ if in_ is not None else owner.waits,
    )


@dataclass(frozen=True, slots=True)
class _Moves:
    """What a step or simple policy changes, before an alarm gives it a threshold."""

    kind: str
    steps: tuple[tuple[float | None, float | None, float], ...]
    at_least: float = 1.0
    waits: float = 0.0
    simple: bool = False

    def out(self, limit: float, weight: float) -> tuple[Step, ...]:
        """Return the steps that add instances over ``limit``."""
        found: list[Step] = []
        for lower, _, amount in self.steps:
            above = limit + (lower or 0.0)
            if self.kind == "ExactCapacity":
                found.append(Step(above, to=amount / weight))
            elif amount > 0 and self.kind == "PercentChangeInCapacity":
                found.append(Step(above, percent=amount, least=self.at_least / weight))
            elif amount > 0:
                found.append(Step(above, add=amount / weight))
        return tuple(sorted(found, key=lambda s: s.above))

    def into(self, limit: float, weight: float) -> tuple[StepIn, ...]:
        """Return the steps that remove instances under ``limit``, the lowest first."""
        found: list[StepIn] = []
        for _, upper, amount in self.steps:
            under = limit + (upper or 0.0)
            if self.kind == "ExactCapacity":
                found.append(StepIn(under, to=amount / weight))
            elif amount < 0 and self.kind == "PercentChangeInCapacity":
                found.append(StepIn(under, percent=-amount, least=self.at_least / weight))
            elif amount < 0:
                found.append(StepIn(under, remove=-amount / weight))
        return tuple(sorted(found, key=lambda s: s.under))


def _moves(config: Mapping[str, Any], cooldown: float) -> _Moves | None:
    steps: list[tuple[float | None, float | None, float]] = []
    for entry in blocks(config, "step_adjustment") or blocks(config, "step_adjustments"):
        amount = number(entry.get("scaling_adjustment"))
        if amount is not None:
            lower = number(entry.get("metric_interval_lower_bound"))
            steps.append((lower, number(entry.get("metric_interval_upper_bound")), amount))
    simple = number(config.get("scaling_adjustment"))
    waits = 0.0
    own = number(config.get("cooldown"))
    single = not steps and simple is not None
    if single and simple is not None:
        steps = [(0.0, 0.0, simple)]
        waits = own if own is not None else cooldown
    elif own is not None:
        waits = own
    if not steps:
        return None
    kind = text(config.get("adjustment_type")) or "ChangeInCapacity"
    least = next(
        (
            n
            for key in ("min_adjustment_magnitude", "min_adjustment_step")
            if (n := number(config.get(key)))
        ),
        1.0,
    )
    return _Moves(kind, tuple(steps), least, waits, single)


def _alarmed(owner: _Owner, policy: str, moves: _Moves, links: Links) -> Iterator[Scaling]:
    """Yield a rule for each alarm that runs a step or simple policy."""
    alarms = links.users_of(policy, "aws_cloudwatch_metric_alarm")
    if not alarms:
        why = "no alarm in the code runs it, so nothing says when it acts"
        owner.skip("a step or simple scaling policy", why, policy)
    for alarm in alarms:
        found = _on_alarm(owner, links.attrs(alarm), alarm, moves, policy)
        if found is not None:
            yield found


def _on_alarm(
    owner: _Owner, own: Mapping[str, Any], alarm: str, moves: _Moves, policy: str
) -> Scaling | None:
    """Return the rule of one alarm that runs a policy."""
    limit = number(own.get("threshold"))
    found = metric_of(own, owner.monitored)
    what = "the alarm that runs a scaling policy"
    if limit is None:
        why = unknown_why(own.get("threshold")) or "it has no fixed threshold"
        owner.skip(what, f"its threshold is not known: {why}", alarm)
        return None
    if isinstance(found, str):
        owner.skip(what, found, alarm)
        return None
    compares = text(own.get("comparison_operator")) or "GreaterThanOrEqualToThreshold"
    limit *= found.factor
    scaled = replace(
        moves,
        steps=tuple(
            (
                a * found.factor if a is not None else None,
                b * found.factor if b is not None else None,
                n,
            )
            for a, b, n in moves.steps
        ),
    )
    points = whole(own.get("datapoints_to_alarm")) or whole(own.get("evaluation_periods")) or 1
    base = replace(
        owner.rule(found, policy), name=f"{owner.name} step scaling", alone=True, warm_up=0.0,
        simple=moves.simple,
    )  # fmt: skip
    if compares.startswith("Greater"):
        steps = scaled.out(limit, owner.weight)
        if steps:
            return replace(
                base,
                steps=steps,
                points_out=points,
                points_in=NEVER,
                cooldown_out=moves.waits,
                warm_up=owner.warm_up,
            )
    elif compares.startswith("Less"):
        into = scaled.into(limit, owner.weight)
        if into:
            return replace(
                base,
                steps=NO_STEP,
                in_steps=into,
                under=max(s.under for s in into),
                remove=max((s.remove for s in into), default=0.0) or 1.0,
                points_in=points,
                cooldown_in=moves.waits,
            )
    why = "it adds instances when its metric is low, or removes them when it is high"
    owner.skip(what, f"{why} ({compares})", alarm)
    return None


def _paired(rules: list[Scaling]) -> list[Scaling]:
    """Join a policy that adds with the one that removes on the same metric into one rule."""
    out: list[Scaling] = []
    into = [r for r in rules if r.steps == NO_STEP]
    for rule in (r for r in rules if r.steps != NO_STEP):
        partner = next(
            (
                r
                for r in into
                if rule.steps
                and not rule.in_steps
                and (r.metric, r.whole_group, r.period)
                == (rule.metric, rule.whole_group, rule.period)
            ),
            None,
        )
        if partner is None:
            out.append(rule)
            continue
        into.remove(partner)
        out.append(
            replace(
                rule,
                in_steps=partner.in_steps,
                under=partner.under,
                remove=partner.remove,
                points_in=partner.points_in,
                cooldown_in=partner.cooldown_in,
            )
        )
    return [*out, *into]


@dataclass(frozen=True, slots=True)
class Triggered:
    """An alarm that changes a group by a number of instances, as another service writes it.

    Attributes:
        alarm: The settings of the alarm, named as those of ``aws_cloudwatch_metric_alarm``.
        change: Instances added, or removed when it is negative.
    """

    alarm: Mapping[str, Any]
    change: float


def triggered(
    base: Scaling,
    alarms: Sequence[Triggered],
    *,
    monitored: float,
    cooldown: float,
    source: str,
) -> Scaling | None:
    """Return the scaling of a group whose alarms are written down in ``source`` itself.

    Args:
        base: The group's name, bounds and shares.
        alarms: The alarms.
        monitored: Seconds between the data points that its instances publish.
        cooldown: Seconds a change waits for the one before.
        source: The resource.
    """
    warm = value_of("asg.default_cooldown_s")
    owner = _Owner(base.name, base.min, base.max, monitored, warm, cooldown)
    rules: list[Scaling] = []
    for given in alarms:
        moves = _Moves("ChangeInCapacity", ((0.0, 0.0, given.change),), waits=cooldown)
        found = _on_alarm(owner, given.alarm, source, moves, source)
        if found is not None:
            rules.append(found)
    return joined(base, _paired(rules), [], owner.unread)


def _predicted(owner: _Owner, config: object, source: str) -> Scaling | None:
    """Return a rule that only follows its forecast, or None when it changes nothing."""
    if not isinstance(config, Mapping) or text(config.get("mode")) != "ForecastAndScale":
        return None  # AWS only draws the forecast in the default mode
    spec = next(
        iter(blocks(config, "metric_specification") or blocks(config, "metric_specifications")), {}
    )
    kind = at(spec, "predefined_metric_pair_specification", "predefined_metric_type") or at(
        spec, "predefined_scaling_metric_specification", "predefined_metric_type"
    )
    found = predefined(text(kind), owner.monitored)
    target = number(spec.get("target_value"))
    if isinstance(found, str) or target is None:
        why = found if isinstance(found, str) else "its target is not known"
        owner.skip("predictive scaling", why, source)
        return None
    buffer = number(config.get("scheduling_buffer_time"))
    beyond = 0.0
    if text(config.get("max_capacity_breach_behavior")) == "IncreaseMaxCapacity":
        beyond = float("inf")  # the maximum gives way to whatever the forecast asks for
        share = number(config.get("max_capacity_buffer")) or 0.0
        if share > 0:
            why = f"the maximum is raised to the forecast, without the {share:g}% on top of it"
            owner.skip("the buffer of predictive scaling", why, source)
    fact = "asg.schedule_buffer_s"
    base = owner.rule(found, source)
    return replace(
        base,
        name="predictive scaling",
        target=target * found.factor,
        points_out=NEVER,
        points_in=NEVER,
        forecast=Forecast(buffer if buffer is not None else value_of(fact), beyond),
        facts=(*base.facts, fact),
    )


# Auto Scaling groups ------------------------------------------------------------------------------


def group_weight(attrs: Mapping[str, Any]) -> float:
    """Return the units of capacity one instance of a mixed group counts for.

    A group with weights counts its minimum, maximum and wanted capacity in units. The machine
    the group is taken to run is its first one, and so is the weight.
    """
    overrides = blocks(attrs, "mixed_instances_policy", "launch_template", "override")
    return max(number(at(overrides, "weighted_capacity")) or 1.0, 1.0)


def _spot(attrs: Mapping[str, Any], wanted: float) -> float:
    """Return the share of a group's instances that are spot instances."""
    mix = at(attrs, "mixed_instances_policy", "instances_distribution")
    if mix is None:
        return 1.0 if attrs.get("spot_only") is True else 0.0
    base = number(at(mix, "on_demand_base_capacity")) or 0.0
    percent = number(at(mix, "on_demand_percentage_above_base_capacity"))
    above = max(wanted - base, 0.0) * (1 - (percent if percent is not None else 100.0) / 100)
    return above / wanted if wanted > 0 else 0.0


def _warm_pool(
    attrs: Mapping[str, Any], address: str, links: Links, high: float, weight: float
) -> WarmPool | None:
    found = blocks(attrs, "warm_pool")
    if not found:
        named = (text(attrs.get("name")),)
        kind = "aws_autoscaling_warm_pool"
        pools = by_reference_or_name(address, links, kind, "autoscaling_group_name", named)
        if not pools:
            return None
        found = [links.attrs(pools[0])]
    pool = found[0]
    prepared = number(pool.get("max_group_prepared_capacity"))
    running = text(pool.get("pool_state")) == "Running"
    fact = "asg.warm_running_ready_s" if running else "asg.warm_stopped_ready_s"
    reuse = blocks(pool, "instance_reuse_policy")
    return WarmPool(
        size=number(pool.get("min_size")) or 0.0,
        prepared=high if prepared is None or prepared < 0 else prepared / weight,
        ready_after=value_of(fact),
        paid=1.0 if running else 0.0,
        reuse=at(reuse, "reuse_on_scale_in") is True,
    )


def _detailed(address: str, links: Links) -> bool:
    if links.attrs(address).get("detailed_monitoring") is True:
        return True
    for template in links.used_by(address, "aws_launch_template"):
        if at(links.attrs(template), "monitoring", "enabled") is True:
            return True
    # A launch configuration turns it on unless it says otherwise.
    configurations = links.used_by(address, "aws_launch_configuration")
    return any(links.attrs(c).get("enable_monitoring") is not False for c in configurations)


def _scheduled(address: str, links: Links, name: str | None, weight: float) -> Iterator[Plan]:
    kind, attribute = "aws_autoscaling_schedule", "autoscaling_group_name"
    for action in by_reference_or_name(address, links, kind, attribute, (name,)):
        own = links.attrs(action)

        def size(key: str, own: Mapping[str, Any] = own) -> float | None:
            found = number(own.get(key))  # -1 leaves it as it is
            return found / weight if found is not None and found >= 0 else None

        cron = text(own.get("recurrence")) or ""
        yield Plan(
            cron=cron,
            once="" if cron else text(own.get("start_time")) or "",
            timezone=text(own.get("time_zone")) or "UTC",
            min=size("min_size"),
            max=size("max_size"),
            count=size("desired_capacity"),
            source=action,
            label=text(own.get("scheduled_action_name")) or "",
        )


def auto_scaling_group(address: str, links: Links) -> Scaling | None:
    """Return how an EC2 Auto Scaling group scales."""
    attrs = links.attrs(address)
    found = bounds(attrs.get("min_size"), attrs.get("max_size"))
    if found is None:
        return None
    weight = group_weight(attrs)
    low, high = found[0] / weight, found[1] / weight
    name = text(attrs.get("name"))
    detailed = _detailed(address, links)
    period_fact = "asg.detailed_metric_period_s" if detailed else "asg.metric_period_s"
    asked = (number(attrs.get(key)) for key in ("default_instance_warmup", "default_cooldown"))
    warm = next((n for n in asked if n is not None and n >= 0), value_of("asg.default_cooldown_s"))
    cooldown = number(attrs.get("default_cooldown"))
    owner = _Owner(
        "Auto Scaling group",
        low,
        high,
        monitored=value_of(period_fact),
        warm_up=warm,
        cooldown=cooldown if cooldown is not None else value_of("asg.default_cooldown_s"),
        facts=(period_fact, "asg.default_cooldown_s"),
        weight=weight,
    )
    rules: list[Scaling] = []
    kind, attribute = "aws_autoscaling_policy", "autoscaling_group_name"
    for policy in by_reference_or_name(address, links, kind, attribute, (name,)):
        rules.extend(_group_policy(owner, policy, links))
    _follows_tasks(owner, address, links)
    plans = [_checked(p, owner) for p in _scheduled(address, links, name, weight)]
    kept = [p for p in plans if p is not None]
    base = replace(
        owner.bounds,
        warm_pool=_warm_pool(attrs, address, links, high, weight),
        spot=_spot(attrs, number(attrs.get("desired_capacity")) or low * weight),
    )
    return joined(base, _paired(rules), kept, owner.unread)


def _group_policy(owner: _Owner, policy: str, links: Links) -> Iterator[Scaling]:
    own = links.attrs(policy)
    if own.get("enabled") is False:
        return
    waits = number(own.get("estimated_instance_warmup"))
    mine = replace(owner, warm_up=waits) if waits else owner
    tracking = blocks(own, "target_tracking_configuration")
    predictive = blocks(own, "predictive_scaling_configuration")
    moves = _moves(own, owner.cooldown)
    found: Scaling | None = None
    if tracking:
        found = _tracked(mine, tracking[0], policy)
    elif predictive:
        found = _predicted(mine, predictive[0], policy)
    elif moves is not None:
        yield from _alarmed(mine, policy, moves, links)
    else:
        why = next((w for v in own.values() if (w := unknown_why(v))), "it has no settings")
        owner.skip("a scaling policy", f"what it does is not known: {why}", policy)
    if found is not None:
        yield found


def _follows_tasks(owner: _Owner, address: str, links: Links) -> None:
    for provider in links.users_of(address, "aws_ecs_capacity_provider"):
        managed = at(links.attrs(provider), "auto_scaling_group_provider", "managed_scaling")
        if text(at(managed, "status")) == "ENABLED":
            owner.skip(
                "the managed scaling of a capacity provider",
                "it adds machines for tasks without room; send the load to the services whose "
                "tasks run here, and the machines follow them",
                provider,
            )


# Application Auto Scaling -------------------------------------------------------------------------

_NAMED_FIRST: Final = ("function", "endpoint")
"""Ids of scalable targets that go on after the name: an alias, a variant."""
_COOLDOWNS: Final[Mapping[str, str | None]] = {
    "elasticache": "elasticache.cooldown_s",
    "lambda": None,
}
"""What target tracking waits after a change when the policy doesn't say, where it isn't 300 s."""
_SCHEDULE: Final = re.compile(r"(at|cron|rate)\((.*)\)")


def _checked(plan: Plan, owner: _Owner) -> Plan | None:
    """Return a plan that says when it starts and what it changes; note one that doesn't."""
    if not plan.cron and not plan.once:
        owner.skip("a scheduled action", "its time is not known", plan.source)
        return None
    if plan.min is None and plan.max is None and plan.count is None:
        owner.skip("a scheduled action", "what it changes is not known", plan.source)
        return None
    return plan


def _event_time(schedule: str) -> tuple[str, str] | None:
    """Return the cron fields or the moment of an ``at()`` or ``cron()`` expression."""
    found = _SCHEDULE.fullmatch(schedule.strip())
    if found is None or found[1] == "rate":
        return None
    if found[1] == "at":
        return "", found[2].strip()
    fields = found[2].split()
    if len(fields) != 6 or any(c in "".join(fields[:5]) for c in "LW#"):
        return None
    minute, hour, day, month, weekday, year = fields
    if year != "*":
        return None
    parts = (minute, hour, day, month, days_from_one(weekday))
    return " ".join("*" if p == "?" else p for p in parts), ""


def _actions(target: str, links: Links, owner: _Owner) -> Iterator[Plan]:
    own = links.attrs(target)
    entries: list[tuple[str, Mapping[str, Any]]] = [
        (target, b) for b in blocks(own, "scheduled_actions")
    ]
    kind, attribute = "aws_appautoscaling_scheduled_action", "resource_id"
    names = (text(own.get("resource_id")),)
    dimension = own.get("scalable_dimension")
    for action in by_reference_or_name(target, links, kind, attribute, names):
        given = links.attrs(action)
        if text(given.get("scalable_dimension")) in (None, dimension):
            entries.append((action, given))
    for source, entry in entries:
        when = text(entry.get("schedule"))
        read = _event_time(when) if when is not None else None
        if read is None:
            why = f"its time {when!r} can't be followed" if when else "its time is not known"
            owner.skip("a scheduled action", why, source)
            continue
        change = next(iter(blocks(entry, "scalable_target_action")), {})
        plan = Plan(
            cron=read[0],
            once=read[1],
            timezone=text(entry.get("timezone")) or "UTC",
            min=number(change.get("min_capacity")),
            max=number(change.get("max_capacity")),
            source=source,
            label=text(entry.get("name")) or text(entry.get("scheduled_action_name")) or "",
        )
        checked = _checked(plan, owner)
        if checked is not None:
            yield checked


def _is_named(resource_id: str, name: str) -> bool:
    """Whether a target's id names a resource: ``service/shop/web``, ``function:web:live``."""
    parts = re.split("[/:]", resource_id)
    return name in (parts[1:2] if parts[0] in _NAMED_FIRST else parts[-1:])


def _targets(
    address: str, links: Links, dimension: str, near: Sequence[str] = (), name_in: str = "name"
) -> Iterator[tuple[str, float, float]]:
    """Yield the scalable targets of a resource in a dimension, with their bounds."""
    name = text(links.attrs(address).get(name_in))
    kind = "aws_appautoscaling_target"
    listed = {t for a in (address, *near) for t in links.users_of(a, kind)}
    if name is not None:
        for known, targets in links.by_text(kind, "resource_id").items():
            if _is_named(known, name):
                listed.update(targets)
    for target in sorted(listed):
        own = links.attrs(target)
        found = bounds(own.get("min_capacity"), own.get("max_capacity"))
        if found is not None and dimension in (text(own.get("scalable_dimension")) or ""):
            yield target, *found


def _policies(target: str, links: Links) -> list[str]:
    own = links.attrs(target)
    kind = "aws_appautoscaling_policy"
    names = (text(own.get("resource_id")),)
    found = by_reference_or_name(target, links, kind, "resource_id", names)
    dimension = own.get("scalable_dimension")
    return [p for p in found if text(links.attrs(p).get("scalable_dimension")) in (None, dimension)]


def application(
    address: str,
    links: Links,
    name: str,
    dimension: str,
    *,
    near: Sequence[str] = (),
    name_in: str = "name",
) -> Scaling | None:
    """Return the scaling by Application Auto Scaling: a scalable target and what names it.

    Args:
        address: What is scaled.
        links: The graph's references.
        name: What to call it in results.
        dimension: A part of the scalable dimension.
        near: Resources a target may refer to in its place, such as a function's alias.
        name_in: The attribute with the name that the target's id has.
    """
    for target, low, high in _targets(address, links, dimension, near, name_in):
        fact = _COOLDOWNS.get(dimension.split(":")[0], "ecs.cooldown_s")
        cool = value_of(fact) if fact is not None else 0.0
        facts = (fact,) if fact is not None else ()
        owner = _Owner(name, low, high, cooldown=cool, waits=cool, facts=facts, service=True)
        rules: list[Scaling] = []
        for policy in _policies(target, links):
            own = links.attrs(policy)
            tracking = blocks(own, "target_tracking_scaling_policy_configuration")
            predictive = blocks(own, "predictive_scaling_policy_configuration")
            stepped = blocks(own, "step_scaling_policy_configuration")
            moves = _moves(stepped[0], cool) if stepped else None
            found: Scaling | None = None
            if tracking:
                found = _tracked(owner, tracking[0], policy)
            elif predictive:
                found = _predicted(owner, predictive[0], policy)
            elif moves is not None:
                rules.extend(_alarmed(owner, policy, moves, links))
            else:
                owner.skip("a scaling policy", "what it does is not known", policy)
            if found is not None:
                rules.append(found)
        plans = list(_actions(target, links, owner))
        done = joined(owner.bounds, _paired(rules), plans, owner.unread)
        if done is not None:
            return done
    return None


def table_scaling(
    address: str, links: Links, dimension: str, service: str = "DynamoDB"
) -> Scaling | None:
    """Return how Application Auto Scaling changes a table's read or write capacity.

    Args:
        address: The table.
        links: The graph's references.
        dimension: ``ReadCapacityUnits`` or ``WriteCapacityUnits``.
        service: Whose table it is: DynamoDB's, or that of Keyspaces, which scales alike.
    """
    name_in = "table_name" if service == "Keyspaces" else "name"
    for target, low, high in _targets(address, links, f"table:{dimension}", (), name_in):
        owner = _Owner(f"{service} auto scaling", low, high)
        plans = tuple(_actions(target, links, owner))
        rule = Scaling(
            name=owner.name,
            min=low,
            max=high,
            facts=("dynamodb.scale_apply_s", "dynamodb.decreases"),
            source=target,
            plans=plans,
            unread=tuple(owner.unread),
        )
        for policy in _policies(target, links):
            config = at(links.attrs(policy), "target_tracking_scaling_policy_configuration")
            wanted = number(at(config, "target_value"))
            waits = number(at(config, "scale_out_cooldown")) or 0.0
            if wanted:
                return replace(
                    rule,
                    target=wanted,
                    points_out=int(value_of("dynamodb.scale_out_periods")),
                    points_in=NEVER
                    if at(config, "disable_scale_in") is True
                    else int(value_of("aws.alarm_points_in")),
                    scale_in_ratio=max(1 - value_of("dynamodb.scale_in_points") / wanted, 0.0),
                    cooldown_out=waits,
                    last_counts=waits > 0,
                    cooldown_in=number(at(config, "scale_in_cooldown")) or 0.0,
                    facts=(
                        "dynamodb.scale_out_periods",
                        "aws.alarm_points_in",
                        "dynamodb.scale_in_points",
                        *rule.facts,
                    ),
                    source=policy,
                )
        if plans:
            return rule
    return None
