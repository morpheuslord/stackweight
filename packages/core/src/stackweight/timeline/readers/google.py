"""How the autoscaler of a Google Cloud managed instance group works.

Each signal is a rule of its own and the group follows the one that asks for most machines. A
schedule keeps a least number of them for its hours. A group whose only signal can't be followed
says so: it never gets the CPU target that Google uses when a policy names no signal at all.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any, Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.parts import (
    blocks,
    bounds,
    by_reference_or_name,
    joined,
    mentions,
)
from stackweight.timeline.scaling import NEVER, Forecast, Limit, Plan, Scaling, Unread
from stackweight.timeline.schema import ScalingMetric

__all__ = ["managed_instance_group", "mig_defaults"]

_SCALERS: Final = ("google_compute_autoscaler", "google_compute_region_autoscaler")
_BALANCED: Final = ("google_compute_backend_service", "google_compute_region_backend_service")
_ONLY_OUT: Final = frozenset({"ONLY_UP", "ONLY_SCALE_OUT"})
_METRICS: Final[Mapping[str, tuple[ScalingMetric, float]]] = {
    "agent.googleapis.com/memory/percent_used": ("memory", 1.0),
    "compute.googleapis.com/instance/cpu/utilization": ("cpu", 100.0),
    "compute.googleapis.com/instance/network/received_bytes_count": ("network_in", 1.0),
    "compute.googleapis.com/instance/network/sent_bytes_count": ("network_out", 1.0),
    "loadbalancing.googleapis.com/https/request_count": ("requests", 1.0),
    "loadbalancing.googleapis.com/https/backend_request_count": ("requests", 1.0),
    "pubsub.googleapis.com/subscription/num_undelivered_messages": ("queue", 1.0),
    "pubsub.googleapis.com/subscription/oldest_unacked_message_age": ("queue_age", 1.0),
}
"""Cloud Monitoring metrics that the load gives, and the factor to its units."""


def mig_defaults(low: float, high: float) -> Scaling:
    """Return the behaviour of the autoscaler without a target."""
    return Scaling(
        name="managed instance group autoscaler",
        min=low,
        max=high,
        period=60.0,
        delay=value_of("mig.delay_s"),
        warm_up=value_of("mig.initialization_s"),
        window_in=value_of("mig.stabilization_s"),
        crowded=(value_of("mig.crowded_percent"), value_of("mig.crowded_growth") / 100),
        facts=(
            "mig.delay_s",
            "mig.initialization_s",
            "mig.stabilization_s",
            "mig.crowded_percent",
            "mig.crowded_growth",
        ),
    )


def _custom(base: Scaling, metric: Mapping[str, Any]) -> Scaling | str:
    name = text(metric.get("name"))
    if name is None:
        return "the name of its metric is not known"
    found = _METRICS.get(name)
    if found is None:
        return f"the metric {name} is not one that the load gives"
    each, target = number(metric.get("single_instance_assignment")), number(metric.get("target"))
    aim = each if each is not None else target
    if not aim:
        return f"the target of {name} is not known"
    kind, factor = found
    if metric.get("type") == "DELTA_PER_MINUTE":
        factor /= 60
    # A metric of the machines is averaged over them; any other is one figure for the group.
    group = each is None and not name.startswith(("agent.", "compute.")) and kind != "queue_age"
    return replace(base, metric=kind, target=aim * factor, whole_group=group, measures=name)


def _balancer(base: Scaling, address: str, target: float, links: Links) -> Scaling | str:
    """Return the rule on the serving capacity that a backend service gives each machine."""
    what = "load balancing use"
    for service in links.users_of(address, *_BALANCED, attribute="backend"):
        listed = blocks(links.attrs(service), "backend")
        raw = links.graph.resources[service].attributes["backend"].value
        written = raw if isinstance(raw, list) else [raw]
        if len(listed) > 1 and len(written) == len(listed):
            listed = [
                b
                for b, w in zip(listed, written, strict=True)
                if isinstance(w, Mapping) and mentions(w.get("group"), address)
            ] or listed[:1]
        if not listed:
            continue
        backend = listed[0]
        scale = number(backend.get("capacity_scaler"))
        scale = 1.0 if scale is None else scale
        mode = text(backend.get("balancing_mode")) or "UTILIZATION"
        rate = number(backend.get("max_rate_per_instance"))
        if mode == "UTILIZATION" and rate is None:
            most = number(backend.get("max_utilization"))
            full = (most if most is not None else value_of("mig.max_utilization")) * scale * 100
            facts = (*base.facts, "mig.max_utilization") if most is None else base.facts
            return replace(
                base,
                metric="balancer_use",
                target=target * 100,
                rated_cpu=full,
                measures=what,
                facts=facts,
            )
        if rate is None:
            return f"{service} gives its machines no rate each ({mode}, max_rate_per_instance)"
        return replace(
            base, metric="balancer_use", target=target * 100, rated=rate * scale, measures=what
        )
    return "no backend service in the code sends requests to the group"


def _schedules(policy: object, source: str) -> Iterator[Plan | Unread]:
    for entry in blocks(policy, "scaling_schedules"):
        if entry.get("disabled") is True:
            continue
        name = text(entry.get("name")) or ""
        cron, least = text(entry.get("schedule")), number(entry.get("min_required_replicas"))
        lasts = number(entry.get("duration_sec"))
        if cron is None or least is None or lasts is None:
            why = "its time, length or number of machines is not known"
            yield Unread(f"the schedule {name}".strip(), why, source)
            continue
        zone = text(entry.get("time_zone")) or "UTC"
        yield Plan(cron=cron, timezone=zone, min=least, lasts=lasts, source=source, label=name)


def _signals(
    base: Scaling, policy: object, address: str, links: Links, unread: list[Unread]
) -> list[Scaling]:
    source = base.source
    rules: list[Scaling] = []
    cpu = blocks(policy, "cpu_utilization")
    share = number(cpu[0].get("target")) if cpu else None
    if cpu:
        rule = replace(base, target=(share if share is not None else 0.6) * 100)
        if cpu[0].get("predictive_method") == "OPTIMIZE_AVAILABILITY":
            rule = replace(rule, forecast=Forecast(base.warm_up))
        rules.append(rule)
    for block in blocks(policy, "load_balancing_utilization"):
        target = number(block.get("target"))
        found: Scaling | str = (
            _balancer(base, address, target, links)
            if target is not None
            else "its target is not known"
        )
        if isinstance(found, str):
            unread.append(Unread("scaling on the use of the load balancer", found, source))
        else:
            rules.append(found)
    for metric in blocks(policy, "metric"):
        found = _custom(base, metric)
        if isinstance(found, str):
            unread.append(Unread("scaling on a metric of Cloud Monitoring", found, source))
        else:
            rules.append(found)
    return rules


def managed_instance_group(address: str, links: Links) -> Scaling | None:
    """Return how the autoscaler of a managed instance group changes its size."""
    names = (text(links.attrs(address).get("name")),)
    for kind in _SCALERS:
        for scaler in by_reference_or_name(address, links, kind, "target", names):
            policy = at(links.attrs(scaler), "autoscaling_policy")
            range_ = bounds(at(policy, "min_replicas"), at(policy, "max_replicas"))
            mode = text(at(policy, "mode")) or "ON"
            if range_ is None or mode == "OFF":
                continue
            low, high = range_
            initial = number(at(policy, "cooldown_period"))
            base = replace(mig_defaults(low, high), source=scaler)
            if initial is not None:
                base = replace(base, warm_up=initial)
            if mode in _ONLY_OUT:
                base = replace(base, in_select="off", points_in=NEVER)
            control = at(policy, "scale_in_control")
            window = number(at(control, "time_window_sec"))
            fixed = number(at(control, "max_scaled_in_replicas", "fixed"))
            percent = number(at(control, "max_scaled_in_replicas", "percent"))
            if window and (fixed is not None or percent is not None):
                limit = Limit(window, count=fixed or 0.0, share=(percent or 0.0) / 100)
                base = replace(base, in_limits=(limit,))
            unread: list[Unread] = []
            plans: list[Plan] = []
            for found in _schedules(policy, scaler):
                if isinstance(found, Plan):
                    plans.append(replace(found, min=min(found.min or 0.0, high)))
                else:
                    unread.append(found)
            rules = _signals(base, policy, address, links, unread)
            if not rules and not plans and not unread:
                # Google follows the CPU at 60% when a policy names no signal.
                rules = [replace(base, target=60.0)]
            return joined(base, rules, plans, unread)
    return None
