"""Work out where a resource is placed: region, zone, network and subnet.

Values come from the resource's own arguments. When an argument is a reference to another
resource, the placement records that resource's address (marked ``derived``), so the graph can
group resources by subnet and network before any cloud lookup. A resource with no zone or
network argument inherits them from the subnet it references.
"""

from __future__ import annotations

from collections.abc import Mapping

from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source

SUBNET_KEYS = (
    "subnet_id",
    "subnet_ids",
    "subnetwork",
    "subnets",
    "vpc_zone_identifier",
    "delegated_subnet_id",
)
NETWORK_KEYS = (
    "vpc_id",
    "network",
    "virtual_network_name",
    "virtual_network_id",
    "private_network",
)
ZONE_KEYS = ("availability_zone", "zone", "zones")


def build_placement(
    region: AttrValue,
    attributes: Mapping[str, AttrValue],
    ref_targets: Mapping[str, list[str]],
    resources: Mapping[str, Resource],
) -> Placement:
    """Return the placement of one resource instance.

    Args:
        region: the region from the provider rules.
        attributes: the instance's evaluated attributes.
        ref_targets: resource addresses referenced per attribute path (``subnet_id``,
            ``network_interface.subnetwork``).
        resources: resources built so far, used to inherit zone, network and region.
    """
    subnet = _pick(SUBNET_KEYS, attributes, ref_targets)
    network = _pick(NETWORK_KEYS, attributes, ref_targets)
    zone = _own_zone(attributes)
    parents = [resources[a] for a in _addresses(subnet) if a in resources]
    if zone is None:
        zone = _inherit([p.placement.zone for p in parents])
    if network is None:
        network = _inherit([p.placement.network_id for p in parents])
    if region.is_unknown:
        region = _inherit_region(ref_targets, resources) or region
    placement = Placement(region=region)
    return placement.model_copy(
        update={
            k: v
            for k, v in (("zone", zone), ("network_id", network), ("subnet_id", subnet))
            if v is not None
        }
    )


def _pick(
    keys: tuple[str, ...], attributes: Mapping[str, AttrValue], ref_targets: Mapping[str, list[str]]
) -> AttrValue | None:
    for path in _paths(keys, attributes):
        targets = ref_targets.get(path)
        attr = _lookup(path, attributes)
        if targets:
            value: JSONValue = targets[0] if len(targets) == 1 else list(targets)
            origin = attr.origin if attr is not None else None
            return AttrValue(value=value, source=Source.DERIVED, origin=origin)
        if attr is not None:
            return attr
    return None


def _paths(keys: tuple[str, ...], attributes: Mapping[str, AttrValue]) -> list[str]:
    """Top-level keys first, then the same keys inside nested blocks (first block of each)."""
    found = [k for k in keys if k in attributes]
    for name, attr in attributes.items():
        found.extend(f"{name}.{p}" for p in _inner_paths(keys, attr.value))
    return found


def _inner_paths(keys: tuple[str, ...], value: JSONValue) -> list[str]:
    first = value[0] if isinstance(value, list) and value else None
    if not isinstance(first, dict):
        return []
    found = [k for k in keys if k in first]
    for name, inner in first.items():
        found.extend(f"{name}.{p}" for p in _inner_paths(keys, inner))
    return found


def _lookup(path: str, attributes: Mapping[str, AttrValue]) -> AttrValue | None:
    head, *rest = path.split(".")
    attr = attributes.get(head)
    if attr is None or not rest:
        return attr
    value: JSONValue = attr.value
    for key in rest:
        first = value[0] if isinstance(value, list) and value else None
        value = first.get(key) if isinstance(first, dict) else None
    return AttrValue(value=value, source=attr.source, reason=attr.reason, origin=attr.origin)


def _own_zone(attributes: Mapping[str, AttrValue]) -> AttrValue | None:
    for key in ZONE_KEYS:
        if key in attributes:
            return attributes[key]
    return None


def _addresses(value: AttrValue | None) -> list[str]:
    if value is None or value.source is not Source.DERIVED:
        return []
    if isinstance(value.value, str):
        return [value.value]
    if isinstance(value.value, list):
        return [v for v in value.value if isinstance(v, str)]
    return []  # pragma: no cover  # derived values are addresses


def _inherit(values: list[AttrValue]) -> AttrValue | None:
    known = [v for v in values if not v.is_unknown]
    if not known or len(known) != len(values):
        return None
    distinct: list[JSONValue] = []
    for v in known:
        if v.value not in distinct:
            distinct.append(v.value)
    value = distinct[0] if len(distinct) == 1 else distinct
    return AttrValue(value=value, source=Source.DERIVED, origin=known[0].origin)


def _inherit_region(
    ref_targets: Mapping[str, list[str]], resources: Mapping[str, Resource]
) -> AttrValue | None:
    ordered = sorted(ref_targets, key=lambda k: (k != "resource_group_name", k))
    for key in ordered:
        for address in ref_targets[key]:
            parent = resources.get(address)
            if parent is not None and not parent.placement.region.is_unknown:
                region = parent.placement.region
                return AttrValue(value=region.value, source=Source.DERIVED, origin=region.origin)
    return None
