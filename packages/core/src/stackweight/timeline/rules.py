"""How a group of instances scales, read from the stack's code.

Each reader turns one platform's settings into a :class:`Scaling`: the bounds, the metric and
its target or steps, and the delays the platform documents (:mod:`stackweight.timeline.facts`).
What the code does not say keeps the platform's default, and the facts used are recorded so the
result can name them.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.pods import mappings
from stackweight.kubernetes.replicas import counts_requests
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.schema import ScalingDef, ScalingMetric

__all__ = ["Scaling", "Step", "scaling_of", "table_scaling", "with_settings"]


@dataclass(frozen=True, slots=True)
class Step:
    """One step rule: at or above ``above``, add ``add`` instances or ``percent`` of them."""

    above: float
    add: float = 0.0
    percent: float = 0.0


@dataclass(frozen=True, slots=True)
class Scaling:
    """How a group changes its number of instances.

    Attributes:
        name: The platform's name for it, shown in results.
        min: Fewest instances.
        max: Most instances.
        metric: What it follows; percent for ``cpu`` and ``memory``, else per instance.
        target: The figure it keeps the metric at; None with step rules.
        steps: Step rules, lowest first.
        under: Scale in when the metric is under this, with step rules.
        remove: Instances removed at a time, with step rules.
        period: Seconds between readings of the metric; each reading is their average.
        delay: Seconds before a reading can be used.
        points_out: Readings above the target before instances are added.
        points_in: Readings under the target before instances are removed.
        cooldown_out: Seconds after adding before adding again.
        cooldown_in: Seconds after a change before removing.
        warm_up: Seconds a new instance is left out of the metric.
        tolerance: Relative difference from the target that is ignored.
        window_in: Scale in only to the highest count wanted in this many seconds.
        scale_in_ratio: The metric must be under this share of the target to scale in.
        burst_out: Most instances added per period: a count, and a share of those running.
        facts: Ids of the facts it rests on.
        source: The resource the rule comes from.
    """

    name: str
    min: float
    max: float
    metric: ScalingMetric = "cpu"
    target: float | None = None
    steps: tuple[Step, ...] = ()
    under: float = 0.0
    remove: float = 1.0
    period: float = 60.0
    delay: float = 0.0
    points_out: int = 1
    points_in: int = 1
    cooldown_out: float = 0.0
    cooldown_in: float = 0.0
    warm_up: float = 0.0
    tolerance: float = 0.0
    window_in: float = 0.0
    scale_in_ratio: float = 1.0
    burst_out: tuple[float, float] | None = None
    facts: tuple[str, ...] = ()
    source: str | None = None


_AWS_FACTS: Final = (
    "aws.alarm_points_out",
    "aws.metric_delay_s",
    "aws.alarm_points_in",
    "aws.scale_in_ratio",
)
_AWS_METRICS: Final[Mapping[str, ScalingMetric]] = {
    "ASGAverageCPUUtilization": "cpu",
    "ECSServiceAverageCPUUtilization": "cpu",
    "ECSServiceAverageMemoryUtilization": "memory",
    "RDSReaderAverageCPUUtilization": "cpu",
    "ALBRequestCountPerTarget": "requests",
}


def _aws_target(name: str, low: float, high: float, period: float) -> Scaling:
    """AWS target tracking: alarms of three minutes out and fifteen in."""
    out = max(1, round(value_of("aws.alarm_points_out") * 60 / period))
    if period < 60:  # high resolution metrics: three points of the shorter period
        out = int(value_of("aws.alarm_points_out"))
    return Scaling(
        name=name,
        min=low,
        max=high,
        period=period,
        delay=value_of("aws.metric_delay_s") if period >= 60 else 10.0,
        points_out=out,
        points_in=max(1, round(value_of("aws.alarm_points_in") * 60 / period)),
        scale_in_ratio=value_of("aws.scale_in_ratio"),
        facts=_AWS_FACTS,
    )


def _asg(address: str, links: Links) -> Scaling | None:
    attrs = links.attrs(address)
    low, high = number(attrs.get("min_size")), number(attrs.get("max_size"))
    if low is None or high is None or high <= low:
        return None
    detailed = False
    for template in links.used_by(address, "aws_launch_template", "aws_launch_configuration"):
        own = links.attrs(template)
        detailed = detailed or bool(
            at(own, "monitoring", "enabled") or own.get("enable_monitoring")
        )
    period = value_of("asg.detailed_metric_period_s" if detailed else "asg.metric_period_s")
    warm = next(
        (
            n
            for key in ("default_instance_warmup", "default_cooldown")
            if (n := number(attrs.get(key))) is not None
        ),
        value_of("asg.default_cooldown_s"),
    )
    period_fact = "asg.detailed_metric_period_s" if detailed else "asg.metric_period_s"
    for policy in links.users_of(address, "aws_autoscaling_policy"):
        own = links.attrs(policy)
        base = replace(
            _aws_target("Auto Scaling group", low, high, period),
            warm_up=number(own.get("estimated_instance_warmup")) or warm,
            source=policy,
        )
        base = replace(base, facts=(*base.facts, period_fact, "asg.default_cooldown_s"))
        tracked = _aws_tracked(own, "target_tracking_configuration", base)
        if tracked is not None:
            return tracked
        stepped = _aws_steps(policy, links, base)
        if stepped is not None:
            return stepped
    return None


def _aws_tracked(own: Mapping[str, Any], block: str, base: Scaling) -> Scaling | None:
    config = at(own, block)
    target = number(at(config, "target_value"))
    if target is None or target <= 0:
        return None
    kind = text(at(config, "predefined_metric_specification", "predefined_metric_type"))
    metric = _AWS_METRICS.get(kind or "")
    if metric is None:
        return None
    if metric == "requests":  # the metric counts a minute's requests per target
        target /= 60
    cool_out = number(at(config, "scale_out_cooldown"))
    cool_in = number(at(config, "scale_in_cooldown"))
    if at(config, "disable_scale_in") is True:
        base = replace(base, points_in=10**9)
    return replace(
        base,
        metric=metric,
        target=target,
        cooldown_out=cool_out if cool_out is not None else base.cooldown_out,
        cooldown_in=cool_in if cool_in is not None else base.cooldown_in,
    )


def _aws_steps(policy: str, links: Links, base: Scaling) -> Scaling | None:
    """Step or simple scaling: the threshold is in the alarm that runs the policy."""
    own = links.attrs(policy)
    alarms = links.users_of(policy, "aws_cloudwatch_metric_alarm", attribute="alarm_actions")
    if not alarms:
        return None
    alarm = links.attrs(alarms[0])
    threshold = number(alarm.get("threshold"))
    metric = {"CPUUtilization": "cpu", "MemoryUtilization": "memory"}.get(
        text(alarm.get("metric_name")) or ""
    )
    if threshold is None or metric is None:
        return None
    percent = own.get("adjustment_type") == "PercentChangeInCapacity"

    def step(lower: float, amount: float) -> Step:
        above = threshold + lower
        return Step(above, percent=amount) if percent else Step(above, add=amount)

    steps: list[Step] = []
    raw = own.get("step_adjustment")
    for entry in raw if isinstance(raw, list) else []:
        amount = number(at(entry, "scaling_adjustment"))
        if amount is not None and amount > 0:
            steps.append(step(number(at(entry, "metric_interval_lower_bound")) or 0.0, amount))
    simple = number(own.get("scaling_adjustment"))
    if not steps and simple is not None and simple > 0:
        steps.append(step(0.0, simple))
    if not steps:
        return None
    period = number(alarm.get("period")) or base.period
    cooldown = number(own.get("cooldown"))
    return replace(
        base,
        name=f"{base.name} step scaling",
        metric="cpu" if metric == "cpu" else "memory",
        target=None,
        steps=tuple(sorted(steps, key=lambda s: s.above)),
        under=threshold / 2,
        period=max(period, base.period),
        points_out=int(number(alarm.get("evaluation_periods")) or 1),
        cooldown_out=cooldown if simple is not None and cooldown is not None else 0.0,
    )


def _application(address: str, links: Links, name: str, dimension: str) -> Scaling | None:
    """Application Auto Scaling: a scalable target, and the policies that name it."""
    for target in links.users_of(address, "aws_appautoscaling_target"):
        own = links.attrs(target)
        wanted = text(own.get("scalable_dimension")) or ""
        if dimension not in wanted:
            continue
        low, high = number(own.get("min_capacity")), number(own.get("max_capacity"))
        if low is None or high is None or high <= low:
            continue
        base = replace(
            _aws_target(name, low, high, 60.0),
            cooldown_out=value_of("ecs.cooldown_s"),
            cooldown_in=value_of("ecs.cooldown_s"),
            facts=(*_AWS_FACTS, "ecs.cooldown_s"),
        )
        for policy in links.users_of(target, "aws_appautoscaling_policy"):
            settings = links.attrs(policy)
            tracked = _aws_tracked(settings, "target_tracking_scaling_policy_configuration", base)
            if tracked is not None:
                return replace(tracked, source=policy)
    return None


def table_scaling(address: str, links: Links, dimension: str) -> Scaling | None:
    """Return how DynamoDB auto scaling changes a table's read or write capacity.

    Args:
        address: The table.
        links: The graph's references.
        dimension: ``ReadCapacityUnits`` or ``WriteCapacityUnits``.
    """
    for target in links.users_of(address, "aws_appautoscaling_target"):
        own = links.attrs(target)
        low, high = number(own.get("min_capacity")), number(own.get("max_capacity"))
        if dimension not in (text(own.get("scalable_dimension")) or ""):
            continue
        if low is None or high is None or high <= low:
            continue
        for policy in links.users_of(target, "aws_appautoscaling_policy"):
            config = at(links.attrs(policy), "target_tracking_scaling_policy_configuration")
            wanted = number(at(config, "target_value"))
            if wanted:
                return Scaling(
                    name="DynamoDB auto scaling",
                    min=low,
                    max=high,
                    target=wanted,
                    period=60.0,
                    points_out=int(value_of("dynamodb.scale_out_periods")),
                    points_in=int(value_of("aws.alarm_points_in")),
                    facts=(
                        "dynamodb.scale_out_periods",
                        "aws.alarm_points_in",
                        "dynamodb.scale_apply_s",
                    ),
                    source=policy,
                )
    return None


def _mig(address: str, links: Links) -> Scaling | None:
    kinds = ("google_compute_autoscaler", "google_compute_region_autoscaler")
    for scaler in links.users_of(address, *kinds, attribute="target"):
        policy = at(links.attrs(scaler), "autoscaling_policy")
        low, high = number(at(policy, "min_replicas")), number(at(policy, "max_replicas"))
        if low is None or high is None or high <= low:
            continue
        share = number(at(policy, "cpu_utilization", "target"))
        initial = number(at(policy, "cooldown_period"))
        return Scaling(
            name="managed instance group autoscaler",
            min=low,
            max=high,
            target=(share if share is not None else 0.6) * 100,
            period=60.0,
            warm_up=initial if initial is not None else value_of("mig.initialization_s"),
            window_in=value_of("mig.stabilization_s"),
            burst_out=(1.0, 0.5),
            facts=("mig.initialization_s", "mig.stabilization_s"),
            source=scaler,
        )
    return None


def _iso_seconds(value: object) -> float | None:
    """Read an ISO 8601 duration such as ``PT5M``."""
    found = text(value)
    if found is None or not found.startswith("PT"):
        return None
    total, digits = 0.0, ""
    for char in found[2:]:
        if char.isdigit() or char == ".":
            digits += char
        elif char in "HMS" and digits:
            total += float(digits) * {"H": 3600, "M": 60, "S": 1}[char]
            digits = ""
        else:
            return None
    return total or None


def _azure(address: str, links: Links) -> Scaling | None:
    kind = "azurerm_monitor_autoscale_setting"
    for setting in links.users_of(address, kind, attribute="target_resource_id"):
        profile = at(links.attrs(setting), "profile")
        if isinstance(profile, list):
            profile = profile[0] if profile else None
        low = number(at(profile, "capacity", "minimum"))
        high = number(at(profile, "capacity", "maximum"))
        rules = profile.get("rule") if isinstance(profile, Mapping) else None
        if low is None or high is None or high <= low or not isinstance(rules, list):
            continue
        steps: list[Step] = []
        under, remove = 0.0, 1.0
        window = value_of("azure.autoscale_window_s")
        cool = value_of("azure.cooldown_s")
        for rule in rules:
            name = text(at(rule, "metric_trigger", "metric_name"))
            if name not in ("Percentage CPU", "CpuPercentage"):
                continue
            limit = number(at(rule, "metric_trigger", "threshold")) or 0.0
            amount = number(at(rule, "scale_action", "value")) or 1.0
            if at(rule, "scale_action", "direction") == "Increase":
                percent = at(rule, "scale_action", "type") == "PercentChangeCount"
                steps.append(Step(limit, 0.0, amount) if percent else Step(limit, amount))
                window = _iso_seconds(at(rule, "metric_trigger", "time_window")) or window
                cool = _iso_seconds(at(rule, "scale_action", "cooldown")) or cool
            else:
                under, remove = limit, amount
        if steps:
            run = value_of("azure.autoscale_run_s")
            return Scaling(
                name="autoscale setting",
                min=low,
                max=high,
                steps=tuple(sorted(steps, key=lambda s: s.above)),
                under=under,
                remove=remove,
                period=run,
                points_out=max(1, round(window / run / 2)),
                points_in=max(1, round(window / run)),
                cooldown_out=cool,
                cooldown_in=cool,
                facts=("azure.autoscale_run_s", "azure.autoscale_window_s", "azure.cooldown_s"),
                source=setting,
            )
    return None


_MEMORY: Final = "pod_memory_request_gib"


def _pod_metric(attrs: Mapping[str, Any]) -> tuple[ScalingMetric, float] | None:
    """Return what the pod autoscaler follows, CPU first: a metric and its target per pod."""
    found: dict[ScalingMetric, float] = {}
    for item in mappings(attrs.get("scaling_metrics")):
        kind, value = str(item.get("kind")), number(item.get("value"))
        if value is None or value <= 0:
            continue
        name, _, style = kind.partition("_")
        if name == "cpu" or name == "memory":
            each = number(attrs.get("pod_cpu_request" if name == "cpu" else _MEMORY)) or 0.0
            # An amount per pod is a share of what the pod asks for.
            share = value if style == "utilization" else value / each * 100 if each else None
            if share is not None:
                found.setdefault("cpu" if name == "cpu" else "memory", share)
        elif counts_requests(str(item.get("name") or "")):
            found.setdefault("requests", value)
    order: tuple[ScalingMetric, ...] = ("cpu", "requests", "memory")
    return next(((m, found[m]) for m in order if m in found), None)


def _hpa(address: str, links: Links) -> Scaling | None:
    """Read the limits that the cluster's autoscaler gives a workload."""
    attrs = links.attrs(address)
    high = number(attrs.get("max_replicas"))
    if "scaled_by" not in attrs or high is None:
        return None
    low = max(number(attrs.get("min_replicas")) or 0.0, 1.0)
    metric = _pod_metric(attrs)
    if high <= low or metric is None:
        return None
    scaler = text(attrs.get("scaled_by"))
    return replace(hpa_defaults(low, high), metric=metric[0], target=metric[1], source=scaler)


