"""How Azure scales: autoscale settings and Container Apps.

An autoscale setting adds instances when any of its rules says so and removes some only when all
agree. The rules on one metric become one rule here, those to add as steps and those to remove
as steps back. A profile with a recurrence or a date changes the bounds by the clock.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from stackweight.kubernetes.metrics import follows
from stackweight.kubernetes.quantities import gibibytes
from stackweight.kubernetes.scalers import trigger_metric
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.parts import NO_STEP, blocks, bounds, iso_seconds, joined
from stackweight.timeline.readers.zones import iana_zone
from stackweight.timeline.scaling import NEVER, Forecast, Idle, Plan, Scaling, Step, StepIn, Unread
from stackweight.timeline.schema import ScalingMetric

__all__ = ["AZURE_FACTS", "autoscale_setting", "container_app"]

AZURE_FACTS: Final = (
    "azure.autoscale_run_s",
    "azure.autoscale_window_s",
    "azure.cooldown_s",
    "azure.metric_delay_s",
)
_DAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True, slots=True)
class _Known:
    """A metric of Azure Monitor in the load's units.

    ``summed`` metrics count what happened in their minute, so a total or an average of them is
    per minute; the others are levels.
    """

    metric: ScalingMetric
    factor: float = 1.0
    summed: bool = False
    group: bool = False


_METRICS: Final[Mapping[str, _Known]] = {
    "Percentage CPU": _Known("cpu"),
    "CpuPercentage": _Known("cpu"),
    "MemoryPercentage": _Known("memory"),
    "HttpQueueLength": _Known("waiting"),
    "Network In Total": _Known("network_in", summed=True),
    "Network Out Total": _Known("network_out", summed=True),
    "BytesReceived": _Known("network_in", summed=True),
    "BytesSent": _Known("network_out", summed=True),
    "AvgRequestCountPerHealthyHost": _Known("requests", 1 / 60),
    "ActiveMessages": _Known("queue", group=True),
    "ActiveMessageCount": _Known("queue", group=True),
    "ApproximateMessageCount": _Known("queue", group=True),
    "QueueMessageCount": _Known("queue", group=True),
    # What a unit of the service has left, whatever the service calls it.
    "Capacity": _Known("use"),
    "CpuPercent_Gateway": _Known("use"),
    "NamespaceCpuUsage": _Known("use"),
    "ConnectionQuotaUtilization": _Known("use"),
}


@dataclass(frozen=True, slots=True)
class _Rule:
    """One rule of a profile, read."""

    out: bool
    metric: ScalingMetric
    group: bool
    limit: float
    window: float
    cooldown: float
    add: float = 0.0
    percent: float = 0.0
    to: float | None = None


def _rule(raw: Mapping[str, Any]) -> _Rule | str:
    trigger, action = at(raw, "metric_trigger"), at(raw, "scale_action")
    name = text(at(trigger, "metric_name"))
    limit = number(at(trigger, "threshold"))
    if name is None or limit is None:
        return "its metric or its threshold is not known"
    known = _METRICS.get(name)
    if known is None:
        return f"the metric {name} is not one that the load gives"
    if blocks(trigger, "dimensions"):
        return f"it looks at a part of {name} only"
    factor = known.factor
    grain = iso_seconds(at(trigger, "time_grain")) or 60.0
    if known.summed:
        factor /= grain
    over = (
        str(at(trigger, "statistic") or "Average"),
        str(at(trigger, "time_aggregation") or "Average"),
    )
    group = known.group
    if known.summed and over[0] == "Sum":
        group = True
    elif not known.group and over[0] not in ("Average", "Sum"):
        return f"it goes by the {over[0].lower()} of the instances and not by their average"
    if over[1] == "Total":
        if not known.summed:
            return f"it adds up {name} over its window"
        factor /= max((iso_seconds(at(trigger, "time_window")) or grain) / grain, 1.0)
    elif over[1] not in ("Average", "Last"):
        return f"it goes by the {over[1].lower()} of its window and not by the average"
    if at(trigger, "divide_by_instance_count") is True:
        group = False
    direction = text(at(action, "direction"))
    compares = text(at(trigger, "operator")) or (
        "GreaterThan" if direction == "Increase" else "LessThan"
    )
    if direction not in ("Increase", "Decrease") or not compares.startswith(
        "Greater" if direction == "Increase" else "Less"
    ):
        return f"it is a rule to {str(direction).lower()} when {name} is {compares}"
    amount = number(at(action, "value"))
    amount = 1.0 if amount is None else amount
    kind = text(at(action, "type")) or "ChangeCount"
    if kind == "ServiceAllowedNextValue":
        # Service Bus goes from 1 to 2, 4, 8 and 16 messaging units, and back the same way.
        # Others go to the next number they may have: see _by_one.
        kind, amount = "PercentChangeCount", 100.0 if direction == "Increase" else 50.0
    if kind not in ("ChangeCount", "PercentChangeCount", "ExactCount"):
        return f"its kind of change ({kind}) can't be followed"
    return _Rule(
        out=direction == "Increase",
        metric=known.metric,
        group=group,
        limit=limit * factor,
        window=iso_seconds(at(trigger, "time_window")) or value_of("azure.autoscale_window_s"),
        cooldown=iso_seconds(at(action, "cooldown")) or value_of("azure.cooldown_s"),
        add=amount if kind == "ChangeCount" else 0.0,
        percent=amount if kind == "PercentChangeCount" else 0.0,
        to=amount if kind == "ExactCount" else None,
    )


def _one(base: Scaling, adds: Sequence[_Rule], removes: Sequence[_Rule]) -> Scaling:
    """Return one rule from those on a metric that share a window and a cooldown."""
    any_ = (*adds, *removes)[0]
    into = tuple(
        sorted((StepIn(r.limit, r.add, r.percent, r.to) for r in removes), key=lambda s: s.under)
    )
    steps = tuple(
        sorted((Step(r.limit, r.add, r.percent, r.to) for r in adds), key=lambda s: s.above)
    )
    found = replace(
        base,
        metric=any_.metric,
        whole_group=any_.group,
        steps=steps or NO_STEP,
        in_steps=into,
        under=max((s.under for s in into), default=0.0),
        remove=max((s.remove for s in into), default=0.0) or 1.0,
        points_in=NEVER,
        cooldown_in=value_of("azure.cooldown_s"),
    )
    if adds:
        found = replace(
            found,
            average_out=adds[0].window,
            cooldown_out=adds[0].cooldown,
        )
    if removes:
        # All rules to remove have to agree, so the slowest decides.
        found = replace(
            found,
            points_in=1,
            average_in=max(r.window for r in removes),
            cooldown_in=max(r.cooldown for r in removes),
        )
    return found


def _rules(
    base: Scaling, profile: Mapping[str, Any], unread: list[Unread], source: str
) -> list[Scaling]:
    read: list[_Rule] = []
    for raw in blocks(profile, "rule"):
        found = _rule(raw)
        if isinstance(found, str):
            unread.append(Unread("a rule of the autoscale setting", found, source))
        else:
            read.append(found)
    adds: dict[tuple[str, bool, float, float], list[_Rule]] = {}
    for rule in read:
        if rule.out:
            key = (rule.metric, rule.group, rule.window, rule.cooldown)
            adds.setdefault(key, []).append(rule)
    removes: dict[tuple[str, bool], list[_Rule]] = {}
    for rule in read:
        if not rule.out:
            removes.setdefault((rule.metric, rule.group), []).append(rule)
    out = [_one(base, some, removes.pop(key[:2], [])) for key, some in adds.items()]
    return [*out, *(_one(base, [], some) for some in removes.values())]


def _bounds(profile: Mapping[str, Any]) -> tuple[float, float] | None:
    return bounds(at(profile, "capacity", "minimum"), at(profile, "capacity", "maximum"))


def _starts(entry: Mapping[str, Any]) -> tuple[str, str] | str:
    """Return the cron fields and the zone of a recurrence, or why there are none."""
    zone = iana_zone(text(entry.get("timezone")))
    if zone is None:
        return f"the time zone {entry.get('timezone')!r} is not known"
    days = entry.get("days")
    names = [str(d).lower() for d in days] if isinstance(days, list) else []
    hours, minutes = entry.get("hours"), entry.get("minutes")
    hour = number(hours[0]) if isinstance(hours, list) and hours else 0.0
    minute = number(minutes[0]) if isinstance(minutes, list) and minutes else 0.0
    if hour is None or minute is None or any(n not in _DAYS for n in names):
        return "its days or its time are not known"
    # Cron counts Sunday as 0.
    fields = sorted((_DAYS.index(n) + 1) % 7 for n in names)
    on = "*" if len(set(fields)) in (0, 7) else ",".join(map(str, fields))
    return f"{minute:g} {hour:g} * * {on}", zone


def _planned(profile: Mapping[str, Any], source: str) -> Plan | Unread | None:
    """Return when a profile holds; None for the default one."""
    recurs, dated = blocks(profile, "recurrence"), blocks(profile, "fixed_date")
    if not recurs and not dated:
        return None
    label = text(profile.get("name")) or ""
    what = f"the profile {label}".strip()
    range_ = _bounds(profile)
    if range_ is None:
        return Unread(what, "its fewest or its most instances are not known", source)
    if recurs:
        when = _starts(recurs[0])
        if isinstance(when, str):
            return Unread(what, when, source)
        # It holds until the next profile starts, as Azure does it.
        return Plan(cron=when[0], timezone=when[1], min=range_[0], max=range_[1],
                    source=source, label=label)  # fmt: skip
    zone = iana_zone(text(dated[0].get("timezone")))
    start, end = text(dated[0].get("start")), text(dated[0].get("end"))
    if zone is None or start is None or end is None:
        return Unread(what, "its dates or its time zone are not known", source)
    return Plan(once=start, until=end, timezone=zone, min=range_[0], max=range_[1],
                source=source, label=label)  # fmt: skip


_ONE_BY_ONE: Final = frozenset({"azurerm_signalr_service", "azurerm_web_pubsub"})
"""Services whose next allowed number of units is one more."""


def _by_one(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Return a profile whose steps to the next allowed number are steps of one."""
    rules = []
    for rule in blocks(profile, "rule"):
        action = next(iter(blocks(rule, "scale_action")), {})
        if action.get("type") == "ServiceAllowedNextValue":
            action = {**action, "type": "ChangeCount", "value": 1}
        rules.append({**rule, "scale_action": [action]})
    return {**profile, "rule": rules}


