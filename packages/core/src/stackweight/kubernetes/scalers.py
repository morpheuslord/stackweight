"""Read the objects that change how many pods a workload runs, or how large they are.

A HorizontalPodAutoscaler, KEDA's ScaledObject and HTTPScaledObject and a
VerticalPodAutoscaler become plain attributes in fixed units. :mod:`.bind` copies them to the
workload they name, and :mod:`stackweight.timeline.readers.kubernetes` makes rules of them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.kubernetes.pods import Facts, mapping, mappings
from stackweight.kubernetes.quantities import cores, gibibytes, parse_quantity, seconds
from stackweight.models.values import JSONValue, Unknown

__all__ = [
    "EVERY_CONTAINER",
    "ROUTE",
    "TOTAL",
    "autoscaler",
    "http_scaled_object",
    "interceptor_route",
    "scaled_job",
    "scaled_object",
    "trigger_metric",
    "vertical_autoscaler",
]

_DEFAULT_CPU: Final = 80.0
_MAX_TRIGGERS: Final = 100

ROUTE: Final = "route"
"""Where a metric names the object of KEDA's HTTP add-on that has its figures."""
EVERY_CONTAINER: Final = "*"
"""The container of a VerticalPodAutoscaler's policy for those without one of their own."""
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
            value = parse_quantity(policy.get("value"))
            every = parse_quantity(policy.get("periodSeconds"))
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


@dataclass(frozen=True, slots=True)
class _Queue:
    """Where a trigger on messages has the messages per pod, and which ones it counts.

    Attributes:
        keys: The fields of its ``metadata``, the newest first.
        usual: The figure when none is given; None when KEDA refuses a trigger without one.
        taken: Whether messages count that a consumer has taken and not finished.
    """

    keys: tuple[str, ...]
    usual: float | None
    taken: bool = True


_REDIS: Final = _Queue(("listLength",), 5, taken=False)
_QUEUES: Final[Mapping[str, _Queue]] = {
    "activemq": _Queue(("targetQueueSize",), 10),
    "apache-kafka": _Queue(("lagThreshold",), 10),
    "artemis-queue": _Queue(("queueLength",), 10),
    "aws-sqs-queue": _Queue(("queueLength",), 5),
    "azure-eventhub": _Queue(("unprocessedEventThreshold",), 64),
    "azure-queue": _Queue(("queueLength",), 5),
    "azure-servicebus": _Queue(("messageCount",), 5),
    "beanstalkd": _Queue(("value",), None),
    "gcp-pubsub": _Queue(("value", "subscriptionSize"), 10),
    "ibmmq": _Queue(("queueDepth",), 20, taken=False),
    "kafka": _Queue(("lagThreshold",), 10),
    "nats-jetstream": _Queue(("lagThreshold",), 10),
    "nsq": _Queue(("depthThreshold",), 10, taken=False),
    "pulsar": _Queue(("msgBacklogThreshold", "msgBacklog"), 10),
    "rabbitmq": _Queue(("value", "queueLength"), 20),
    "redis": _REDIS,
    "redis-cluster": _REDIS,
    "redis-sentinel": _REDIS,
    "solace-event-queue": _Queue(("messageCountTarget",), None),
    "stan": _Queue(("lagThreshold",), 10),
    "temporal": _Queue(("targetQueueSize",), 5, taken=False),
}
"""Triggers on messages, read in ``pkg/scalers/*_scaler.go`` of KEDA on 26 December 2026.

https://github.com/kedacore/keda/tree/main/pkg/scalers (``stan`` in v2.16.0, the last with it).
"""

_VALUES: Final = (
    "threshold",
    "targetValue",
    "targetMetricValue",
    "targetQueryValue",
    "queryValue",
    "thresholdValue",
    "value",
    "changeFeedLagThreshold",
)
"""Where the other triggers have their figure per pod."""

_USUAL: Final[Mapping[str, tuple[str, float]]] = {
    "aws-dynamodb-streams": ("shardCount", 2),
    "aws-kinesis-stream": ("shardCount", 2),
    "azure-blob": ("blobCount", 5),
    "azure-cosmosdb": ("changeFeedLagThreshold", 100),
    "azure-pipelines": ("targetPipelinesQueueLength", 1),
    "gcp-cloudtasks": ("value", 100),
    "gcp-spanner": ("targetValue", 5),
    "gcp-stackdriver": ("targetValue", 5),
    "gcp-storage": ("targetObjectCount", 100),
    "github-runner": ("targetWorkflowQueueLength", 1),
    "graphite": ("threshold", 100),
    "liiklus": ("lagThreshold", 10),
    "openstack-swift": ("objectCount", 2),
    "selenium-grid": ("nodeMaxSessions", 1),
}
"""Those with a field of their own or a figure that holds when the code gives none."""

