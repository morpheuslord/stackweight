"""Applying a scenario to a parsed stack (design section 11).

The steps, in order:

1. Added resources join the stack with the ``added.`` address prefix; their attributes are
   marked ``override``.
2. Fills: variable fills set every attribute whose unknown record names that variable in
   ``variable`` (records that only list it in ``depends_on_vars`` are left alone), then
   attribute fills. A ``count`` fill resizes a group: on a placeholder instance
   (``aws_instance.api[*]``) it creates ``[0]`` to ``[n-1]``.
3. Overrides, the same way; a ``count`` override on a group's base address resizes it.
4. The graph is built (catalog defaults, edges, expansions). Fills and overrides for
   addresses that exist only after expansion (``aws_db_instance.main#standby``) are applied
   to the built graph.
5. Toggles switched off give the excluded set.

Every value a scenario sets has the source ``override``. An address that matches nothing,
or a count that is not a whole number, raises :class:`ScenarioError`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping
from typing import Final

from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.graph.services import with_services
from stackweight.load.services_schema import ServiceDef
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import ParsedStack, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.parsers.terraform.variables import NO_VALUE
from stackweight.scenario.model import ADDED_PREFIX, Scenario, ScenarioError

__all__ = ["apply_scenario"]

_INDEX: Final = re.compile(r"^(?P<base>.+)\[(?P<key>[^\[\]]+)\]$")
_PLACEMENT_FIELDS: Final = frozenset({"region", "zone", "network_id", "subnet_id"})
_PLACEHOLDER: Final = "*"

type _Changes = dict[str, dict[str, JSONValue]]


def _base(address: str) -> str:
    match = _INDEX.match(address)
    return match.group("base") if match else address


def _members(resources: Mapping[str, Resource], base: str) -> dict[str, str]:
    """Return ``{address: index key}`` for every instance of ``base``."""
    found: dict[str, str] = {}
    for address in resources:
        match = _INDEX.match(address)
        if match and match.group("base") == base:
            found[address] = match.group("key")
    return found


def _targets(resources: Mapping[str, Resource], address: str) -> list[str]:
    """Return the addresses a scenario key names: itself, or every instance of a group."""
    if address in resources:
        return [address]
    return sorted(_members(resources, _base(address)))


def _set(resource: Resource, attribute: str, value: JSONValue) -> Resource:
    attr = AttrValue(value=value, source=Source.OVERRIDE)
    field = attribute.removeprefix("placement.")
    if attribute.startswith("placement.") and field in _PLACEMENT_FIELDS:
        placement = resource.placement.model_copy(update={field: attr})
        return resource.model_copy(update={"placement": placement})
    return resource.model_copy(update={"attributes": {**resource.attributes, attribute: attr}})


def _count(value: JSONValue, address: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float) or value != int(value):
        msg = f"count for {address} must be a whole number, got {value!r}"
        raise ScenarioError(msg)
    if value < 0:
        msg = f"count for {address} must not be negative"
        raise ScenarioError(msg)
    return int(value)


def _resize(resources: dict[str, Resource], edges: list[Edge], address: str, n: int) -> None:
    base = _base(address)
    members = _members(resources, base)
    if not members:
        msg = f"no resource group at {address}"
        raise ScenarioError(msg)
    keys = {k for k in members.values() if k != _PLACEHOLDER}
    if any(not k.isdigit() for k in keys):
        msg = f"{base} is keyed by name (for_each); set its keys in the code instead"
        raise ScenarioError(msg)
    placeholder = f"{base}[{_PLACEHOLDER}]"
    template = placeholder if placeholder in members else f"{base}[{max(int(k) for k in keys)}]"
    wanted = [f"{base}[{i}]" for i in range(n)]
    source = resources[template]
    added = [a for a in wanted if a not in resources]
    for new in added:
        resources[new] = source.model_copy(update={"address": new})
    for edge in [e for e in edges if template in (e.source, e.target)]:
        for new in added:
            edges.append(
                edge.model_copy(
                    update={
                        "source": new if edge.source == template else edge.source,
                        "target": new if edge.target == template else edge.target,
                    }
                )
            )
    gone = set(members) - set(wanted)
    for old in gone:
        del resources[old]
    edges[:] = [e for e in edges if e.source not in gone and e.target not in gone]


def _fills(stack: ParsedStack, scenario: Scenario) -> _Changes:
    fills: _Changes = {}
    for record in stack.unknowns:
        variable = record.variable
        if variable is None or variable not in scenario.variable_fills:
            continue
        if record.attribute is None:
            continue
        addresses = (
            [record.address] if record.address is not None else _without_region(stack, record)
        )
        for address in addresses:
            fills.setdefault(address, {})[record.attribute] = scenario.variable_fills[variable]
    for variable, value in scenario.variable_fills.items():
        # A region is asked of nobody but the provider block, so no record names a resource.
        for resource in stack.resources:
            region = resource.placement.region
            if region.is_unknown and region.reason == NO_VALUE + variable:
                fills.setdefault(resource.address, {}).setdefault("placement.region", value)
    for address, values in scenario.attribute_fills.items():
        fills.setdefault(address, {}).update(values)
    return fills


def _without_region(stack: ParsedStack, record: UnknownRecord) -> list[str]:
    """Return the resources that one record for the whole stack's region speaks for."""
    if record.attribute != "placement.region":
        return []
    return [
        r.address
        for r in stack.resources
        if r.placement.region.is_unknown and r.placement.region.reason == record.reason
    ]


