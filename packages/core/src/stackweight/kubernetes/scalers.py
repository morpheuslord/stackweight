"""Read the objects that change how many pods a workload runs, or how large they are.

A HorizontalPodAutoscaler, KEDA's ScaledObject and HTTPScaledObject and a
VerticalPodAutoscaler become plain attributes in fixed units. :mod:`.bind` copies them to the
workload they name, and :mod:`stackweight.timeline.readers.kubernetes` makes rules of them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from stackweight.kubernetes.pods import Facts, mapping, mappings
from stackweight.kubernetes.quantities import cores, gibibytes, parse_quantity
from stackweight.models.values import JSONValue, Unknown

__all__ = [
    "TOTAL",
    "autoscaler",
    "http_scaled_object",
    "scaled_object",
    "trigger_metric",
    "vertical_autoscaler",
]

_DEFAULT_CPU: Final = 80.0
_MAX_TRIGGERS: Final = 100

TOTAL: Final = "total"
"""``of`` of a metric whose target is for all pods together: the HPA's ``Value``."""


def _count(value: object, default: int) -> int | Unknown:
    if value is None:
        return default
    if isinstance(value, Unknown):
        return value
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return Unknown.of(f"{value!r} is not a number of pods"[:200])
    return int(value)


def _metric(
    kind: str, value: float | None, name: str | None = None, *, total: bool = False
) -> dict[str, JSONValue]:
    out: dict[str, JSONValue] = {"kind": kind}
    if value is not None:
        out["value"] = value
    if name is not None:
        out["name"] = name
    if total:
        out["of"] = TOTAL
    return out


def _resource_metric(source: Mapping[str, Any]) -> dict[str, JSONValue]:
    """Read ``{name: cpu, target: {type: Utilization, averageUtilization: 70}}``."""
    name = str(source.get("name") or "resource")
    target = mapping(source.get("target"))
    percent = target.get("averageUtilization", source.get("targetAverageUtilization"))
    if percent is not None:
        out = _metric(f"{name}_utilization", parse_quantity(percent))
    else:
        average = target.get("averageValue", source.get("targetAverageValue"))
        amount = cores(average) if name == "cpu" else gibibytes(average)
        out = _metric(f"{name}_average", amount)
    if isinstance(source.get("container"), str):
        out["container"] = source["container"]
    return out


def _outside_metric(kind: str, source: Mapping[str, Any]) -> dict[str, JSONValue]:
    """Read a Pods, Object or External metric, whose target is an average or a total."""
    named = mapping(source.get("metric"))
    name = named.get("name") or source.get("metricName")
    aim = mapping(source.get("target"))
    average = aim.get("averageValue", source.get("targetAverageValue"))
    total = aim.get("value", source.get("targetValue"))
    value = average if average is not None else total
    out = _metric(
        kind.lower(),
        parse_quantity(value),
        str(name) if name else None,
        total=average is None and total is not None,
    )
    labels = mapping(mapping(named.get("selector")).get("matchLabels"))
    about = ", ".join(f"{k}={v}" for k, v in sorted(labels.items()) if isinstance(v, str))
    if about:
        out["about"] = about[:200]
    return out


def _behavior(given: object) -> dict[str, JSONValue]:
    """Return what an HPA's ``behavior`` sets, with the names of its own fields in snake case."""
    out: dict[str, JSONValue] = {}
    for side, key in (("up", "scaleUp"), ("down", "scaleDown")):
        rules = mapping(mapping(given).get(key))
        if not rules:
            continue
        found: dict[str, JSONValue] = {}
        window = parse_quantity(rules.get("stabilizationWindowSeconds"))
        if window is not None:
            found["window"] = window
        if isinstance(rules.get("selectPolicy"), str):
            found["select"] = rules["selectPolicy"]
        tolerance = parse_quantity(rules.get("tolerance"))
        if tolerance is not None:
            found["tolerance"] = tolerance
        policies: list[JSONValue] = []
        for policy in mappings(rules.get("policies")):
            value, seconds = parse_quantity(policy.get("value")), policy.get("periodSeconds")
            every = parse_quantity(seconds)
            if value is not None and every is not None:
                policies.append({"type": str(policy.get("type")), "value": value, "every": every})
        if policies:
            found["policies"] = policies
        if found:
            out[side] = found
    return out


def _target(spec: Mapping[str, Any], key: str = "scaleTargetRef") -> Facts:
    target = mapping(spec.get(key))
    return {
        "target": str(target.get("name") or ""),
        "target_kind": str(target.get("kind") or "Deployment"),
    }