_STREAMS: Final = frozenset({"redis-streams", "redis-cluster-streams", "redis-sentinel-streams"})
_ACTIVE: Final = re.compile(r"^activation")
_NAMES: Final = ("queueName", "queueURL", "topic", "topicName", "subscriptionName", "listName",
                 "stream", "metricName", "consumerGroup")  # fmt: skip
_ON: Final = "true"


def _first(details: Mapping[str, Any], keys: tuple[str, ...]) -> float | None:
    return next((v for k in keys if (v := parse_quantity(details.get(k))) is not None), None)


def _counted(kind: str, details: Mapping[str, Any]) -> tuple[str, str, float | None]:
    """Return what a trigger on messages counts: the kind of metric, its name and its figure.

    ``queue`` is what waits, ``backlog`` also what consumers have taken and not finished.
    """
    if kind in _STREAMS:
        lag = _first(details, ("lagCount",))
        if details.get("consumerGroup") and lag is not None:
            return "queue", kind, lag
        if details.get("consumerGroup"):  # XPENDING: what consumers hold, and nothing that waits
            return "external", f"{kind} pendingEntriesCount", _first(
                details, ("pendingEntriesCount",)
            ) or 5.0  # fmt: skip
        return "backlog", kind, _first(details, ("streamLength",)) or 5.0
    given = _QUEUES[kind]
    value = _first(details, given.keys)
    value = given.usual if value is None else value
    mode = str(details.get("mode") or "")
    if kind == "rabbitmq" and mode not in ("", "Unknown", "QueueLength"):
        # The rate at which messages are published is the rate at which work comes.
        return ("requests" if mode == "MessageRate" else "external"), f"{kind} {mode}", value
    if kind == "gcp-pubsub" and mode not in ("", "SubscriptionSize", "NumUndeliveredMessages"):
        return "external", f"{kind} {mode}", value
    if kind == "solace-event-queue" and value is None:
        rate = _first(details, ("messageReceiveRateTarget",))
        return ("external" if rate is None else "requests"), kind, rate
    taken = given.taken
    if kind == "aws-sqs-queue":
        taken = str(details.get("scaleOnInFlight", _ON)).lower() == _ON
    elif kind == "azure-queue":
        taken = str(details.get("queueLengthStrategy", "")).lower() != "visibleonly"
    elif kind == "nats-jetstream":
        taken = details.get("lagStrategy") != "pending"
    elif kind == "rabbitmq":  # only the management interface counts what isn't acknowledged
        by_name = str(details.get("host") or "").startswith("http")
        taken = details.get("protocol") == "http" or by_name
        taken = taken and str(details.get("excludeUnacknowledged")).lower() != _ON
    return ("backlog" if taken else "queue"), kind, value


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
    if kind in _QUEUES or kind in _STREAMS:
        counts, name, value = _counted(kind, details)
        out = _metric(counts, value, name, total=total)
    else:
        own, usual = _USUAL.get(kind, ("", None))
        value = _first(details, (own, *_VALUES) if own else _VALUES)
        out = _metric("external", usual if value is None else value, kind, total=total)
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
    out: list[JSONValue] = []
    for trigger in mappings(spec.get("triggers"))[:_MAX_TRIGGERS]:
        details = mapping(trigger.get("metadata"))
        metric = trigger_metric(str(trigger.get("type")), details, trigger.get("metricType"))
        if trigger.get("useCachedMetrics") is True:
            metric["cached"] = True
        # The HTTP add-on keeps the figures in an object of its own, which the trigger names.
        for key in ("interceptorRoute", "httpScaledObject"):
            if isinstance(details.get(key), str):
                metric[ROUTE] = details[key]
        out.append(metric)
    return out


def _is_paused(value: object) -> bool:
    """Whether KEDA takes an annotation as a yes: anything that isn't a clear no."""
    return value is not None and str(value).lower() not in ("false", "f", "0")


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
    notes = _annotations(data)
    if _is_paused(notes.get("autoscaling.keda.sh/paused")):
        out["paused"] = True
    held: dict[str, JSONValue] = {
        side: {"select": "Disabled"}
        for side, name in (("up", "out"), ("down", "in"))
        if _is_paused(notes.get(f"autoscaling.keda.sh/paused-scale-{name}"))
    }
    if held:
        out["behavior"] = {**behavior, **held}
    paused = parse_quantity(notes.get("autoscaling.keda.sh/paused-replicas"))
    if paused is not None:
        out["paused"] = True
        out["paused_replicas"] = paused
    return out


