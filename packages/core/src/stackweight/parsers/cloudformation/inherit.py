"""Fill in what a resource takes from another one it names.

An Auto Scaling group runs the instance type of its launch template, and a read replica has
the engine and storage of its source. The template says so once, on the other resource; the
price needs it on both. Each value copied is marked ``derived``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.models.graph import EdgeKind
from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.parsers.cloudformation.hooks import provider_launch_type
from stackweight.parsers.mapped.build import Built

__all__ = ["inherit"]

type Reader = Callable[[Resource], AttrValue | None]


@dataclass(frozen=True, slots=True)
class _Rule:
    """Attributes a type takes from what it refers to through one attribute."""

    type: str
    via: tuple[str, ...]
    target: str
    values: Mapping[str, Reader]


def _same(name: str) -> Reader:
    return lambda resource: resource.attributes.get(name)


def _plain(whole: AttrValue, value: JSONValue) -> AttrValue:
    """Return one part of an attribute; known although another part of it is not."""
    if isinstance(value, str) and "${" in value:
        return AttrValue.unknown(whole.reason or "unknown", whole.origin)
    return AttrValue(value=value, source=Source.CODE, origin=whole.origin)


def _root(key: str) -> Reader:
    """Read the root volume of a launch template: its first mapped device."""

    def read(resource: Resource) -> AttrValue | None:
        found = resource.attributes.get("block_device_mappings")
        blocks = found.value if found is not None else None
        for block in blocks if isinstance(blocks, list) else []:
            ebs = block.get("ebs") if isinstance(block, dict) else None
            if found is not None and isinstance(ebs, list) and ebs and isinstance(ebs[0], dict):
                return _plain(found, ebs[0][key]) if key in ebs[0] else None
        return None

    return read


def _root_block(resource: Resource) -> AttrValue | None:
    found = resource.attributes.get("block_device_mappings")
    size, kind = _root("volume_size")(resource), _root("volume_type")(resource)
    parts = {"volume_size": size, "volume_type": kind}
    block = {k: v.value for k, v in parts.items() if v is not None and not v.is_unknown}
    if found is None or not block:
        return None
    return AttrValue(value=[block], source=Source.CODE, origin=found.origin)


def _in_list(name: str) -> Reader:
    def read(resource: Resource) -> AttrValue | None:
        found = resource.attributes.get(name)
        if found is None or found.is_unknown:
            return found
        return found.model_copy(update={"value": [found.value]})

    return read


def _cluster_launch_type(resource: Resource) -> AttrValue | None:
    found = resource.attributes.get("default_capacity_provider_strategy")
    launch = provider_launch_type(found.value) if found is not None else None
    if found is None or launch is None:
        return None
    return AttrValue(value=launch, source=Source.CODE, origin=found.origin)


_MACHINE: Final = {n: _same(n) for n in ("instance_type", "operating_system")}
_DATABASE: Final = {
    n: _same(n)
    for n in (
        "engine",
        "engine_version",
        "allocated_storage",
        "storage_type",
        "iops",
        "storage_throughput",
    )
}
_ENGINE: Final = {n: _same(n) for n in ("engine", "engine_version")}
_TEMPLATE: Final = ("launch_template", "launch_configuration", "mixed_instances_policy")

_RULES: Final = (
    _Rule("aws_autoscaling_group", _TEMPLATE, "aws_launch_template", _MACHINE),
    _Rule("aws_autoscaling_group", _TEMPLATE, "aws_launch_configuration", _MACHINE),
    _Rule(
        "aws_instance",
        ("launch_template",),
        "aws_launch_template",
        {**_MACHINE, "root_block_device": _root_block},
    ),
    _Rule(
        "aws_eks_node_group",
        ("launch_template",),
        "aws_launch_template",
        {
            "instance_types": _in_list("instance_type"),
            "disk_size": _root("volume_size"),
            "disk_volume_type": _root("volume_type"),
        },
    ),
    _Rule("aws_db_instance", ("replicate_source_db",), "aws_db_instance", _DATABASE),
    _Rule("aws_rds_cluster_instance", ("cluster_identifier",), "aws_rds_cluster", _ENGINE),
    _Rule(
        "aws_ecs_service", ("cluster",), "aws_ecs_cluster", {"launch_type": _cluster_launch_type}
    ),
)


def inherit(built: Built) -> None:
    """Fill the attributes that :data:`_RULES` names and the template leaves unset."""
    _share_cluster_strategy(built)
    targets: dict[tuple[str, str], list[str]] = {}
    for edge in built.edges:
        if edge.kind is EdgeKind.REFERENCE and edge.attribute is not None:
            targets.setdefault((edge.source, edge.attribute), []).append(edge.target)
    by_type: dict[str, list[_Rule]] = {}
    for rule in _RULES:
        by_type.setdefault(rule.type, []).append(rule)
    records: dict[str, list[UnknownRecord]] = {}
    for record in built.unknowns:
        if record.address is not None:
            records.setdefault(record.address, []).append(record)
    for address, resource in list(built.resources.items()):
        if resource.type == "aws_autoscaling_group":
            _first_override(built, address)
        if resource.type == "aws_dynamodb_table" and "replica" in resource.attributes:
            _other_regions(built, address)
        for rule in by_type.get(resource.type, ()):
            for via in rule.via:
                for target in targets.get((address, via), ()):
                    if built.resources[target].type == rule.target:
                        found = _copy(built, address, target, rule)
                        # A parameter that fills the other's value fills this one's too.
                        built.unknowns.extend(
                            u.model_copy(update={"address": address})
                            for u in records.get(target, ())
                            if u.attribute in found
                        )


def _copy(built: Built, address: str, target: str, rule: _Rule) -> set[str]:
    """Copy what ``rule`` names and is not set, and return the names copied."""
    resource, source = built.resources[address], built.resources[target]
    found: dict[str, AttrValue] = {}
    for name, read in rule.values.items():
        value = None if name in resource.attributes else read(source)
        if value is not None:
            found[name] = (
                value
                if value.is_unknown
                else AttrValue(value=value.value, source=Source.DERIVED, origin=value.origin)
            )
    if found:
        built.resources[address] = resource.model_copy(
            update={"attributes": {**resource.attributes, **found}}
        )
    return set(found)


def _first_override(built: Built, address: str) -> None:
    """Take a mixed group's first instance type, saying that the others are left out."""
    resource = built.resources[address]
    policy = resource.attributes.get("mixed_instances_policy")
    types = _override_types(policy.value if policy is not None else None)
    if policy is None or not types or "instance_type" in resource.attributes:
        return
    others = f" of {len(types)} it may use" if len(types) > 1 else ""
    reason = f"priced on demand as {types[0]}, the first instance type{others}"
    value = AttrValue(value=types[0], source=Source.ASSUMED, reason=reason, origin=policy.origin)
    built.resources[address] = resource.model_copy(
        update={"attributes": {**resource.attributes, "instance_type": value}}
    )