def _apply_counts(resources: dict[str, Resource], edges: list[Edge], changes: _Changes) -> None:
    for address in sorted(changes):
        if "count" in changes[address]:
            _resize(resources, edges, address, _count(changes[address]["count"], address))


def _apply_values(resources: MutableMapping[str, Resource], changes: _Changes) -> _Changes:
    """Set every non-count value; return the changes whose address matched nothing."""
    missing: _Changes = {}
    for address in sorted(changes):
        values = {k: v for k, v in changes[address].items() if k != "count"}
        if not values:
            continue
        targets = _targets(resources, address)
        if not targets:
            missing[address] = values
            continue
        for target in targets:
            resource = resources[target]
            for attribute, value in sorted(values.items()):
                resource = _set(resource, attribute, value)
            resources[target] = resource
    return missing


def _added(scenario: Scenario, resources: dict[str, Resource]) -> None:
    for resource in scenario.added_resources:
        address = resource.address
        if not address.startswith(ADDED_PREFIX):
            address = ADDED_PREFIX + address
        if address in resources:
            msg = f"an added resource already has the address {address}"
            raise ScenarioError(msg)
        attributes = {
            name: AttrValue(value=attr.value, source=Source.OVERRIDE)
            for name, attr in resource.attributes.items()
        }
        resources[address] = resource.model_copy(
            update={"address": address, "attributes": attributes}
        )


def apply_scenario(
    stack: ParsedStack,
    scenario: Scenario,
    catalog: Catalog,
    services: Mapping[str, ServiceDef] | None = None,
) -> tuple[StackGraph, frozenset[str]]:
    """Apply ``scenario`` to ``stack`` and build the graph; see the module docstring.

    Args:
        stack: The parsed stack; it is not changed.
        scenario: The scenario.
        catalog: Supplies defaults, edge rules and expansions for the graph.
        services: Services outside the stack that the load definitions name; they join the
            graph and can be switched off like any resource.

    Returns:
        The graph and the addresses switched off.

    Raises:
        ScenarioError: When an override, fill or toggle names no resource, or a count is not
            a whole number.
    """
    resources = {r.address: r for r in stack.resources}
    edges = list(stack.edges)
    _added(scenario, resources)
    fills = _fills(stack, scenario)
    overrides: _Changes = {a: dict(v) for a, v in scenario.overrides.items()}
    _apply_counts(resources, edges, fills)
    _apply_counts(resources, edges, overrides)
    late_fills = _apply_values(resources, fills)
    late_overrides = _apply_values(resources, overrides)
    changed = stack.model_copy(update={"resources": list(resources.values()), "edges": edges})
    graph = with_services(build_graph(changed, catalog), services or {}, catalog)
    for late in (late_fills, late_overrides):
        missing = _apply_values(graph.resources, late)
        if missing:
            msg = f"no resource at {', '.join(sorted(missing))}"
            raise ScenarioError(msg)
    excluded: set[str] = set()
    for address, on in sorted(scenario.toggles.items()):
        targets = _targets(graph.resources, address)
        if not targets:
            msg = f"no resource at {address} to toggle"
            raise ScenarioError(msg)
        if not on:
            excluded.update(targets)
    return graph, frozenset(excluded)