def scaled_job(spec: Mapping[str, Any]) -> Facts:
    """KEDA: starts Jobs for messages, one for so many, instead of keeping pods for them."""
    most, least = _count(spec.get("maxReplicaCount"), 100), _count(spec.get("minReplicaCount"), 0)
    if isinstance(most, int) and isinstance(least, int):
        least = min(least, most)
    way = mapping(spec.get("scalingStrategy"))
    out: Facts = {
        "min_replicas": least,
        "max_replicas": most,
        "replicas": least,
        "scaling_metrics": _triggers(spec),
    }
    poll = parse_quantity(spec.get("pollingInterval"))
    if poll is not None:
        out["scaling_poll"] = poll
    jobs: dict[str, JSONValue] = {"strategy": str(way.get("strategy") or "default")}
    for name, key in (
        ("deduction", "customScalingQueueLengthDeduction"),
        ("running_share", "customScalingRunningJobPercentage"),
    ):
        value = parse_quantity(way.get(key))
        if value is not None:
            jobs[name] = value
    out["scaling_jobs"] = jobs
    return out


def _annotations(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return mapping(mapping(data.get("metadata")).get("annotations"))


_HTTP_TARGET: Final = 100
"""Requests per pod when the add-on's object gives none, and below the seconds of its rate:
https://github.com/kedacore/http-add-on/blob/v0.12.0/operator/apis/http/v1alpha1/httpscaledobject_types.go
"""
_HTTP_WINDOW_S: Final = 60.0


def _http_metrics(scaling: Mapping[str, Any]) -> list[JSONValue]:
    """Read ``scalingMetric`` of the HTTP add-on: requests at once, a rate, or both."""
    out: list[JSONValue] = []
    held, rate = mapping(scaling.get("concurrency")), mapping(scaling.get("requestRate"))
    if held:
        out.append(_metric("concurrency", parse_quantity(held.get("targetValue", _HTTP_TARGET))))
    if rate:
        metric = _metric("requests", parse_quantity(rate.get("targetValue", _HTTP_TARGET)))
        metric["window"] = seconds(rate.get("window", "1m")) or _HTTP_WINDOW_S
        out.append(metric)
    return out


def http_scaled_object(data: Mapping[str, Any]) -> Facts:
    """KEDA's HTTP add-on before 1.0: the requests that its interceptor holds or passes on."""
    spec = mapping(data.get("spec"))
    replicas = mapping(spec.get("replicas"))
    metrics = _http_metrics(mapping(spec.get("scalingMetric")))
    if not metrics:
        pending = parse_quantity(spec.get("targetPendingRequests", _HTTP_TARGET))
        metrics = [_metric("concurrency", pending)]
    out: Facts = {
        **_target(spec),
        "min_replicas": _count(replicas.get("min"), 0),
        "max_replicas": _count(replicas.get("max"), 100),
        "metrics": metrics,
    }
    period = parse_quantity(spec.get("scaledownPeriod"))
    if period is not None:
        out["cooldown_period"] = period
    made = _annotations(data).get("httpscaledobject.keda.sh/skip-scaledobject-creation")
    if str(made).lower() == _ON:
        out["only_routes"] = True
    return out


def interceptor_route(data: Mapping[str, Any]) -> Facts:
    """KEDA's HTTP add-on: which Service its requests go to, and the figures to scale by.

    A ScaledObject names it in a trigger and has the numbers of pods.
    """
    spec = mapping(data.get("spec"))
    service = mapping(spec.get("target")).get("service")
    out: Facts = {"metrics": _http_metrics(mapping(spec.get("scalingMetric")))}
    if isinstance(service, str):
        out["service"] = service
    return out


def vertical_autoscaler(data: Mapping[str, Any]) -> Facts:
    """Describe a VerticalPodAutoscaler: what it may change, and when."""
    spec = mapping(data.get("spec"))
    mode = mapping(spec.get("updatePolicy")).get("updateMode")
    out: Facts = {
        **_target(spec, "targetRef"),
        "update_mode": mode if isinstance(mode, str) else "Recreate",
    }
    policies: list[JSONValue] = []
    for policy in mappings(mapping(spec.get("resourcePolicy")).get("containerPolicies")):
        listed = policy.get("controlledResources")
        kinds = listed if isinstance(listed, list) else ["cpu", "memory"]
        found: dict[str, JSONValue] = {
            "container": str(policy.get("containerName") or EVERY_CONTAINER),
            "resizes": []
            if policy.get("mode") == "Off"
            else [*sorted({v for v in kinds if isinstance(v, str)})],
        }
        for key, name in (("minAllowed", "least"), ("maxAllowed", "most")):
            amounts = mapping(policy.get(key))
            sizes = {"cpu": cores(amounts.get("cpu")), "memory": gibibytes(amounts.get("memory"))}
            if any(v is not None for v in sizes.values()):
                found[name] = {k: v for k, v in sizes.items() if v is not None}
        policies.append(found)
    if policies:
        out["policies"] = policies
    return out
