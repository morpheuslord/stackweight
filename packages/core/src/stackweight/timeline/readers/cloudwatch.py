"""What a CloudWatch metric that a policy or an alarm names is in the load model's units.

CloudWatch counts a minute's requests or bytes, or a queue's whole length. The model works with
rates a second and figures per instance, so a :class:`Reading` carries the factor between them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from stackweight.timeline.links import at, number, text
from stackweight.timeline.readers.parts import blocks, unknown_why
from stackweight.timeline.schema import ScalingMetric

__all__ = ["PREDEFINED", "Reading", "metric_of", "predefined"]


@dataclass(frozen=True, slots=True)
class Reading:
    """A metric in the model's units.

    Attributes:
        metric: The model's name for it.
        factor: What a CloudWatch figure is multiplied with.
        group: Whether the figure is for the whole group and not per instance.
        period: Seconds between its data points, where the metric or its reader sets it.
        by_instance: Whether each instance publishes it, so its period is the monitoring's.
        named: The name in CloudWatch.
        note: What differs from the metric in the code.
    """

    metric: ScalingMetric
    factor: float = 1.0
    group: bool = False
    period: float | None = None
    by_instance: bool = False
    named: str = ""
    note: str = ""


_PERCENT_CPU: Final = Reading("cpu", by_instance=True)
_CPU: Final = Reading("cpu")
_MEMORY: Final = Reading("memory")
_REQUESTS: Final = Reading("requests", 1 / 60)

PREDEFINED: Final[Mapping[str, Reading]] = {
    "ASGAverageCPUUtilization": _PERCENT_CPU,
    "ASGCPUUtilization": _PERCENT_CPU,
    "ASGAverageNetworkIn": Reading("network_in", 0.0, by_instance=True),
    "ASGNetworkIn": Reading("network_in", 0.0, by_instance=True),
    "ASGAverageNetworkOut": Reading("network_out", 0.0, by_instance=True),
    "ASGNetworkOut": Reading("network_out", 0.0, by_instance=True),
    "ALBRequestCountPerTarget": _REQUESTS,
    "ALBRequestCount": _REQUESTS,
    "ECSServiceAverageCPUUtilization": _CPU,
    "ECSServiceAverageMemoryUtilization": _MEMORY,
    "ECSServiceCPUUtilization": _CPU,
    "ECSServiceMemoryUtilization": _MEMORY,
    "EC2SpotFleetRequestAverageCPUUtilization": _PERCENT_CPU,
    "EC2SpotFleetRequestAverageNetworkIn": Reading("network_in", 0.0, by_instance=True),
    "EC2SpotFleetRequestAverageNetworkOut": Reading("network_out", 0.0, by_instance=True),
    "RDSReaderAverageCPUUtilization": _CPU,
    "RDSReaderAverageDatabaseConnections": Reading("connections"),
    "NeptuneReaderAverageCPUUtilization": _CPU,
    "ElastiCachePrimaryEngineCPUUtilization": _CPU,
    "ElastiCacheReplicaEngineCPUUtilization": _CPU,
    "ElastiCacheDatabaseCapacityUsageCountedForEvictPercentage": _MEMORY,
    "ElastiCacheDatabaseMemoryUsageCountedForEvictPercentage": _MEMORY,
    "LambdaProvisionedConcurrencyUtilization": Reading("places", 100.0),
    "SageMakerVariantInvocationsPerInstance": _REQUESTS,
}
"""The predefined metrics of both services. A factor of 0 is one over the metric's period."""

_HIGH_RESOLUTION: Final = "HighResolution"

_PERCENTILES: Final[Mapping[str, ScalingMetric]] = {
    "average": "response_time",
    "p50": "response_time",
    "p95": "response_time_p95",
    "p99": "response_time_p99",
}
_BACKLOG: Final = re.compile(r"backlog_?per_?(instance|task|target)", re.I)
_FILLED: Final = re.compile(r"FILL\((\w+),[^()]*\)", re.I)
_DIVIDED: Final = re.compile(r"\(?(\w+)\)?/\(?(\w+)\)?")
_PER_PERIOD: Final = re.compile(r"\(?(\w+)/PERIOD\((\w+)\)\)?", re.I)
_COUNTS: Final = frozenset(
    {
        "GroupInServiceInstances",
        "GroupDesiredCapacity",
        "GroupTotalInstances",
        "RunningTaskCount",
        "DesiredTaskCount",
        "HealthyHostCount",
    }
)
"""Metrics that are the number of instances: another one divided by it is per instance."""


def predefined(kind: str | None, period: float) -> Reading | str:
    """Return what a predefined metric is, or why it can't be used.

    Args:
        kind: Its name.
        period: Seconds between the data points of a metric that instances publish.
    """
    if kind is None:
        return "the metric is not known"
    name = kind.removesuffix(_HIGH_RESOLUTION)
    found = PREDEFINED.get(name)
    if found is None:
        return f"the metric {kind} is not one that the load gives"
    factor = found.factor or 1 / period
    quick = 20.0 if name != kind else None
    return replace(found, factor=factor, named=kind, period=quick)