def autoscaler(data: Mapping[str, Any]) -> Facts:
    """Describe a HorizontalPodAutoscaler of any version of its API."""
    spec = mapping(data.get("spec"))
    metrics: list[JSONValue] = []
    percent = spec.get("targetCPUUtilizationPercentage", spec.get("targetCpuUtilizationPercentage"))
    if percent is not None:
        metrics.append(_metric("cpu_utilization", parse_quantity(percent)))
    for item in mappings(spec.get("metrics"))[:_MAX_TRIGGERS]:
        kind = str(item.get("type"))
        if kind in ("Resource", "ContainerResource"):
            key = "resource" if kind == "Resource" else "containerResource"
            metrics.append(_resource_metric(mapping(item.get(key))))
            continue
        key = {"Pods": "pods", "Object": "object"}.get(kind, "external")
        metrics.append(_outside_metric(kind, mapping(item.get(key))))
    if not metrics:
        metrics.append(_metric("cpu_utilization", _DEFAULT_CPU))  # the API's default
    out: Facts = {
        **_target(spec),
        "min_replicas": _count(spec.get("minReplicas"), 1),
        "max_replicas": _count(spec.get("maxReplicas"), 1),
        "metrics": metrics,
    }
    behavior = _behavior(spec.get("behavior"))
    if behavior:
        out["behavior"] = behavior
    return out


# KEDA ---------------------------------------------------------------------------------------------

_QUEUES: Final[Mapping[str, tuple[str, ...]]] = {
    "activemq": ("targetQueueSize",),
    "apache-kafka": ("lagThreshold",),
    "artemis-queue": ("queueLength",),
    "aws-sqs-queue": ("queueLength",),
    "azure-eventhub": ("unprocessedEventThreshold",),
    "azure-queue": ("queueLength",),
    "azure-servicebus": ("messageCount",),
    "beanstalkd": ("value",),
    "gcp-pubsub": ("value", "subscriptionSize"),
    "ibmmq": ("queueDepth",),
    "kafka": ("lagThreshold",),
    "nats-jetstream": ("lagThreshold",),
    "pulsar": ("msgBacklogThreshold", "msgBacklog"),
    "rabbitmq": ("value", "queueLength"),
    "redis": ("listLength",),
    "redis-cluster": ("listLength",),
    "redis-sentinel": ("listLength",),
    "redis-streams": ("lagCount", "pendingEntriesCount"),
    "redis-cluster-streams": ("lagCount", "pendingEntriesCount"),
    "redis-sentinel-streams": ("lagCount", "pendingEntriesCount"),
    "solace-event-queue": ("messageCountTarget",),
    "stan": ("lagThreshold",),
    "temporal": ("targetQueueSize",),
}
"""Triggers on the messages that wait, and where each has the messages per pod."""

_VALUES: Final = (
    "threshold",
    "targetValue",
    "targetMetricValue",
    "targetQueryValue",
    "queryValue",
    "value",
    "shardCount",
    "targetExecutions",
    "targetPipelinesQueueLength",
    "targetWorkflowQueueLength",
)
"""Where the other triggers have their figure per pod."""

_ACTIVE: Final = re.compile(r"^activation")
_NAMES: Final = ("queueName", "queueURL", "topic", "topicName", "subscriptionName", "listName",
                 "stream", "metricName", "consumerGroup")  # fmt: skip
_RATES: Final = frozenset({"messagerate", "publishrate", "messagesendingrate"})


def _first(details: Mapping[str, Any], keys: tuple[str, ...]) -> float | None:
    return next((v for k in keys if (v := parse_quantity(details.get(k))) is not None), None)


def trigger_metric(
    kind: str, details: Mapping[str, Any], style: object = None
) -> dict[str, JSONValue]:
    """Return a KEDA trigger as a metric: its kind, the figure per pod and what it is about.

    Args:
        kind: The trigger's type.
        details: Its ``metadata``.
        style: Its ``metricType``: ``AverageValue`` unless it says ``Value``.
    """
    if kind in ("cpu", "memory"):
        how = style or details.get("type") or "Utilization"
        given = details.get("value")
        if how == "Utilization":
            out = _metric(f"{kind}_utilization", parse_quantity(given))
        else:
            amount = cores(given) if kind == "cpu" else gibibytes(given)
            out = _metric(f"{kind}_average", amount)
        if isinstance(details.get("containerName"), str):
            out["container"] = details["containerName"]
        return out
    if kind == "cron":
        out = _metric("cron", parse_quantity(details.get("desiredReplicas")))
        for key in ("start", "end", "timezone"):
            if isinstance(details.get(key), str):
                out[key] = details[key]
        return out
    total = style == "Value"
    keys = _QUEUES.get(kind)
    mode = str(details.get("mode") or details.get("queueLengthMode") or "").lower()
    if keys is not None and mode not in _RATES:
        out = _metric("queue", _first(details, keys), kind, total=total)
        if "age" in mode:  # Pub/Sub's OldestUnackedMessageAge
            out["kind"] = "external"
    else:
        out = _metric("external", _first(details, (*(keys or ()), *_VALUES)), kind, total=total)
    if isinstance(details.get("query"), str):
        out["query"] = details["query"][:500]
    about = next((details[k] for k in _NAMES if isinstance(details.get(k), str)), None)
    if about:
        out["about"] = about[:200]
    active = next((parse_quantity(v) for k, v in details.items() if _ACTIVE.match(str(k))), None)
    if active is not None:
        out["activation"] = active
    return out


