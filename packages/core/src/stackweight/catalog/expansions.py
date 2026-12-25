"""Add derived resources that a configuration implies but the code never names.

Examples: the standby of a multi-AZ database, one load balancer node per zone, an
instance's root volume. Each derived resource:

- has the address ``<parent>#<name_suffix>``, or ``<parent>#<name_suffix>["<zone>"]`` when the
  rule places one node per zone;
- records its parent in ``derived_from`` and is linked to it by a ``derived`` edge;
- copies the parent's attributes marked ``derived`` (unknown ones stay unknown);
- is ``conditional`` when the rule's condition cannot be decided.

Whether a derived node is priced by its own cost model or carried by the parent's is part of
its rule; :func:`expansion_rule_for` finds the rule again for the estimate engine.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from stackweight.catalog.activation import resource_activation
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import ExpansionRule
from stackweight.expr import ExpressionError
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["COST_CARRIED_BY_PARENT", "apply_expansions", "cost_carrier", "expansion_rule_for"]

COST_CARRIED_BY_PARENT: Final = "cost carried by parent"
"""Reason given for a derived resource whose rule sets ``cost: parent``."""

_PROVIDER_PLACED: Final = "placed by the provider"


def apply_expansions(
    resources: Sequence[Resource],
    catalog: Catalog,
    zones_by_region: Mapping[str, list[str]],
) -> tuple[list[Resource], list[Edge]]:
    """Return the derived resources and ``derived`` edges the catalog's rules imply.

    Args:
        resources: Every resource of the stack. Data sources and resources that are already
            derived are not expanded; the others are looked up as subnets for per-zone rules.
        catalog: The catalog holding the expansion rules.
        zones_by_region: The zones known in each region, used to place a node in a zone
            other than its parent's.

    Returns:
        The derived resources and the edges from each parent to its derived resources, in
        the order of ``resources`` and then of the rules.
    """
    by_address = {r.address: r for r in resources}
    derived: list[Resource] = []
    edges: list[Edge] = []
    copies: dict[int, AttrValue] = {}
    for parent in resources:
        if parent.mode != "managed" or parent.derived_from is not None:
            continue
        rules = catalog.expansions(parent.type)
        activation = resource_activation(parent) if rules else {}
        for rule in rules:
            applies = _condition(rule, activation)
            if applies is False:
                continue
            conditional = parent.conditional or applies is None
            for suffix, placement in _placements(rule, parent, by_address, zones_by_region):
                node = _derived(parent, rule, suffix, placement, copies, conditional=conditional)
                derived.append(node)
                edges.append(
                    Edge(source=parent.address, target=node.address, kind=EdgeKind.DERIVED)
                )
    return derived, edges


def expansion_rule_for(resource: Resource, catalog: Catalog) -> ExpansionRule | None:
    """Return the rule that produced a derived resource, or ``None`` for other resources."""
    if resource.derived_from is None or "#" not in resource.address:
        return None
    suffix = resource.address.rsplit("#", 1)[1].split("[", 1)[0]
    for located in catalog.content.expansions:
        rule = located.item
        if rule.derived_type == resource.type and rule.name_suffix == suffix:
            return rule
    return None


def cost_carrier(
    resource: Resource, resources: Mapping[str, Resource], catalog: Catalog
) -> str | None:
    """Return the parent's address when the parent's cost model prices ``resource``.

    That is the case for a derived resource whose expansion rule, found from the parent's
    type, the derived type and the name suffix, sets ``cost: parent``. Per-zone nodes
    (``<parent>#node["eu-west-1a"]``) match their rule by the suffix before the zone key.

    Args:
        resource: Any resource.
        resources: Every resource of the graph by address, to find the parent.
        catalog: The catalog holding the expansion rules.

    Returns:
        The parent address, or ``None`` when the resource is priced on its own.
    """
    if resource.derived_from is None or "#" not in resource.address:
        return None
    parent = resources.get(resource.derived_from)
    if parent is None:
        return None
    suffix = resource.address.rsplit("#", 1)[1].split("[", 1)[0]
    for rule in catalog.expansions(parent.type):
        if rule.derived_type == resource.type and rule.name_suffix == suffix:
            return parent.address if rule.cost == "parent" else None
    return None


def _condition(rule: ExpansionRule, activation: Mapping[str, object]) -> bool | None:
    """``True`` or ``False``, or ``None`` when the condition cannot be decided."""
    try:
        result = cached_expression(rule.when).evaluate(activation)
    except ExpressionError:
        return None
    if isinstance(result, Unknown):
        return None
    return result is True


def _placements(
    rule: ExpansionRule,
    parent: Resource,
    by_address: Mapping[str, Resource],
    zones_by_region: Mapping[str, list[str]],
) -> list[tuple[str, Placement]]:
    base = parent.placement
    region = _derived_value(base.region)
    network = _derived_value(base.network_id)
    common = {"region": region, "network_id": network}
    if rule.placement == "same":
        zone, subnet = _derived_value(base.zone), _derived_value(base.subnet_id)
        return [("", Placement(**common, zone=zone, subnet_id=subnet))]
    unplaced = AttrValue.unknown(_PROVIDER_PLACED)
    if rule.placement == "other_zone":
        zone = _other_zone(base.zone, base.region, zones_by_region)
        return [("", Placement(**common, zone=zone, subnet_id=unplaced))]
    per_zone = _subnets_by_zone(parent, by_address)
    if not per_zone:
        zone = base.zone if base.zone.is_unknown else unplaced
        return [("", Placement(**common, zone=zone, subnet_id=unplaced))]
    out = []
    for zone_name, subnets in per_zone.items():
        in_zone = unplaced
        if subnets:
            value: JSONValue = subnets[0] if len(subnets) == 1 else list(subnets)
            in_zone = AttrValue(value=value, source=Source.DERIVED)
        zone = AttrValue(value=zone_name, source=Source.DERIVED)
        out.append((f'["{zone_name}"]', Placement(**common, zone=zone, subnet_id=in_zone)))
    return out


def _subnets_by_zone(parent: Resource, by_address: Mapping[str, Resource]) -> dict[str, list[str]]:
    """Zones of the parent's subnets, each with its subnets; empty when not known."""
    subnet_ids = _strings(parent.placement.subnet_id)
    subnets = [by_address.get(s) for s in subnet_ids]
    if subnet_ids and all(s is not None for s in subnets):
        out: dict[str, list[str]] = {}
        for address, subnet in zip(subnet_ids, subnets, strict=True):
            zones = _strings(subnet.placement.zone) if subnet is not None else []
            if len(zones) != 1:
                break
            out.setdefault(zones[0], []).append(address)
        else:
            return dict(sorted(out.items()))
    zones = _strings(parent.placement.zone)
    return {z: [] for z in sorted(set(zones))}


def _other_zone(
    zone: AttrValue, region: AttrValue, zones_by_region: Mapping[str, list[str]]
) -> AttrValue:
    if zone.is_unknown:
        return zone
    if isinstance(zone.value, list):
        return _derived_value(zone)
    region_name = region.value if isinstance(region.value, str) else None
    if region_name is None:
        return AttrValue.unknown("region not known")
    others = sorted(z for z in zones_by_region.get(region_name, []) if z != zone.value)
    if not others:
        return AttrValue.unknown(f"no other zone known in {region_name}")
    value: JSONValue = others[0] if len(others) == 1 else list(others)
    return AttrValue(value=value, source=Source.DERIVED)


def _derived(
    parent: Resource,
    rule: ExpansionRule,
    key: str,
    placement: Placement,
    copies: dict[int, AttrValue],
    *,
    conditional: bool,
) -> Resource:
    """Return the derived node. ``copies`` holds the derived copy of each value by its id.

    The nodes of one parent, and parents with the same provider defaults, share values. The
    parents keep every value alive while ``copies`` is in use, so an id names one value.
    """
    attributes: dict[str, AttrValue] = {}
    for name, value in parent.attributes.items():
        copied = copies.get(id(value))
        if copied is None:
            copied = copies[id(value)] = _derived_value(value)
        attributes[name] = copied
    return Resource(
        address=f"{parent.address}#{rule.name_suffix}{key}",
        provider=parent.provider,
        type=rule.derived_type,
        name=f"{parent.name}#{rule.name_suffix}",
        attributes=attributes,
        placement=placement,
        conditional=conditional,
        derived_from=parent.address,
        source_ref=parent.source_ref,
    )


def _derived_value(value: AttrValue) -> AttrValue:
    if value.is_unknown:
        return value
    return AttrValue(value=value.value, source=Source.DERIVED, origin=value.origin)


def _strings(value: AttrValue) -> list[str]:
    if value.is_unknown:
        return []
    if isinstance(value.value, str):
        return [value.value]
    if isinstance(value.value, list):
        return [v for v in value.value if isinstance(v, str)]
    return []