def autoscale_setting(address: str, links: Links) -> Scaling | None:
    """Return how an autoscale setting scales a scale set or an App Service plan."""
    kind = "azurerm_monitor_autoscale_setting"
    for setting in links.users_of(address, kind, attribute="target_resource_id"):
        own = links.attrs(setting)
        profiles = blocks(own, "profile")
        if links.graph.resources[address].type in _ONE_BY_ONE:
            profiles = [_by_one(p) for p in profiles]
        if own.get("enabled") is False or not profiles:
            continue
        planned = [(p, _planned(p, setting)) for p in profiles]
        main = next((p for p, plan in planned if plan is None), profiles[0])
        range_ = _bounds(main)
        if range_ is None:
            continue
        unread: list[Unread] = []
        plans: list[Plan] = []
        for profile, plan in planned:
            if isinstance(plan, Plan):
                plans.append(plan if profile is main else _with_rules(plan, profile, main, unread))
            elif plan is not None:
                unread.append(plan)
        base = _base(*range_, setting)
        rules = _rules(base, main, unread, setting)
        if at(own, "predictive", "scale_mode") == "Enabled":
            rules = _foreseen(rules, at(own, "predictive", "look_ahead_time"), setting, unread)
        if range_[1] > range_[0] or plans:
            return joined(base, rules, plans, unread)
    return None


