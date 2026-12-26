"""What a pod autoscaler's metric is, in the units of the load.

A metric of the adapter or a Prometheus query has whatever name its author gave it. What it
counts is read from the words Prometheus and the exporters use in names (``http_requests_total``,
``_duration_seconds``, ``rate(...[2m])``). One that says none of them is not guessed at.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from stackweight.kubernetes.pods import mappings
from stackweight.kubernetes.scalers import TOTAL

__all__ = ["CPU_REQUEST", "MEMORY_REQUEST", "Followed", "FollowedMetric", "follows"]

CPU_REQUEST: Final = "pod_cpu_request"
MEMORY_REQUEST: Final = "pod_memory_request_gib"

type FollowedMetric = Literal[
    "cpu",
    "memory",
    "requests",
    "concurrency",
    "queue",
    "backlog",
    "queue_age",
    "waiting",
    "response_time",
    "response_time_p95",
    "response_time_p99",
]


@dataclass(frozen=True, slots=True)
class Followed:
    """A metric of the load and the figure the autoscaler keeps it at.

    Attributes:
        metric: The load's name for it.
        target: Percent of the request for CPU and memory, else per pod: requests a second,
            messages, seconds for the age of a queue and milliseconds for a response time.
        group: Whether the target is for all pods together.
        factor: What the metric's own figures are multiplied with.
        note: What had to be taken as given.
        window: Seconds that the query averages over; 0 when it says none.
    """

    metric: FollowedMetric
    target: float
    group: bool = False
    factor: float = 1.0
    note: str | None = None
    window: float = 0.0


_LATENCY: Final = re.compile(r"duration|latency|response_?time")
_QUANTILE: Final = re.compile(r"histogram_quantile\(\s*(0?\.\d+)|(?:^|[_:.])p(50|95|99)(?:$|[_:.])")
_AGE: Final = re.compile(r"oldest.*age|age.*oldest|message_age")
_FAILED: Final = re.compile(r"(status|code)[a-z_]*\s*=~?\s*[\"']5|errors?(_|\b)|5xx")
_AT_ONCE: Final = re.compile(r"in_?flight|concurren|active_requests")
_QUEUED: Final = re.compile(
    r"queue|messages?_(ready|visible|waiting)|undelivered|backlog|consumergroup_lag|(^|_)lag($|_)"
    r"|approximatenumberofmessages"
)
_REQUESTS: Final = re.compile(r"request|http|rps|qps")
_A_MINUTE: Final = re.compile(r"per_?min(ute)?(\b|_)|(\b|_)rpm(\b|_)")
_INCREASE: Final = re.compile(r"increase\(.*\[(\d+)([smh])\]")
_OVER: Final = re.compile(r"\b(?:rate|increase|avg_over_time)\(.*?\[(\d+)([smh])\]")
_SECONDS: Final = {"s": 1.0, "m": 60.0, "h": 3600.0}


def _amount(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _resource(
    kind: str, target: float, metric: Mapping[str, Any], attributes: Mapping[str, Any]
) -> Followed | str:
    """Return a CPU or memory target as percent of what the pod asks for."""
    name, _, style = kind.partition("_")
    what = "CPU" if name == "cpu" else "memory"
    asked = attributes.get(CPU_REQUEST if name == "cpu" else MEMORY_REQUEST)
    pod = _amount(asked)
    if f"no_{name}_request" in attributes or asked == 0:
        return f"its pods ask for no {what}, so it cannot scale on it"
    if pod <= 0 and style != "utilization":
        return f"what its pods ask for in {what} is not known"
    share, note = target if style == "utilization" else target / pod * 100, None
    container = metric.get("container")
    if container is not None and style == "utilization" and pod > 0:
        key = "cpu_request" if name == "cpu" else "memory_request_gib"
        listed = mappings(attributes.get("containers"))
        own = next((_amount(c.get(key)) for c in listed if c.get("name") == container), 0.0)
        if own <= 0:
            return f"what the container {container} asks for is not known"
        share = target * own / pod
        if len(listed) > 1:
            note = f"the work of the pod is taken to be done by its container {container}"
    return Followed("cpu" if name == "cpu" else "memory", share, note=note)


def _named(words: str) -> tuple[FollowedMetric, float] | str:
    """Return what a metric counts by its words, and the factor to the load's units."""
    if _FAILED.search(words):
        return "it counts failures"
    if _LATENCY.search(words):
        found = _QUANTILE.search(words)
        rank = float(found[1]) if found and found[1] else float(f"0.{found[2]}") if found else 0.5
        kinds: dict[float, FollowedMetric] = {
            0.95: "response_time_p95",
            0.99: "response_time_p99",
            0.5: "response_time",
        }
        if rank not in kinds:
            return f"the {rank:g} quantile of a response time is not one that the load gives"
        if "milliseconds" in words or re.search(r"_ms(\b|_)", words):
            return kinds[rank], 1.0
        return (kinds[rank], 1000.0) if "second" in words else "the unit of its time is not known"
    if _AGE.search(words):
        return "queue_age", 1.0
    if _QUEUED.search(words):
        return ("waiting" if _REQUESTS.search(words) else "queue"), 1.0
    if _AT_ONCE.search(words):
        return "concurrency", 1.0
    if _REQUESTS.search(words):
        window = _INCREASE.search(words)
        if window is not None:
            return "requests", 1 / max(float(window[1]) * _SECONDS[window[2]], 1.0)
        return "requests", 1 / 60 if _A_MINUTE.search(words) else 1.0
    return "nothing in its name says what of the load it counts"


def follows(metric: Mapping[str, Any], attributes: Mapping[str, Any]) -> Followed | str:
    """Return what a metric follows, or why the load can't say.

    Args:
        metric: One of a workload's ``scaling_metrics``.
        attributes: The workload's plain attributes.
    """
    kind, target = str(metric.get("kind")), _amount(metric.get("value"))
    name = str(metric.get("name") or kind)
    if target <= 0:
        return f"the target of {name} is not known"
    if kind.startswith(("cpu_", "memory_")):
        return _resource(kind, target, metric, attributes)
    group = metric.get("of") == TOTAL
    query = str(metric.get("query") or "").lower()
    range_ = _OVER.search(query)
    window = float(range_[1]) * _SECONDS[range_[2]] if range_ else 0.0
    if kind == "requests":
        return Followed("requests", target, group)
    if kind == "concurrency":
        return Followed("concurrency", target, group)
    if kind == "queue":
        return Followed("queue", target, group)
    if kind == "backlog":
        return Followed("backlog", target, group)
    found = _named(f"{name} {query}".lower())
    if isinstance(found, str):
        return f"{name}: {found}"
    if found[0].startswith(("response_time", "queue_age")) and not group:
        if kind == "pods" and found[0] != "queue_age":
            return Followed(found[0], target * found[1], factor=found[1], window=window)
        return f"{name}: its figure is divided by the number of pods, which is no response time"
    return Followed(found[0], target * found[1], group, found[1], window=window)