def _override_types(policy: Any) -> list[str]:  # noqa: ANN401
    try:
        overrides = policy[0]["launch_template"][0]["override"]
    except (KeyError, IndexError, TypeError):
        return []
    found = [o.get("instance_type") for o in overrides if isinstance(o, dict)]
    return [t for t in found if isinstance(t, str) and "${" not in t]


def _other_regions(built: Built, address: str) -> None:
    """Leave a global table's own region out of its replicas, as Terraform writes them."""
    resource = built.resources[address]
    replicas, region = resource.attributes["replica"], resource.placement.region.value
    if not isinstance(replicas.value, list) or region is None:
        return
    others = [
        r for r in replicas.value if not isinstance(r, dict) or r.get("region_name") != region
    ]
    attributes = {k: v for k, v in resource.attributes.items() if k != "replica"}
    if others:
        attributes["replica"] = replicas.model_copy(update={"value": others})
    built.resources[address] = resource.model_copy(update={"attributes": attributes})


def _share_cluster_strategy(built: Built) -> None:
    """Give a cluster the capacity providers a separate association resource sets."""
    for edge in built.edges:
        source = built.resources[edge.source]
        target = built.resources.get(edge.target)
        if (
            source.type != "aws_ecs_cluster_capacity_providers"
            or target is None
            or target.type != "aws_ecs_cluster"
        ):
            continue
        name = "default_capacity_provider_strategy"
        value = source.attributes.get(name)
        if value is not None and name not in target.attributes:
            built.resources[edge.target] = target.model_copy(
                update={"attributes": {**target.attributes, name: value}}
            )
