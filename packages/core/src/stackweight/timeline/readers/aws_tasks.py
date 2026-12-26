"""The machines that a service's capacity provider scales, read from the code."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from stackweight.timeline.capacity_provider import ManagedScaling
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.parts import blocks, bounds

__all__ = ["Machine", "managed_group", "managed_scaling"]

_PROVIDER = "aws_ecs_capacity_provider"


@dataclass(frozen=True, slots=True)
class Machine:
    """One instance of the group: its CPUs, its bytes of memory and when it is ready."""

    vcpus: float | None
    memory: float | None
    instances: float
    ready_after: float


def _strategy(service: str, links: Links) -> tuple[list[str], list[Mapping[str, Any]]]:
    """Return who may set the capacity providers of a service, and their entries."""
    own = blocks(links.attrs(service), "capacity_provider_strategy")
    if own:
        return [service], own
    key = "default_capacity_provider_strategy"
    for cluster in links.used_by(service, "aws_ecs_cluster"):
        holders = [cluster, *links.users_of(cluster, "aws_ecs_cluster_capacity_providers")]
        found = next((f for h in holders if (f := blocks(links.attrs(h), key))), None)
        if found is not None:
            return holders, found
    return [], []


def managed_group(service: str, links: Links) -> tuple[str, str] | None:
    """Return the capacity provider that scales a service's machines, and its group.

    Of several the one with the most weight is taken. None when the machines are Fargate's or
    nobody scales them.
    """
    if text(links.attrs(service).get("launch_type")) == "FARGATE":
        return None
    holders, entries = _strategy(service, links)
    near = [p for holder in holders for p in links.used_by(holder, _PROVIDER)]
    named = links.by_text(_PROVIDER, "name")
    best: tuple[float, str] | None = None
    for entry in entries:
        name = text(entry.get("capacity_provider"))
        found = named.get(name, []) if name is not None else near
        if name is not None and not found and not name.startswith("FARGATE"):
            found = near
        weight = number(entry.get("weight")) or number(entry.get("base")) or 0.0
        if found and (best is None or weight > best[0]):
            best = weight, found[0]
    if best is None:
        return None
    groups = links.used_by(best[1], "aws_autoscaling_group")
    managed = at(links.attrs(best[1]), "auto_scaling_group_provider", "managed_scaling")
    if not groups or text(at(managed, "status")) != "ENABLED":
        return None
    return best[1], groups[0]


def managed_scaling(
    service: str, links: Links, machine: Machine, vcpus: float | None, memory: float | None
) -> ManagedScaling | str | None:
    """Return the machines under a service, why they can't be followed, or None without any.

    Args:
        service: The service.
        links: The graph's references.
        machine: An instance of its group.
        vcpus: CPUs that one task reserves.
        memory: Bytes of memory that one task reserves.
    """
    found = managed_group(service, links)
    if found is None:
        return None
    provider, group = found
    own = links.attrs(group)
    limits = bounds(own.get("min_size"), own.get("max_size"))
    if limits is None:
        return f"how many instances {group} may have is not known"
    fits: list[float] = []
    if vcpus and machine.vcpus:
        fits.append(machine.vcpus / vcpus)
    if memory and machine.memory:
        fits.append(machine.memory * value_of("ecs.registered_memory") / memory)
    if not fits:
        return f"the size of a task or of an instance of {group} is not known"
    per_host = math.floor(min(fits) + 1e-6)
    if per_host < 1:
        return f"no task fits on an instance of {group}"
    managed = at(links.attrs(provider), "auto_scaling_group_provider", "managed_scaling")
    target = number(at(managed, "target_capacity")) or 100.0
    warm_up = number(at(managed, "instance_warmup_period"))
    return ManagedScaling(
        group,
        min(max(machine.instances, limits[0]), limits[1]),
        *limits,
        per_host=float(per_host),
        ready_after=machine.ready_after,
        target=min(max(target, 1.0), 100.0) / 100,
        least_step=number(at(managed, "minimum_scaling_step_size")) or 1.0,
        most_step=number(at(managed, "maximum_scaling_step_size")) or 10_000.0,
        warm_up=warm_up if warm_up is not None else value_of("ecs.managed_warm_up_s"),
    )