def _triggers(spec: Mapping[str, Any]) -> list[JSONValue]:
    return [
        trigger_metric(str(t.get("type")), mapping(t.get("metadata")), t.get("metricType"))
        for t in mappings(spec.get("triggers"))[:_MAX_TRIGGERS]
    ]


def scaled_object(data: Mapping[str, Any]) -> Facts:
    """KEDA: scales on events, down to ``minReplicaCount``, which is 0 unless set."""
    spec = mapping(data.get("spec"))
    out: Facts = {
        **_target(spec),
        "min_replicas": _count(spec.get("minReplicaCount"), 0),
        "max_replicas": _count(spec.get("maxReplicaCount"), 100),
        "metrics": _triggers(spec),
    }
    for name, key in (
        ("polling_interval", "pollingInterval"),
        ("cooldown_period", "cooldownPeriod"),
        ("idle_replicas", "idleReplicaCount"),
    ):
        value = parse_quantity(spec.get(key))
        if value is not None:
            out[name] = value
    advanced = mapping(spec.get("advanced"))
    behavior = _behavior(mapping(advanced.get("horizontalPodAutoscalerConfig")).get("behavior"))
    if behavior:
        out["behavior"] = behavior
    modifiers = mapping(advanced.get("scalingModifiers"))
    if isinstance(modifiers.get("formula"), str) and modifiers["formula"]:
        out["formula"] = modifiers["formula"][:200]
    if str(_annotations(data).get("autoscaling.keda.sh/paused")).lower() == "true":
        out["paused"] = True
    paused = parse_quantity(_annotations(data).get("autoscaling.keda.sh/paused-replicas"))
    if paused is not None:
        out["paused"] = True
        out["paused_replicas"] = paused
    return out


def _annotations(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return mapping(mapping(data.get("metadata")).get("annotations"))


def http_scaled_object(data: Mapping[str, Any]) -> Facts:
    """KEDA's HTTP add-on: the requests that its interceptor holds or passes on."""
    spec = mapping(data.get("spec"))
    replicas, scaling = mapping(spec.get("replicas")), mapping(spec.get("scalingMetric"))
    rate, held = mapping(scaling.get("requestRate")), mapping(scaling.get("concurrency"))
    if rate:
        metric = _metric("requests", parse_quantity(rate.get("targetValue")))
    else:
        found = held.get("targetValue", spec.get("targetPendingRequests"))
        metric = _metric("concurrency", parse_quantity(found))
    out: Facts = {
        **_target(spec),
        "min_replicas": _count(replicas.get("min"), 0),
        "max_replicas": _count(replicas.get("max"), 100),
        "metrics": [metric],
    }
    period = parse_quantity(spec.get("scaledownPeriod"))
    if period is not None:
        out["cooldown_period"] = period
    return out


def vertical_autoscaler(data: Mapping[str, Any]) -> Facts:
    """Describe a VerticalPodAutoscaler: what it may change, and when."""
    spec = mapping(data.get("spec"))
    mode = mapping(spec.get("updatePolicy")).get("updateMode")
    out: Facts = {
        **_target(spec, "targetRef"),
        "update_mode": mode if isinstance(mode, str) else "Auto",
    }
    controlled: set[str] = set()
    policies = mappings(mapping(spec.get("resourcePolicy")).get("containerPolicies"))
    for policy in policies:
        if policy.get("mode") == "Off":
            continue
        given = policy.get("controlledResources")
        listed = given if isinstance(given, list) else ["cpu", "memory"]
        controlled |= {v for v in listed if isinstance(v, str)}
    named: list[JSONValue] = [*sorted(controlled if policies else {"cpu", "memory"})]
    out["resizes"] = named
    return out
