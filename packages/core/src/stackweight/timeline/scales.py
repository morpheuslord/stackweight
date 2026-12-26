"""How a part of the system scales, for people: what is shown on a map before and while it does.

:class:`Scales` says it at rest: how many there are, the fewest and the most, and what makes the
number change. :class:`ScaleTrack` is one part through a played load: how many are ready, starting,
leaving or without a place at each moment, and every change with its reason and its cost.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.pricing.money import Amount
from stackweight.timeline.infra import NODE_POOL, Group
from stackweight.timeline.scaling import Forecast, Plan, Scaling, Step, StepIn

__all__ = [
    "PHASE",
    "PREPARED",
    "Phase",
    "ScaleEvent",
    "ScaleReason",
    "ScaleTrack",
    "Scales",
    "Trigger",
    "amount",
    "figure",
    "kept_key",
    "named",
    "one_of",
    "triggers_of",
    "unit_of",
]

type ScaleReason = Literal[
    "rule", "plan", "forecast", "work", "idle", "room", "load", "interrupt", "failure", "back"
]
"""Why a count changed: a rule on a metric, the clock, a forecast, the first work after none, no
work for a while, pods that need a node, a platform that follows the load by itself, a provider
that takes spot instances back, something that failed, and its return."""

type Phase = tuple[float, float, float | None, float, float, float, float, float, float]
"""From one moment on, until the next: see :data:`PHASE`."""

PHASE: Final = (
    "at_s", "low", "high", "ready", "starting", "draining", "waiting", "warm", "failed",
)  # fmt: skip
"""What the figures of a :data:`Phase` are, in their order."""

_METRICS: Final[dict[str, tuple[str, str]]] = {
    "cpu": ("CPU", "%"),
    "prepared": ("prepared environments in use", "%"),
    "use": ("the fullest limit", "%"),
    "throughput": ("throughput in use", "%"),
    "memory": ("memory", "%"),
    "places": ("requests in progress", "%"),
    "balancer_use": ("use at the balancer", "%"),
    "requests": ("requests", " a second each"),
    "concurrency": ("requests at once", " each"),
    "waiting": ("requests waiting", " each"),
    "queue": ("messages waiting", " each"),
    "backlog": ("messages waiting or in work", " each"),
    "connections": ("database connections", " each"),
    "network_in": ("traffic in", " bytes a second each"),
    "network_out": ("traffic out", " bytes a second each"),
    "disk_io": ("disk operations", " a second each"),
    "disk_bytes": ("disk traffic", " bytes a second each"),
    "response_time": ("response time", " ms"),
    "response_time_p95": ("response time, 95 of 100", " ms"),
    "response_time_p99": ("response time, 99 of 100", " ms"),
    "queue_age": ("oldest message", " s old"),
}
_UNITS: Final[dict[str, str]] = {
    "function": "environments",
    "container": "instances",
    "acu": "ACUs",
    "on_demand": "units",
}
_UNIT_OF: Final[dict[str, str]] = {
    "aws_ecs_service": "tasks",
    "aws_elasticache_replication_group": "shards",
    "azurerm_api_management": "gateway units",
    "azurerm_container_app": "replicas",
    "azurerm_eventhub_namespace": "throughput units",
    "azurerm_mssql_database": "vCores",
    "azurerm_servicebus_namespace": "messaging units",
    "google_alloydb_instance": "nodes",
    "google_bigtable_instance": "nodes",
    "google_spanner_instance": "nodes",
    "google_sql_database_instance": "nodes",
    "kubernetes_scaled_job": "Jobs",
}
"""The word for one of them, for types whose instances have a name of their own."""
_NODE_TYPES: Final = frozenset(
    {
        NODE_POOL,
        "aws_eks_node_group",
        "azurerm_kubernetes_cluster_node_pool",
        "google_container_node_pool",
    }
)
_DAYS: Final[dict[str, str]] = {
    "*": "every day",
    "1-5": "on weekdays",
    "mon-fri": "on weekdays",
    "0,6": "on weekends",
    "6,0": "on weekends",
    "sat,sun": "on weekends",
}
PREPARED: Final = "prepared environments"
"""What a function keeps ready before requests come."""
_ODD: Final = {"nodes": "node", "pods": "pod", "tasks": "task", "replicas": "replica"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Trigger(_Model):
    """One thing that changes the count.

    Attributes:
        kind: ``rule`` (a metric), ``plan`` (the clock), ``forecast``, ``room`` (pods without a
            node) or ``load`` (the platform follows the load by itself).
        text: What it is, in a few words: ``CPU over 60%``.
        metric: The metric of a rule.
        target: The figure it is kept at, or the first step above which instances are added.
        source: The resource it comes from.
    """

    kind: ScaleReason
    text: str
    metric: str | None = None
    target: float | None = None
    source: str | None = None


class Scales(_Model):
    """How one part scales, at rest.

    Attributes:
        address: The resource, or the group it stands for.
        members: The resources, when there are several.
        unit: What is counted: ``instances``, ``pods``, ``nodes``, ``tasks`` or another word.
        by: What changes the count, such as ``target tracking`` or ``Karpenter``.
        now: How many there are at the average load, where that is known.
        low: The fewest.
        high: The most; None when nothing limits it.
        triggers: What makes the count change.
        warm: Instances kept prepared beside the running ones.
        spot: The share that the provider may take back.
        to_zero: Whether it goes to none when there is nothing to do.
        runs_on: The node pools its pods run on.
        usd_per_month: What one of them costs a month, where each has its own price.
        unread: What else changes it and can't be followed, each with the reason.
    """

    address: str
    members: list[str] = []
    unit: str = "instances"
    by: str
    now: float | None = None
    low: float
    high: float | None = None
    triggers: list[Trigger] = []
    warm: float = 0.0
    spot: float = 0.0
    to_zero: bool = False
    runs_on: list[str] = []
    usd_per_month: Amount | None = None
    unread: list[str] = []


class ScaleEvent(_Model):
    """One change of a count, or something that took instances away.

    Attributes:
        at_s: When it is decided.
        before: The count wanted before.
        after: The count wanted after.
        reason: What made it change.
        text: The reason in words: ``CPU 84% over 60%``.
        metric: The metric of a rule.
        value: What it read.
        target: What it is compared with.
        done_s: When the last new instance serves, or the last leaving one is gone; None when the
            load ends before that.
        at_most: Whether the count is now the most it may be.
        usd_per_hour: What the change adds to the cost of an hour; negative for a saving, None
            where one of them has no price of its own.
    """

    at_s: float
    before: float
    after: float
    reason: ScaleReason
    text: str
    metric: str | None = None
    value: float | None = None
    target: float | None = None
    done_s: float | None = None
    at_most: bool = False
    usd_per_hour: Amount | None = None


class ScaleTrack(_Model):
    """One part that scales, through a played load.

    Attributes:
        address: The resource, or the group it stands for.
        members: The resources, when there are several.
        unit: What is counted.
        by: What changes the count.
        phases: How many there are from one moment on, a row per change: the time in seconds, the
            fewest and the most (None without a limit), and the counts that are ready, starting,
            draining (finishing their requests), waiting for a place, prepared in a warm pool, and
            there but not working.
        events: The changes, in time order.
        usd_per_hour: What one of them costs an hour, where each has its own price.
    """

    address: str
    members: list[str] = []
    unit: str = "instances"
    by: str
    phases: list[Phase] = []
    events: list[ScaleEvent] = []
    usd_per_hour: Amount | None = None


def unit_of(group: Group) -> str:
    """Return the word for what a group has several of."""
    if group.type in _NODE_TYPES:
        return "nodes"
    if group.type in _UNIT_OF:
        return _UNIT_OF[group.type]
    if group.type in WORKLOAD_TYPES:
        return "pods"
    return _UNITS[group.elastic.kind] if group.elastic is not None else "instances"


def one_of(unit: str) -> str:
    """Return the word for one of them."""
    return _ODD.get(unit, unit.removesuffix("s"))


def kept_key(address: str) -> str:
    """Return the name under which the price of a prepared environment of a function is kept."""
    return f"{address} ({PREPARED})"


def figure(value: float) -> str:
    """Write a count or a reading with as many digits as say something."""
    if abs(value) >= 20 or abs(value - round(value)) < 0.005:
        return f"{value:,.0f}"
    return f"{value:.1f}" if abs(value) >= 10 else f"{value:.2g}"


def named(metric: str) -> str:
    """Return a metric in words."""
    return _METRICS.get(metric, (metric.replace("_", " "), ""))[0]


def amount(metric: str, value: float) -> str:
    """Write a reading of a metric with its unit: ``84%``."""
    unit = _METRICS.get(metric, ("", ""))[1]
    shown = f"{value / 1e6:,.1f} million" if unit.startswith(" bytes") and value >= 1e6 else ""
    return f"{shown or figure(value)}{unit}"


def _rule_words(rule: Scaling, metric: str) -> tuple[str, float | None]:
    name = named(metric)
    if rule.target is not None:
        return f"{name} over {amount(metric, rule.target)}", rule.target
    first = next((s for s in rule.steps if s.above != float("inf")), None)
    if first is None:
        return f"{name} under {amount(metric, rule.under)}", None
    return f"{name} from {amount(metric, first.above)}", first.above


def _when(plan: Plan) -> str:
    """Return when a plan starts: ``every day at 07:00 UTC``, or as the code writes it."""
    zone = f" {plan.timezone}"
    if not plan.cron:
        return f"at {plan.once.replace('T', ' ')}{zone}" if plan.once else "by the clock"
    parts = plan.cron.split()
    days = _DAYS.get(parts[4].lower()) if len(parts) == 5 else None
    if days is None or parts[2:4] != ["*", "*"] or not (parts[0] + parts[1]).isdecimal():
        return f"by the clock ({plan.cron}{zone})"
    return f"{days} at {int(parts[1]):02d}:{int(parts[0]):02d}{zone}"


def _plan_words(plan: Plan, group: Scaling) -> str:
    """Say what a plan does; bounds that are the group's own say nothing new."""
    bounds = [
        f"{word} {figure(value)}"
        for word, value, own in (
            ("at least", plan.min, group.min),
            ("at most", plan.max, group.max),
            ("sets", plan.count, None),
        )
        if value is not None and value != own
    ]
    return f"{_when(plan)}: {', '.join(bounds)}" if bounds else _when(plan)