def hpa_defaults(low: float, high: float) -> Scaling:
    """Return a HorizontalPodAutoscaler with the documented default behaviour."""
    return Scaling(
        name="HorizontalPodAutoscaler",
        min=low,
        max=high,
        target=80.0,
        period=value_of("hpa.period_s"),
        delay=value_of("hpa.metric_delay_s"),
        tolerance=value_of("hpa.tolerance"),
        window_in=value_of("hpa.scale_down_window_s"),
        burst_out=(value_of("hpa.scale_up_pods"), value_of("hpa.scale_up_percent") / 100),
        facts=(
            "hpa.period_s",
            "hpa.tolerance",
            "hpa.scale_down_window_s",
            "hpa.scale_up_pods",
            "hpa.scale_up_percent",
            "hpa.metric_delay_s",
        ),
    )


def scaling_of(address: str, links: Links) -> Scaling | None:
    """Return how the resource at ``address`` scales, or None when its code says nothing."""
    resource = links.graph.resources[address]
    kind = resource.type
    if kind == "aws_autoscaling_group":
        return _asg(address, links)
    if kind == "aws_ecs_service":
        return _application(address, links, "ECS service auto scaling", "ecs:service")
    if kind in (
        "google_compute_instance_group_manager",
        "google_compute_region_instance_group_manager",
    ):
        return _mig(address, links)
    if kind.startswith(
        (
            "azurerm_linux_virtual_machine_scale_set",
            "azurerm_windows_virtual_machine_scale_set",
            "azurerm_orchestrated_virtual_machine_scale_set",
            "azurerm_service_plan",
        )
    ):
        return _azure(address, links)
    if kind in WORKLOAD_TYPES:
        return _hpa(address, links)
    return None


