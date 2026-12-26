"""How a group of instances scales, read from the stack's code.

Each reader in :mod:`stackweight.timeline.readers` turns one platform's settings into a
:class:`Scaling`: the bounds, the metrics with their targets or steps, and the delays the platform
documents (:mod:`stackweight.timeline.facts`).
What the code does not say keeps the platform's default, and the facts used are recorded so the
result can name them.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Final

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links
from stackweight.timeline.readers.aws import (
    AWS_FACTS,
    application,
    auto_scaling_group,
    aws_target,
    table_scaling,
)
from stackweight.timeline.readers.aws_groups import SERVICES, service_scaling
from stackweight.timeline.readers.azure import (
    AZURE_FACTS,
    autoscale_setting,
    container_app,
)
from stackweight.timeline.readers.google import managed_instance_group
from stackweight.timeline.readers.kubernetes import autoscaled, hpa_defaults, resized
from stackweight.timeline.scaling import NEVER, Scaling, Step, Unread
from stackweight.timeline.schema import ScalingDef

__all__ = [
    "Scaling",
    "Step",
    "beside",
    "hpa_defaults",
    "scaling_of",
    "table_scaling",
    "with_settings",
]

_AZURE: Final = frozenset(
    {
        "azurerm_linux_virtual_machine_scale_set",
        "azurerm_windows_virtual_machine_scale_set",
        "azurerm_orchestrated_virtual_machine_scale_set",
        "azurerm_service_plan",
        "azurerm_app_service_plan",
        "azurerm_virtual_machine_scale_set",
    }
)


def scaling_of(address: str, links: Links) -> Scaling | None:
    """Return how the resource at ``address`` scales, or None when its code says nothing.

    A result without a target and without steps has bounds, or changes by the clock, and names in
    ``unread`` what else moves it.
    """
    kind = links.graph.resources[address].type
    if kind == "aws_autoscaling_group":
        return auto_scaling_group(address, links)
    if kind == "aws_ecs_service":
        return application(address, links, "ECS service auto scaling", "ecs:service")
    if kind in (
        "google_compute_instance_group_manager",
        "google_compute_region_instance_group_manager",
    ):
        return managed_instance_group(address, links)
    if kind in _AZURE:
        return autoscale_setting(address, links)
    if kind == "azurerm_container_app":
        return container_app(address, links)
    if kind in WORKLOAD_TYPES:
        return autoscaled(address, links)
    return service_scaling(address, links) if kind in SERVICES else None


def beside(address: str, links: Links) -> list[Unread]:
    """Return what scales the resource at ``address`` in a way the simulation doesn't follow.

    Args:
        address: The resource.
        links: The graph's references.
    """
    kind = links.graph.resources[address].type
    if kind not in WORKLOAD_TYPES:
        return []  # the rest is in the list of what scales: stackweight.timeline.listed
    attrs = links.attrs(address)
    return [] if "scaled_by" in attrs else list(resized(attrs))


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
            delay=value_of("azure.metric_delay_s") + value_of("azure.autoscale_run_s") / 2,
            average_out=value_of("azure.autoscale_window_s"),
            average_in=value_of("azure.autoscale_window_s"),
            cooldown_out=value_of("azure.cooldown_s"),
            cooldown_in=value_of("azure.cooldown_s"),
            cooldown_all=True,
            facts=AZURE_FACTS,
        )
    base = aws_target("target tracking", low, high, 60.0)
    if kind == "aws_autoscaling_group":
        warm = value_of("asg.default_cooldown_s")
        return replace(
            base,
            target=60.0,
            warm_up=warm,
            in_service=True,
            facts=(*AWS_FACTS, "asg.default_cooldown_s"),
        )
    cool = value_of("ecs.cooldown_s")
    return replace(
        base,
        target=60.0,
        cooldown_out=cool,
        cooldown_in=cool,
        last_counts=True,
        facts=(*AWS_FACTS, "ecs.cooldown_s"),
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
    if found is None and low == high == instances:
        return None
    base = found if found is not None else _generic(provider, kind, low, high)
    changes: dict[str, Any] = {"min": low, "max": high}
    if given.metric is not None and given.metric != base.metric:
        changes["metric"] = given.metric
    if given.min or given.metric in ("cpu", "memory"):
        changes["idle"] = None  # some always stay, or nothing could start the first one again
    if given.target is not None:
        changes.update(target=given.target, steps=(), in_steps=(), alone=False)
    if given.steps is not None:
        steps = (Step(s.above, s.add or 0.0, s.add_percent or 0.0) for s in given.steps)
        ordered = tuple(sorted(steps, key=lambda s: s.above))
        changes.update(target=None, steps=ordered, in_steps=())
        changes["under"] = given.scale_in.under if given.scale_in else 0.0
        changes["remove"] = given.scale_in.remove if given.scale_in else 1.0
        if given.scale_in and base.points_in >= NEVER:  # the code has nothing that removes any
            changes["points_in"] = _generic(provider, kind, low, high).points_in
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