def _foreseen(
    rules: list[Scaling], ahead: object, source: str, unread: list[Unread]
) -> list[Scaling]:
    """Start instances ahead of the CPU load of the days before, the only one Azure predicts."""
    if not any(r.metric == "cpu" and r.steps != NO_STEP for r in rules):
        why = "it predicts the CPU, and no rule adds instances on that"
        unread.append(Unread("predictive autoscale", why, source))
        return rules
    # Without a time of its own it starts them when the load is due.
    forecast = Forecast(iso_seconds(ahead) or 0.0)
    return [
        replace(r, forecast=forecast) if r.metric == "cpu" and r.steps != NO_STEP else r
        for r in rules
    ]


def _with_rules(
    plan: Plan, profile: Mapping[str, Any], main: Mapping[str, Any], unread: list[Unread]
) -> Plan:
    """Give a profile's plan its own rules, where they are not those of the default profile."""
    if _asks(profile) == _asks(main) or plan.min is None or plan.max is None:
        return plan
    source = plan.source or ""
    base = _base(plan.min, plan.max, source)
    rules = _rules(base, profile, unread, source)
    # A profile without rules only keeps its bounds: nothing scales while it holds.
    own = joined(base, rules) or replace(base, facts=())
    return replace(plan, rules=own)


def _base(low: float, high: float, source: str) -> Scaling:
    return Scaling(
        name="autoscale setting",
        min=low,
        max=high,
        period=value_of("azure.autoscale_run_s"),
        delay=value_of("azure.metric_delay_s") + value_of("azure.autoscale_run_s") / 2,
        cooldown_all=True,
        steady=True,
        facts=AZURE_FACTS,
        source=source,
    )


def _asks(profile: Mapping[str, Any]) -> list[_Rule | str]:
    return [_rule(r) for r in blocks(profile, "rule")]


# Container Apps -----------------------------------------------------------------------------------


_OWN_KINDS: Final[Mapping[str, tuple[str, str]]] = {
    "http": ("requests", "concurrentRequests"),
    "tcp": ("concurrency", "concurrentConnections"),
}


def _at_once(rule: Mapping[str, Any]) -> float:
    each = number(rule.get("concurrent_requests"))
    return each if each is not None else value_of("containerapps.requests")


