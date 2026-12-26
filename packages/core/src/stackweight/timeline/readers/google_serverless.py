"""Cloud Run, its functions and workers, App Engine: instances for the requests and the CPU."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.kubernetes.quantities import parse_quantity
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.units import Serverless

__all__ = ["serverless_of_google"]

_MIB: Final = 1024 * 1024
_CPUS_OF: Final = (
    (128, 0.083), (256, 0.167), (512, 0.333), (1024, 0.583), (2048, 1.0), (4096, 2.0),
    (8192, 2.0), (16384, 4.0), (32768, 8.0),
)  # fmt: skip
"""CPUs a function gets with its memory in MiB, when it names none.

https://cloud.google.com/run/docs/configuring/services/memory-limits
"""
_FACTS: Final = ("run.target", "run.max_instances", "run.idle_s")


def _cpus_with(memory: float) -> float:
    """Return the CPUs that come with an amount of memory."""
    return next((cpus for size, cpus in _CPUS_OF if memory <= size * _MIB * 1.001), 8.0)


def _aim(given: object) -> float:
    found = number(given)
    return found if found is not None else value_of("run.target")


def _service(attrs: Mapping[str, Any]) -> Serverless:
    """Cloud Run services of the second version of the API."""
    template, whole = at(attrs, "template"), at(attrs, "scaling")
    limits = at(template, "containers", "resources", "limits")
    cpus = parse_quantity(at(limits, "cpu")) or 1.0
    own = at(template, "scaling")
    # Below one CPU an instance takes one request at a time unless the code says more.
    at_once = number(at(template, "max_instance_request_concurrency"))
    at_once = at_once or (80.0 if cpus >= 1 else 1.0)
    lows = [number(at(b, "min_instance_count")) or 0.0 for b in (own, whole)]
    highs = [n for b in (own, whole) if (n := number(at(b, "max_instance_count")))]
    low, high = max(lows), min(highs, default=value_of("run.max_instances"))
    fixed = number(at(whole, "manual_instance_count"))
    if text(at(whole, "scaling_mode")) == "MANUAL" and fixed is not None:
        low = high = max(fixed, 1.0)
    return Serverless(
        min(low, high),
        high,
        at_once,
        _aim(at(own, "concurrency_utilization")),
        _aim(at(own, "cpu_utilization")),
        vcpus=cpus,
        memory=parse_quantity(at(limits, "memory")),
        facts=_FACTS,
    )


def _first_service(attrs: Mapping[str, Any]) -> Serverless:
    """Cloud Run services of the first version, whose bounds are annotations."""
    notes = at(attrs, "template", "metadata", "annotations")
    spec = at(attrs, "template", "spec")
    limits = at(spec, "containers", "resources", "limits")
    cpus = parse_quantity(at(limits, "cpu")) or 1.0
    low = number(at(notes, "autoscaling.knative.dev/minScale")) or 0.0
    high = number(at(notes, "autoscaling.knative.dev/maxScale")) or value_of("run.max_instances")
    at_once = number(at(spec, "container_concurrency")) or (80.0 if cpus >= 1 else 1.0)
    memory = parse_quantity(at(limits, "memory"))
    aim = value_of("run.target")
    return Serverless(min(low, high), high, at_once, aim, vcpus=cpus, memory=memory, facts=_FACTS)


def _function(attrs: Mapping[str, Any]) -> Serverless:
    """Functions of the second generation, which run on Cloud Run."""
    config = at(attrs, "service_config")
    memory = parse_quantity(at(config, "available_memory")) or 256 * _MIB
    cpus = parse_quantity(at(config, "available_cpu")) or _cpus_with(memory)
    high = number(at(config, "max_instance_count")) or value_of("run.max_instances")
    low = min(number(at(config, "min_instance_count")) or 0.0, high)
    at_once = number(at(config, "max_instance_request_concurrency")) or 1.0
    # One request at a time leaves nothing to aim below: an instance is busy or it isn't.
    aim = value_of("run.target") if at_once > 1 else 1.0
    return Serverless(low, high, at_once, aim, vcpus=cpus, memory=memory, facts=_FACTS)


def _first_function(attrs: Mapping[str, Any]) -> Serverless:
    """Functions of the first generation: one request at a time."""
    memory = (number(attrs.get("available_memory_mb")) or 256.0) * _MIB
    high = number(attrs.get("max_instances")) or value_of("gcf1.max_instances")
    low = min(number(attrs.get("min_instances")) or 0.0, high)
    facts = ("gcf1.max_instances", "run.idle_s")
    return Serverless(low, high, 1.0, vcpus=_cpus_with(memory), memory=memory, facts=facts)


def _workers(attrs: Mapping[str, Any]) -> Serverless:
    """Cloud Run worker pools, which only follow their CPU, and only when they are told to."""
    whole = at(attrs, "scaling")
    limits = at(attrs, "template", "containers", "resources", "limits")
    cpus, memory = parse_quantity(at(limits, "cpu")) or 1.0, parse_quantity(at(limits, "memory"))
    low = high = max(number(at(whole, "manual_instance_count")) or 1.0, 1.0)
    if text(at(whole, "scaling_mode")) == "AUTOMATIC":
        high = number(at(whole, "max_instance_count")) or value_of("run.max_instances")
        low = min(number(at(whole, "min_instance_count")) or 0.0, high)
    share = _aim(at(whole, "cpu_scaling", "cpu_utilization"))
    return Serverless(low, high, _WORKERS, 0.0, share, vcpus=cpus, memory=memory, facts=_FACTS)


def _standard(attrs: Mapping[str, Any]) -> Serverless:
    """App Engine standard; one with manual scaling keeps its instances."""
    policy = at(attrs, "automatic_scaling")
    own = at(policy, "standard_scheduler_settings")
    fixed = number(at(attrs, "manual_scaling", "instances"))
    idle = number(at(policy, "min_idle_instances")) or 0.0
    low = fixed or number(at(own, "min_instances")) or idle
    high = fixed or number(at(attrs, "basic_scaling", "max_instances"))
    high = high or number(at(own, "max_instances")) or value_of("appengine.standard_most")
    at_once = number(at(policy, "max_concurrent_requests")) or value_of("appengine.at_once")
    usual = value_of("appengine.aim")
    aim = number(at(own, "target_throughput_utilization")) or usual
    cpu = number(at(own, "target_cpu_utilization")) or usual
    facts = ("appengine.standard_most", "appengine.at_once", "appengine.aim")
    return Serverless(min(low, high), high, at_once, aim, cpu, facts=facts)


_WORKERS: Final = 1000.0
"""Pieces of work a worker takes at once at the most; its CPU is what counts."""
_READERS: Final = {
    "google_cloud_run_v2_service": _service,
    "google_cloud_run_service": _first_service,
    "google_cloudfunctions2_function": _function,
    "google_cloudfunctions_function": _first_function,
    "google_cloud_run_v2_worker_pool": _workers,
    "google_app_engine_standard_app_version": _standard,
}


def serverless_of_google(address: str, links: Links) -> Serverless | None:
    """Return how Cloud Run or its functions run a resource, or None when it is no such thing."""
    reader = _READERS.get(links.graph.resources[address].type)
    return reader(links.attrs(address)) if reader is not None else None
