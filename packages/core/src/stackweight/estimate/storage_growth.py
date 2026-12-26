"""Disks that grow by themselves when they fill up, at the size they have for what is stored.

RDS adds storage to an instance with ``max_allocated_storage`` once a tenth of it or less is free,
and MSK to its brokers once their use reaches the target of their policy. Both add 10 GiB or a tenth
of what there is, whichever is more, and neither ever gives any back. A disk that is large enough
for what the usage figures store keeps the size in the code.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from stackweight.catalog.activation import plain_attributes
from stackweight.estimate.derived import STORED_KEY
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.graph.broker_storage import STORAGE_MOST, STORAGE_TARGET
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["grown_disks", "grown_to"]

_GIB: Final = 1024.0**3
_LEAST_GIB: Final = 10.0
"""https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIOPS.Autoscaling.html and
https://docs.aws.amazon.com/msk/latest/developerguide/msk-autoexpand-details.html"""
_SHARE: Final = 0.1
_RDS_FULL: Final = 0.9
_VOLUME: Final = ("broker_node_group_info", "storage_info", "ebs_storage_info", "volume_size")


def grown_to(size: float, stored: float, full: float, most: float) -> float:
    """Return the size of a disk after it has grown for what it stores, in GiB.

    Args:
        size: Its size in the code.
        stored: What is on it.
        full: The share in use at which it grows.
        most: The size it never passes.
    """
    while size < most and stored >= full * size:
        size = min(size + max(_LEAST_GIB, math.ceil(size * _SHARE)), most)
    return size


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _at(value: object, path: tuple[str, ...]) -> object:
    for key in path:
        if isinstance(value, list):
            value = value[0] if value else None
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _put(value: JSONValue, path: tuple[str, ...], size: float) -> JSONValue:
    if not path:
        return size
    if isinstance(value, list):
        return [_put(value[0], path, size), *value[1:]]
    if isinstance(value, dict):
        return {**value, path[0]: _put(value[path[0]], path[1:], size)}
    return value


def _grown(resource: Resource, stored: float) -> Resource | None:
    attrs: dict[str, Any] = plain_attributes(resource.attributes)
    path: tuple[str, ...]
    if resource.type == "aws_db_instance":
        name, path, full = "allocated_storage", ("allocated_storage",), _RDS_FULL
        most = _number(attrs.get("max_allocated_storage"))
    else:
        name, path = _VOLUME[0], _VOLUME
        most, wanted = _number(attrs.get(STORAGE_MOST)), _number(attrs.get(STORAGE_TARGET))
        brokers = _number(attrs.get("number_of_broker_nodes"))
        if not wanted or not brokers:
            return None
        full, stored = wanted / 100, stored / brokers
    size = _number(_at(attrs, path))
    if size is None or most is None or size <= 0 or full <= 0:
        return None
    grown = grown_to(size, stored / _GIB, full, most)
    if grown <= size:
        return None
    reason = f"it grew from {size:g} GiB for the {stored / _GIB:,.0f} GiB on it"
    old = resource.attributes[name]
    changed = AttrValue(
        value=_put(old.value, path[1:], grown), source=Source.DERIVED, reason=reason
    )
    return resource.model_copy(update={"attributes": {**resource.attributes, name: changed}})


def grown_disks(graph: EstimateGraph, usage: UsageMap) -> dict[str, Resource]:
    """Return the resources whose disks are larger than in the code, by address.

    Args:
        graph: The stack.
        usage: The monthly usage with the bytes stored on average.
    """
    out: dict[str, Resource] = {}
    for address, figures in usage.items():
        resource = graph.resources.get(address)
        if resource is None or resource.type not in ("aws_db_instance", "aws_msk_cluster"):
            continue
        stored = _number(figures.get(STORED_KEY))
        grown = _grown(resource, stored) if stored else None
        if grown is not None:
            out[address] = grown
    return out