def _generic(provider: str, kind: str, low: float, high: float) -> Scaling:
    if kind in WORKLOAD_TYPES:
        return hpa_defaults(low, high)
    if provider == "gcp":
        return Scaling(
            name="autoscaler",
            min=low,
            max=high,
            target=60.0,
            warm_up=value_of("mig.initialization_s"),
            window_in=value_of("mig.stabilization_s"),
            burst_out=(1.0, 0.5),
            facts=("mig.initialization_s", "mig.stabilization_s"),
        )
    if provider == "azure":
        return Scaling(
            name="autoscale setting",
            min=low,
            max=high,
            target=70.0,
            period=value_of("azure.autoscale_run_s"),
            points_out=5,
            points_in=5,
            cooldown_out=value_of("azure.cooldown_s"),
            cooldown_in=value_of("azure.cooldown_s"),
            facts=("azure.autoscale_run_s", "azure.autoscale_window_s", "azure.cooldown_s"),
        )
    base = _aws_target("target tracking", low, high, 60.0)
    if kind == "aws_autoscaling_group":
        warm = value_of("asg.default_cooldown_s")
        return replace(
            base, target=60.0, warm_up=warm, facts=(*_AWS_FACTS, "asg.default_cooldown_s")
        )
    cool = value_of("ecs.cooldown_s")
    return replace(
        base,
        target=60.0,
        cooldown_out=cool,
        cooldown_in=cool,
        facts=(*_AWS_FACTS, "ecs.cooldown_s"),
    )


