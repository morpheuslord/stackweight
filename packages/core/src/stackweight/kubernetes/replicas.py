"""How many pods a workload runs at a given load.

The rule is the HorizontalPodAutoscaler's own
(https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/#algorithm-details):
``ceil(use now / target per pod)`` for each metric, the largest one wins, kept between the
minimum and the maximum. KEDA hands the same rule to the same controller. The load engine
gives the use: CPU time, memory held, requests and queue messages. A metric it cannot see
(an outside queue's length) leaves the minimum in place and says so.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.kubernetes.metrics import CPU_REQUEST, MEMORY_REQUEST, follows
from stackweight.kubernetes.pods import mappings
from stackweight.kubernetes.schedule import runs_per_month
from stackweight.models.values import Unknown

__all__ = [
    "CPU_KEY",
    "MEMORY_KEY",
    "MESSAGES_KEY",
    "REQUESTS_KEY",
    "RUN_KEY",
    "SCALING_KEYS",
    "Pods",
    "Use",
    "job_pods",
    "pods_at",
]

CPU_KEY: Final = "cpu_ms_per_s"
MEMORY_KEY: Final = "memory_mb"
REQUESTS_KEY: Final = "requests_per_s"
MESSAGES_KEY: Final = "messages_per_s"
SCALING_KEYS: Final = frozenset({CPU_KEY, MEMORY_KEY, REQUESTS_KEY, MESSAGES_KEY})
"""Usage figures that decide how many pods run."""
RUN_KEY: Final = "run_minutes"
"""Usage figure: how long one run of a CronJob takes, in minutes."""
_MINUTES_PER_MONTH: Final = 730.0 * 60.0

_MB_PER_GIB: Final = 1024.0**3 / 1e6
_ROUNDING: Final = 1e-9
_TOLERATED: Final = 1.1
"""The controller leaves a metric alone that is within a tenth of its target."""
_SHOWN: Final = frozenset({"requests"})
"""Metrics whose total the load gives."""


type SteadyUsage = Mapping[str, Mapping[str, float]]
"""By address and usage key, what of the usage is the same at the peak and at night."""


def scaled(value: float, scale: float, steady: float = 0.0) -> float:
    """Return a figure at ``scale`` times the load, of which ``steady`` stays as it is."""
    kept = min(steady, value)
    return (value - kept) * scale + kept


@dataclass(frozen=True, slots=True)
class Use:
    """What the load asks of a workload, at one moment.

    Attributes:
        cpu: Cores busy.
        memory_gib: Memory its requests hold.
        requests: Requests a second.
        messages: Queue messages a second.
    """

    cpu: float = 0.0
    memory_gib: float = 0.0
    requests: float = 0.0
    messages: float = 0.0

    @classmethod
    def of(
        cls,
        figures: Mapping[str, object],
        scale: float = 1.0,
        steady: Mapping[str, float] | None = None,
    ) -> Use:
        """Read the usage keys the load engine fills, times ``scale``.

        ``steady`` is the part of them that stays the same at any scale.
        """
        calm = steady or {}

        def read(key: str) -> float:
            value = figures.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float):
                return 0.0
            return scaled(float(value), scale, calm.get(key, 0.0))

        return cls(
            cpu=read(CPU_KEY) / 1000.0,
            memory_gib=read(MEMORY_KEY) / _MB_PER_GIB,
            requests=read(REQUESTS_KEY),
            messages=read(MESSAGES_KEY),
        )


@dataclass(frozen=True, slots=True)
class Pods:
    """How many pods run.

    Attributes:
        count: Pods running, within the autoscaler's limits.
        wanted: Pods the autoscaler would run without its maximum.
        low: Fewest pods; the fixed count without an autoscaler.
        high: Most pods; ``None`` without an autoscaler.
        note: Why the count is a floor, when a metric could not be read.
        asked: Pods the metrics alone ask for, below the minimum too; ``None`` when none of
            them can be read.
    """

    count: int
    wanted: float
    low: int
    high: int | None = None
    note: str | None = None
    asked: float | None = None


def _whole(value: object, what: str) -> int | Unknown:
    if isinstance(value, Unknown):
        return value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return Unknown.of(f"{what} is not known")
    return max(0, int(value))


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _per_metric(metric: Mapping[str, Any], attributes: Mapping[str, Any], use: Use) -> float | str:
    """Return the pods one metric asks for, or why it cannot say."""
    kind = str(metric.get("kind"))
    if kind == "cron":
        return (
            "a schedule sets the number of pods for some hours, which a monthly figure leaves out"
        )
    target = _number(metric.get("value"))
    if target > 0 and kind in ("cpu_average", "memory_average"):  # needs no request to compare with
        return (use.cpu if kind == "cpu_average" else use.memory_gib) / target
    found = follows(metric, attributes)
    if isinstance(found, str):
        return found
    if found.group and found.metric in _SHOWN:
        # The controller goes on until the total is at the target, which more pods don't change.
        total = use.requests if found.metric == "requests" else 0.0
        return math.inf if total > found.target * _TOLERATED else 0.0
    if found.metric in ("cpu", "memory"):
        cpu = found.metric == "cpu"
        asked = _number(attributes.get(CPU_REQUEST if cpu else MEMORY_REQUEST))
        if asked <= 0:
            return f"its pods ask for no {'CPU' if cpu else 'memory'}, so it cannot scale on it"
        return (use.cpu if cpu else use.memory_gib) / (found.target / 100 * asked)
    if found.metric == "requests":
        return use.requests / found.target
    return f"nothing in the load says how {metric.get('name') or kind} moves"


def pods_at(attributes: Mapping[str, Any], use: Use) -> Pods | Unknown:
    """Return the pods a workload runs while the load asks ``use`` of it.

    Args:
        attributes: The workload's plain attributes, its autoscaler's limits included.
        use: What the load asks.
    """
    fixed = _whole(attributes.get("replicas", 1), "the number of replicas")
    if "scaled_by" not in attributes:
        return fixed if isinstance(fixed, Unknown) else Pods(fixed, fixed, fixed)
    low = _whole(attributes.get("min_replicas", 1), "the fewest replicas")
    high = _whole(attributes.get("max_replicas"), "the most replicas")
    if isinstance(low, Unknown):
        return low
    if isinstance(high, Unknown):
        return high
    asked: float | None = None
    notes: list[str] = []
    for metric in mappings(attributes.get("scaling_metrics")):
        found = _per_metric(metric, attributes, use)
        if isinstance(found, str):
            notes.append(found)
        else:
            asked = max(asked or 0.0, found)
    asked = min(asked, float(high)) if asked is not None and math.isinf(asked) else asked
    wanted = max(float(low), asked or 0.0)
    count = min(max(low, math.ceil(wanted - _ROUNDING)), max(low, high))
    return Pods(count, wanted, low, high, "; ".join(notes) or None, asked)


def job_pods(attributes: Mapping[str, Any], minutes: object) -> float | str:
    """Return how many pods of a job run on average over the month, or why that is not known.

    Args:
        attributes: The job's plain attributes.
        minutes: How long one run takes, when someone has said.
    """
    if attributes.get("suspended") is True:
        return 0.0
    schedule = attributes.get("schedule")
    if schedule is None:
        return "it runs once, and how long it takes is not in the manifest"
    runs = runs_per_month(schedule) if isinstance(schedule, str) else None
    if runs is None:
        return "its schedule cannot be read"
    if isinstance(minutes, bool) or not isinstance(minutes, int | float) or minutes < 0:
        return f"how long one of its {runs:.0f} runs a month takes is not known; give run_minutes"
    done = max(_number(attributes.get("completions")), 1.0)
    return runs * done * float(minutes) / _MINUTES_PER_MONTH