def _plain(
    name: str | None, space: str, how: str, period: float, monitored: float
) -> Reading | str:
    """Return what one metric is, read with the statistic ``how`` over ``period``."""
    if name is None:
        return "the metric's name is not known"
    lower = how.lower()
    summed = lower == "sum"
    found: Reading | None = None
    note = ""
    if name in ("CPUUtilization", "EngineCPUUtilization"):
        found = replace(_CPU, by_instance=space in ("", "AWS/EC2"))
    elif name in ("MemoryUtilization", "mem_used_percent", "DatabaseMemoryUsagePercentage"):
        found = _MEMORY
    elif name in ("RequestCountPerTarget", "RequestCount") and summed:
        found = Reading("requests", 1 / period, group=name == "RequestCount")
    elif name == "TargetResponseTime" and lower in _PERCENTILES:
        found = Reading(_PERCENTILES[lower], 1000.0)
    elif name in ("NetworkIn", "NetworkOut") and lower in ("average", "sum"):
        metric: ScalingMetric = "network_in" if name == "NetworkIn" else "network_out"
        # An average is over the samples of the instances, one for each time they report.
        seconds = period if summed else monitored
        found = Reading(metric, 1 / seconds, group=summed, by_instance=True)
    elif name == "ApproximateNumberOfMessagesVisible":
        found = Reading("queue", group=True)
    elif name == "ApproximateAgeOfOldestMessage":
        found = Reading("queue_age")
    elif name == "SurgeQueueLength":
        found = Reading("waiting", group=True)
    elif _BACKLOG.fullmatch(name):
        found = Reading("queue")
    if found is None:
        return f"the metric {name} ({how}) is not one that the load gives"
    if found.metric in ("cpu", "memory") and lower != "average":
        note = f"it goes by the {how} of {name}; the average of the instances is used"
    return replace(found, named=name, period=period, note=note)


def _of_stat(block: object, own: Mapping[str, Any], monitored: float) -> Reading | str:
    """Read a ``metric_stat`` block, or the ``metric`` block of an alarm's query."""
    inner = at(block, "metric")
    inner = inner if inner is not None else block
    how = text(at(block, "stat")) or text(at(inner, "stat")) or "Average"
    period = next(
        (
            n
            for v in (at(block, "period"), at(inner, "period"), own.get("period"))
            if (n := number(v))
        ),
        60.0,
    )
    space = text(at(inner, "namespace")) or ""
    return _plain(text(at(inner, "metric_name")), space, how, period, monitored)


def metric_of(spec: Mapping[str, Any], monitored: float) -> Reading | str:
    """Return the metric that an alarm or a customized specification describes.

    A sum of its own is followed where it only divides a metric by the number of instances or by
    the period, as the documentation of both services shows for a backlog per instance.

    Args:
        spec: The alarm's attributes or the ``customized_metric_specification`` block.
        monitored: Seconds between the data points that an instance publishes.
    """
    queries = blocks(spec, "metric_query") or blocks(spec, "metrics")
    if not queries:
        why = unknown_why(spec.get("metric_name"))
        if why is not None:
            return f"the metric's name is not known: {why}"
        how = text(spec.get("statistic")) or text(spec.get("extended_statistic")) or "Average"
        period = number(spec.get("period")) or 60.0
        space = text(spec.get("namespace")) or ""
        return _plain(text(spec.get("metric_name")), space, how, period, monitored)
    named = {str(q.get("id")): q for q in queries}
    last = next((q for q in queries if q.get("return_data") is True), None)
    if last is None:
        last = next((q for q in queries if q.get("return_data") is not False), queries[-1])

    def read(query: Mapping[str, Any]) -> Reading | str:
        inner = at(query, "metric_stat")
        return _of_stat(inner if inner is not None else query, query, monitored)

    expression = text(last.get("expression"))
    if expression is None:
        return read(last)
    sum_ = _FILLED.sub(r"\1", expression.replace(" ", ""))
    refused = f"the sum {expression!r} can't be followed"[:200]
    if (rate := _PER_PERIOD.fullmatch(sum_)) and rate[1] == rate[2] and rate[1] in named:
        return _per_second(read(named[rate[1]]), refused)
    share = _DIVIDED.fullmatch(sum_)
    if share is None or share[1] not in named or share[2] not in named:
        return refused
    top, below = read(named[share[1]]), named[share[2]]
    inner = at(below, "metric_stat", "metric") or at(below, "metric") or {}
    counted = text(at(inner, "metric_name"))
    if isinstance(top, str):
        return top
    if counted not in _COUNTS or not top.group:
        return refused
    return replace(top, group=False, named=expression[:200])


def _per_second(found: Reading | str, refused: str) -> Reading | str:
    if isinstance(found, str):
        return found
    if found.metric not in ("requests", "network_in", "network_out"):
        return refused
    return replace(found, factor=1.0)