def with_settings(
    found: Scaling | None, given: ScalingDef, provider: str, kind: str, instances: float
) -> Scaling | None:
    """Return the scaling with the definition's own figures in place of the code's."""
    low = given.min if given.min is not None else (found.min if found else instances)
    high = given.max if given.max is not None else (found.max if found else None)
    if high is None:
        high = instances if given.min is None else max(instances, low)
    low = min(low, high)
    if high <= low:
        return None
    base = found if found is not None else _generic(provider, kind, low, high)
    changes: dict[str, Any] = {"min": low, "max": high}
    if given.metric is not None and given.metric != base.metric:
        changes["metric"] = given.metric
    if given.target is not None:
        changes.update(target=given.target, steps=())
    if given.steps is not None:
        steps = [Step(s.above, s.add or 0.0, s.add_percent or 0.0) for s in given.steps]
        changes.update(target=None, steps=tuple(sorted(steps, key=lambda s: s.above)))
        changes["under"] = given.scale_in.under if given.scale_in else 0.0
        changes["remove"] = given.scale_in.remove if given.scale_in else 1.0
    period = given.period
    if period is not None:
        changes["period"] = max(period, 1.0)
        if given.points_out is None and base.period and period < base.period:
            changes["points_out"] = base.points_out
    renames = {
        "delay": "delay",
        "points_out": "points_out",
        "points_in": "points_in",
        "cooldown_out": "cooldown_out",
        "cooldown_in": "cooldown_in",
        "warm_up": "warm_up",
    }
    for name, field in renames.items():
        value = getattr(given, name)
        if value is not None:
            changes[field] = value
    if math.isinf(high):
        changes["max"] = 1e9
    return replace(base, **changes)