def _forecast_words(forecast: Forecast) -> str:
    return f"ahead of the expected load, {round(forecast.ahead / 60)} min before"


def triggers_of(rule: Scaling, metric: str | None = None) -> list[Trigger]:
    """Return what makes a group's count change, its own rule first.

    Args:
        rule: The group's scaling.
        metric: What its rules follow, for a part whose metric has another name than a group's.
    """
    out: list[Trigger] = []
    if rule.at_once:
        return [Trigger(kind="load", text="follows the load by itself", source=rule.source)]
    if rule.jobs is not None:
        each = rule.target or 1.0
        text = f"a Job for {'each message' if each <= 1 else f'{figure(each)} messages'}"
        return [Trigger(kind="rule", text=text, metric="queue", target=each, source=rule.source)]
    for one in rule.rules if rule.combine == "most" else (rule,):
        if one.target is not None or one.steps:
            called = metric or one.metric
            text, target = _rule_words(one, called)
            out.append(
                Trigger(kind="rule", text=text, metric=called, target=target, source=one.source)
            )
        if one.forecast is not None:
            text = _forecast_words(one.forecast)
            out.append(Trigger(kind="forecast", text=text, source=one.source))
    out += [Trigger(kind="plan", text=_plan_words(p, rule), source=p.source) for p in rule.plans]
    if rule.idle is not None:
        out.append(Trigger(kind="idle", text="to none without work", source=rule.source))
    return list({t.text: t for t in reversed(out)}.values())[::-1]  # two may follow one figure


def step_reached(rule: Scaling, value: float, *, adds: bool) -> float | None:
    """Return the figure a reading passed: the target, or the step that counts for it."""
    if rule.target is not None:
        return rule.target
    if adds:
        passed: list[Step] = [s for s in rule.steps if s.above <= value + 1e-9]
        return passed[-1].above if passed else None
    under: list[StepIn] = [s for s in rule.in_steps if value < s.under + 1e-9]
    return under[0].under if under else (rule.under or None)
