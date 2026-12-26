"""A Knative Service: pods that follow their requests, down to none.

Its autoscaler (KPA) is set by annotations on the template, and for the whole cluster by the
ConfigMap ``config-autoscaler``. :func:`knative_service` reads the first,
:func:`autoscaler_settings` the second, and :func:`scaled` turns both into the attributes that
every autoscaled workload has. Defaults and names stand in
https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml and
https://github.com/knative/serving/blob/main/pkg/apis/autoscaling/register.go.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from stackweight.kubernetes.pods import Facts, mapping, mappings
from stackweight.kubernetes.quantities import parse_quantity, seconds
from stackweight.models.values import JSONValue

__all__ = ["KNATIVE", "NO_LIMIT", "autoscaler_settings", "knative_service", "scaled"]

KNATIVE: Final = "kubernetes_knative_service"
NO_LIMIT: Final = 1_000_000_000
"""The most pods of a service that sets no maximum."""

_PREFIX: Final = "autoscaling.knative.dev/"
_CAPITAL: Final = re.compile(r"(?<=[a-z])(?=[A-Z])")
_SETTINGS: Final[Mapping[str, float | str]] = {
    "container-concurrency-target-percentage": 70.0,
    "container-concurrency-target-default": 100.0,
    "requests-per-second-target-default": 200.0,
    "target-burst-capacity": 211.0,
    "stable-window": "60s",
    "panic-window-percentage": 10.0,
    "panic-threshold-percentage": 200.0,
    "max-scale-up-rate": 1000.0,
    "max-scale-down-rate": 2.0,
    "enable-scale-to-zero": "true",
    "scale-to-zero-grace-period": "30s",
    "scale-to-zero-pod-retention-period": "0s",
    "pod-autoscaler-class": "kpa.autoscaling.knative.dev",
    "min-scale": 0.0,
    "max-scale": 0.0,
    "scale-down-delay": "0s",
}
"""What holds where neither the service nor the ConfigMap says anything."""


def autoscaler_settings(data: Mapping[str, Any]) -> Facts | None:
    """Return what the ConfigMap ``config-autoscaler`` sets, or None for any other object."""
    if mapping(data.get("metadata")).get("name") != "config-autoscaler":
        return None
    found: dict[str, JSONValue] = {
        k: str(v) for k, v in mapping(data.get("data")).items() if k in _SETTINGS and v is not None
    }
    return {"autoscaler": found} if found else None


def knative_service(spec: Mapping[str, Any]) -> Facts:
    """Describe what a Knative Service says beside its pod: its scaling and its traffic."""
    template = mapping(spec.get("template"))
    notes = mapping(mapping(template.get("metadata")).get("annotations"))
    # ``minScale`` is the older spelling of ``min-scale``.
    own: dict[str, JSONValue] = {
        _CAPITAL.sub("-", str(k).removeprefix(_PREFIX)).lower(): str(v)
        for k, v in notes.items()
        if str(k).startswith(_PREFIX) and isinstance(v, str | int | float)
    }
    out: Facts = {"knative": own, "replicas": 1, "replicas_by_default": True}
    limit = parse_quantity(mapping(template.get("spec")).get("containerConcurrency"))
    if limit:
        out["container_concurrency"] = limit
    kept = sum(
        parse_quantity(t.get("percent")) or 0.0
        for t in mappings(spec.get("traffic"))
        if t.get("latestRevision") is not True and t.get("revisionName")
    )
    if kept:
        out["traffic_elsewhere"] = kept
    return out


def _seconds(value: object, usual: float) -> float:
    found = seconds(value)
    return usual if found is None else found


def _share(value: object) -> float:
    """Return a percentage as a share; one of up to 1 is a share already, as Knative reads it."""
    found = parse_quantity(value) or 0.0
    return found if found <= 1 else found / 100


def scaled(attributes: Mapping[str, Any], cluster: Mapping[str, Any]) -> Facts:
    """Return the attributes that an autoscaled workload has, for a Knative Service.

    Args:
        attributes: Those of the service.
        cluster: What the cluster's ``config-autoscaler`` sets.
    """
    own = mapping(attributes.get("knative"))
    usual = {**_SETTINGS, **cluster}

    def amount(name: str, setting: str | None = None) -> float:
        found = parse_quantity(own.get(name))
        return found if found is not None else parse_quantity(usual.get(setting or name)) or 0.0

    def time(name: str, setting: str | None = None) -> float:
        given = own.get(name)
        return _seconds(given if given is not None else usual[setting or name], 0.0)

    by_hpa = str(own.get("class", usual["pod-autoscaler-class"])).startswith("hpa.")
    kind = str(own.get("metric") or ("cpu" if by_hpa else "concurrency"))
    most = amount("max-scale")
    out: Facts = {"min_replicas": int(amount("min-scale")), "max_replicas": int(most) or NO_LIMIT}
    if by_hpa:
        return {**out, **_by_hpa(kind, parse_quantity(own.get("target"))),
                "min_replicas": max(int(amount("min-scale")), 1)}  # fmt: skip
    limit = parse_quantity(attributes.get("container_concurrency")) or 0.0
    given = parse_quantity(own.get("target"))
    if kind == "rps":
        total = given if given is not None else amount("", "requests-per-second-target-default")
    else:
        total = limit or amount("", "container-concurrency-target-default")
        total = min(given, limit or given) if given is not None else total
    share = own.get("target-utilization-percentage")
    if share is None:
        share = usual["container-concurrency-target-percentage"]
    target = max(total * _share(share), 0.01)
    window = _seconds(own.get("window"), _seconds(usual["stable-window"], 60.0))
    grace, keep = time("scale-to-zero-grace-period"), time("scale-to-zero-pod-retention-period")
    # The wait for the activator is over already where one pod's room is less than the burst it
    # has to be ready for, because then the activator is in the way of every request.
    burst = amount("target-burst-capacity")
    ahead = burst < 0 or total < burst
    if str(usual["enable-scale-to-zero"]).lower() != "true":
        out["min_replicas"] = max(int(amount("min-scale")), 1)
    settings: dict[str, JSONValue] = {
        "window": window,
        "panic_window": max(round(window * amount("panic-window-percentage") / 100), 1),
        "panic": amount("panic-threshold-percentage") / 100,
        "up": max(amount("", "max-scale-up-rate"), 1.0),
        "down": max(amount("", "max-scale-down-rate"), 1.0),
        "delay": time("scale-down-delay"),
        "idle": window + max(keep, 0.0 if ahead else grace),
    }
    metric: dict[str, JSONValue] = {
        "kind": "requests" if kind == "rps" else "concurrency",
        "value": target,
    }
    return {**out, "scaling_metrics": [metric], "scaling_knative": settings}


def _by_hpa(kind: str, target: float | None) -> Facts:
    """Return the metric of a HorizontalPodAutoscaler that Knative makes."""
    if target is None:  # an autoscaler without metrics follows the CPU at 80%
        return {"scaling_metrics": [{"kind": "cpu_utilization", "value": 80.0}]}
    if kind == "memory":  # its figure is in MiB
        return {"scaling_metrics": [{"kind": "memory_average", "value": target / 1024}]}
    name = "cpu_utilization" if kind == "cpu" else "pods"
    metric: dict[str, JSONValue] = {"kind": name, "value": target}
    return {"scaling_metrics": [metric if kind == "cpu" else {**metric, "name": kind}]}
