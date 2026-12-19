"""Build resources for tests with little typing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import InventoryStats, ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source


def code(value: JSONValue) -> AttrValue:
    """An attribute written in code."""
    return AttrValue(value=value, source=Source.CODE)


def derived(value: JSONValue) -> AttrValue:
    """A value worked out from other resources."""
    return AttrValue(value=value, source=Source.DERIVED)


def make_resource(
    address: str,
    attributes: dict[str, Any] | None = None,
    *,
    region: str | None = "eu-west-1",
    zone: JSONValue = None,
    subnet: JSONValue = None,
    network: JSONValue = None,
    provider: str = "aws",
    **extra: Any,
) -> Resource:
    """Build a managed resource; plain attribute values are marked as code."""
    type_name = address.split(".")[-2]
    name = address.split(".")[-1].split("[")[0]
    attrs = {k: v if isinstance(v, AttrValue) else code(v) for k, v in (attributes or {}).items()}
    placement = Placement()
    updates: dict[str, AttrValue] = {}
    if region is not None:
        updates["region"] = AttrValue(value=region, source=Source.DEFAULT)
    for key, value in (("zone", zone), ("subnet_id", subnet), ("network_id", network)):
        if value is not None:
            updates[key] = value if isinstance(value, AttrValue) else derived(value)
    placement = placement.model_copy(update=updates)
    return Resource(
        address=address,
        provider=provider,
        type=type_name,
        name=name,
        attributes=attrs,
        placement=placement,
        **extra,
    )


def stack_of(resources: list[Resource], edges: list[Edge]) -> ParsedStack:
    """A Terraform stack holding ``resources`` and ``edges``."""
    return ParsedStack(
        schema_version="1.0",
        tool_version="0",
        stack_kind="terraform",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        resources=resources,
        edges=edges,
        unknowns=[],
        inventory=InventoryStats(files_total=1, files_parsed=1, files_skipped=0),
        warnings=[],
    )


def ref(source: str, target: str, attribute: str) -> Edge:
    """A reference edge."""
    return Edge(source=source, target=target, kind=EdgeKind.REFERENCE, attribute=attribute)
