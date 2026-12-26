"""What the values of an environment would change about counts and scaling.

A stack is read with and without them, and the two results are compared. Only the settings that
say how many instances run are looked at, so nothing else of a value file is shown.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any, Final

from stackweight.models.parsed_stack import ParsedStack, ValueSet
from stackweight.models.resource import Resource

__all__ = ["SCALING_TYPE", "SIZES", "changed_sizes"]

SIZES: Final = frozenset(
    {"min_size", "max_size", "desired_size", "desired_capacity", "target_size", "size_count"}
    | {"min_capacity", "max_capacity", "desired_count", "replicas", "replica_count"}
    | {"min_replicas", "max_replicas", "min_replica_count", "max_replica_count"}
    | {"min_instances", "max_instances", "min_instance_count", "max_instance_count"}
    | {"instance_count", "instances", "worker_count", "number_of_workers", "num_nodes"}
    | {"node_count", "min_count", "max_count", "min_node_count", "max_node_count"}
    | {"total_min_node_count", "total_max_node_count", "initial_node_count", "minimum", "maximum"}
    | {"num_cache_nodes", "num_node_groups", "replicas_per_node_group", "shard_count"}
    | {"target_value", "auto_scaling_enabled", "enable_auto_scaling", "autoscaling_enabled"}
    | {"reserved_concurrent_executions", "maximum_concurrency", "max_scale", "min_scale"}
    | {"provisioned_concurrent_executions", "maximum_elastic_worker_count", "read_capacity"}
    | {"write_capacity", "maximum_instance_count", "minimum_instance_count"}
)
"""Settings that say how many instances there are, or may be."""
SCALING_TYPE: Final = re.compile(r"autoscal|scaling_policy|scaling_target|schedule|scaledobject")
"""Types of resources that change a number of instances."""
_GROUPS: Final = frozenset({"aws_autoscaling_group"})
_COUNTED: Final = re.compile(
    r"autoscaling_group|ecs_service|scale_set|service_plan|instance_group|deployment|stateful_set"
    r"|replica|rds_cluster|node_group|dynamodb|lambda|sagemaker|container_app"
)
"""Types whose number of instances another resource can change."""
_INDEX: Final = re.compile(r"\[[^\[\]]*\]$")
_DEEPEST: Final = 8
_MOST: Final = 50


def _leaves(name: str, value: Any, depth: int = 0) -> Iterator[tuple[str, Any]]:  # noqa: ANN401
    """Yield each setting of :data:`SIZES` in a value, by its path."""
    leaf = name.rpartition(".")[2]
    if isinstance(value, Mapping) and depth < _DEEPEST:
        for key, inner in value.items():
            yield from _leaves(f"{name}.{key}", inner, depth + 1)
    elif isinstance(value, list) and depth < _DEEPEST:
        for inner in value:
            yield from _leaves(name, inner, depth + 1)
    elif leaf in SIZES:
        yield name, value


def _sizes(resource: Resource) -> dict[str, str | None]:
    """Return a resource's sizes as text; ``None`` for one that is not known."""
    out: dict[str, str | None] = {}
    for name, attribute in resource.attributes.items():
        if attribute.is_unknown:
            if name in SIZES:
                out[name] = None
            continue
        for path, value in _leaves(name, attribute.value):
            out.setdefault(path, _shown(value))
    return out


def _shown(value: object) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return f"{value:g}" if abs(value) < 1e6 else str(value)
    if isinstance(value, str) and re.fullmatch(r"\d{1,9}(?:\.\d{1,6})?", value):
        return value
    return None


def _counts(stack: ParsedStack) -> Counter[str]:
    return Counter(_INDEX.sub("", r.address) for r in stack.resources if r.mode == "managed")


def _scaled(stack: ParsedStack) -> dict[str, str]:
    """Return what each scaling rule changes the number of, following a policy to its target."""
    types = {r.address: r.type for r in stack.resources if r.mode == "managed"}
    to: dict[str, list[str]] = {}
    for edge in stack.edges:
        to.setdefault(edge.source, []).append(edge.target)
    out: dict[str, str] = {}
    for address, kind in types.items():
        if not SCALING_TYPE.search(kind) or kind in _GROUPS:
            continue
        seen, waiting = {address}, [address]
        while waiting:
            step = waiting.pop(0)
            for target in to.get(step, ()):
                if target in seen or target not in types:
                    continue
                seen.add(target)
                scaling = SCALING_TYPE.search(types[target]) and types[target] not in _GROUPS
                if scaling and len(seen) < _MOST:
                    waiting.append(target)
                elif not scaling and _COUNTED.search(types[target]):
                    out.setdefault(address, target)
    return out


def changed_sizes(now: ParsedStack, then: ParsedStack) -> list[ValueSet]:
    """Return the counts and scaling settings that ``then`` has and ``now`` does not.

    Args:
        now: The stack as it is read.
        then: The same stack read with an environment's values.
    """
    out: list[ValueSet] = []
    before = {r.address: r for r in now.resources}
    had, has = _counts(now), _counts(then)
    scaled = _scaled(then)
    for address, count in sorted(has.items()):
        if had[address] and had[address] != count:
            out.append(ValueSet(address=address, attribute="count", value=str(count),
                                now=str(had[address])))  # fmt: skip
    for resource in then.resources:
        old = before.get(resource.address)
        if resource.mode != "managed":
            continue
        if old is None:
            if SCALING_TYPE.search(resource.type):
                out.append(ValueSet(address=resource.address, scales=scaled.get(resource.address)))
            continue
        if old.attributes == resource.attributes:
            continue
        sizes = _sizes(old)
        out += [
            ValueSet(
                address=resource.address,
                attribute=name,
                value=value,
                now=sizes.get(name),
                scales=scaled.get(resource.address),
            )
            for name, value in _sizes(resource).items()
            if value is not None and value != sizes.get(name)
        ]
    return out[:_MOST]