def _triggers(template: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Yield the scale rules of a container app as KEDA's metrics.

    A template of Azure lists them under one name; Terraform has a block for each kind.
    """
    listed = blocks(template, "scale_rule")
    for rule in [
        *blocks(template, "http_scale_rule"),
        *(b for r in listed for b in blocks(r, "http")),
    ]:
        # Microsoft divides the requests of the last 15 seconds by 15: a rate, whatever its name.
        yield {"kind": "requests", "name": "http", "value": _at_once(rule)}
    for rule in [
        *blocks(template, "tcp_scale_rule"),
        *(b for r in listed for b in blocks(r, "tcp")),
    ]:
        yield {"kind": "concurrency", "name": "tcp", "value": _at_once(rule)}
    queues = (b for r in listed for b in blocks(r, "azure_queue"))
    for rule in [*blocks(template, "azure_queue_scale_rule"), *queues]:
        # It is KEDA's azure-queue scaler, which counts messages in work too unless told otherwise.
        asked = {"queueLength": rule.get("queue_length"), "queueName": rule.get("queue_name")}
        yield trigger_metric("azure-queue", asked)
    custom = (r for r in listed if "custom_rule_type" in r)
    for rule in [*blocks(template, "custom_scale_rule"), *custom]:
        given = rule.get("metadata")
        details = given if isinstance(given, Mapping) else {}
        kind = text(rule.get("custom_rule_type")) or "custom"
        if kind in _OWN_KINDS:  # the platform's own rules, written as custom ones
            name, key = _OWN_KINDS[kind]
            yield {"kind": name, "name": kind, "value": _at_once({"concurrent_requests":
                                                                 details.get(key)})}  # fmt: skip
        else:
            yield trigger_metric(kind, details)


def container_app(address: str, links: Links) -> Scaling | None:
    """Return how a container app scales; without a rule it follows its HTTP requests."""
    template = next(iter(blocks(links.attrs(address), "template")), {})
    low, high = number(template.get("min_replicas")), number(template.get("max_replicas"))
    low = 0.0 if low is None else low
    high = value_of("containerapps.max_replicas") if high is None else high
    if bounds(low, high) is None:
        return None
    cooldown = number(template.get("cooldown_period_in_seconds"))
    wait = cooldown if cooldown is not None else value_of("keda.cooldown_s")
    interval = number(template.get("polling_interval_in_seconds"))
    poll = interval if interval is not None else value_of("keda.poll_s")
    facts = (
        "hpa.period_s",
        "hpa.scale_down_window_s",
        "hpa.scale_up_pods",
        "hpa.scale_up_percent",
        "containerapps.max_replicas",
        "containerapps.requests",
        "keda.poll_s",
        "keda.cooldown_s",
    )
    base = Scaling(
        name="Container Apps scale rules",
        min=max(low, 1.0),
        max=high,
        period=value_of("hpa.period_s"),
        tolerance=value_of("hpa.tolerance"),
        window_in=value_of("hpa.scale_down_window_s"),
        burst_out=(value_of("hpa.scale_up_pods"), value_of("hpa.scale_up_percent") / 100),
        facts=facts,
        source=address,
        idle=Idle(wait, 0.0, poll, holds=True) if low <= 0 else None,
    )
    cores = [number(at(c, "cpu")) or 0.0 for c in blocks(template, "container")]
    needs = {"pod_cpu_request": sum(cores), "pod_memory_request_gib": _memory(template)}
    metrics = list(_triggers(template)) or [
        {"kind": "requests", "name": "http", "value": value_of("containerapps.requests")}
    ]
    rules: list[Scaling] = []
    plans: list[Plan] = []
    unread: list[Unread] = []
    for metric in metrics:
        if metric.get("kind") == "cron":
            start, end = text(metric.get("start")), text(metric.get("end"))
            count = number(metric.get("value"))
            if start and end and count is not None:
                zone = text(metric.get("timezone")) or "UTC"
                plans.append(Plan(cron=start, until=end, timezone=zone, min=min(count, high),
                                  source=address, label="cron rule"))  # fmt: skip
            else:
                unread.append(Unread("a cron rule", "its hours are not known", address))
            continue
        found = follows(metric, needs)
        if isinstance(found, str):
            unread.append(Unread("a scale rule", found, address))
            continue
        rules.append(
            replace(
                base,
                metric=found.metric,
                target=found.target,
                whole_group=found.group,
                measures=str(metric.get("name")),
            )
        )
    if high <= base.min and base.idle is None:
        return None
    return joined(base, rules, plans, unread)


def _memory(template: Mapping[str, Any]) -> float:
    return sum(gibibytes(at(c, "memory")) or 0.0 for c in blocks(template, "container"))
