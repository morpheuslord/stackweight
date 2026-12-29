"""Build the resource graph the engines and the diagram work on.

:func:`build_graph` takes a parsed stack and the catalog and:

1. copies attributes written on another resource, such as an autoscaling group's instance
   type from its launch template (:mod:`stackweight.graph.links`), applies provider defaults
   to every managed resource, and fills in the plain attributes hosted platforms' cost models
   read (:mod:`stackweight.graph.platforms`);
2. adds an edge of the catalog's kind for every reference edge whose attribute an edge rule
   names (the reference edge stays);
3. resolves zone and network placement through edge rules with ``placement_from``: a
   resource whose zone is unknown takes the zones of the resources it references through
   that attribute, read from the target's ``placement_from`` attribute or, when the target
   has none, from the target's own placement. Chains (instance to subnet group to subnets)
   resolve over several passes;
4. joins Kubernetes objects to their cluster and adds what its cloud creates for them
   (:mod:`stackweight.kubernetes.bind`);
5. adds the derived resources and edges of the catalog's expansion rules;
6. adds a node for each service outside the stack that the application's settings name
   (:mod:`stackweight.graph.outside`), and finds the gateway each resource's traffic to the
   internet goes through (:mod:`stackweight.graph.gateways`).

The result is deterministic: resources are keyed in address order and edges are sorted.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict

from stackweight.catalog.defaults import apply_defaults
from stackweight.catalog.expansions import apply_expansions
from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import EdgeRule
from stackweight.graph.access_accounts import access_accounts, with_access_client
from stackweight.graph.balancer_rules import count_balancer_rules
from stackweight.graph.broker_storage import with_storage_policies
from stackweight.graph.gateways import internet_gateways
from stackweight.graph.links import apply_links
from stackweight.graph.listener_rules import count_listener_rules
from stackweight.graph.outside import outside_hosts
from stackweight.graph.platforms import complete_platform
from stackweight.graph.ready_functions import with_ready_functions
from stackweight.graph.ways import WayOut, ways_out
from stackweight.kubernetes.bind import bind_clusters
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.left_out import LeftOut, left_out
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource, with_region_code
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["StackGraph", "build_graph", "known_strings"]

_MAX_PASSES: Final = 16


class StackGraph(BaseModel):
    """Resources by address and the edges between them.

    Attributes:
        resources: Every resource, derived ones included, keyed by address.
        edges: Reference, catalog and derived edges.
        zonal_types: Types the catalog places in a zone through a ``placement`` edge rule;
            the grouping uses it to tell a zone that is not known from a resource that has
            no zone.
        gateways: The NAT gateways a resource's traffic to the internet goes through, for
            the resources that use one.
        ways: How the traffic of each resource in a subnet of AWS or Azure leaves its network.
        left_out: What the code asks for that is no resource here, since it was not read or is
            not known; no figure holds it.
    """

    model_config = ConfigDict(extra="forbid")

    resources: dict[str, Resource]
    edges: list[Edge]
    zonal_types: list[str] = []
    gateways: dict[str, list[str]] = {}
    ways: dict[str, WayOut] = {}
    left_out: list[LeftOut] = []

    def neighbours(self, address: str, kind: EdgeKind | None = None) -> list[str]:
        """Return the addresses joined to ``address`` by an edge in either direction.

        Args:
            address: The resource address.
            kind: Only follow edges of this kind; every kind when ``None``.

        Returns:
            Distinct addresses, sorted.
        """
        found: set[str] = set()
        for edge in self.edges:
            if kind is not None and edge.kind is not kind:
                continue
            if edge.source == address:
                found.add(edge.target)
            elif edge.target == address:
                found.add(edge.source)
        return sorted(found)

    def zones_of(self, address: str) -> list[str]:
        """Return the known zones of a resource; several for one that spans zones."""
        resource = self.resources.get(address)
        return [] if resource is None else known_strings(resource.placement.zone)

    def zone_of(self, address: str) -> str | None:
        """Return the resource's zone when it is known and single, else ``None``."""
        zones = self.zones_of(address)
        return zones[0] if len(zones) == 1 else None

    def region_of(self, address: str) -> str | None:
        """Return the resource's region when it is known, else ``None``."""
        resource = self.resources.get(address)
        if resource is None:
            return None
        regions = known_strings(resource.placement.region)
        return regions[0] if len(regions) == 1 else None


def known_strings(value: AttrValue) -> list[str]:
    """Return a known string or list of strings as a list; empty when unknown."""
    if value.is_unknown:
        return []
    if isinstance(value.value, str):
        return [value.value]
    if isinstance(value.value, list):
        return [v for v in value.value if isinstance(v, str)]
    return []


def build_graph(stack: ParsedStack, catalog: Catalog) -> StackGraph:
    """Build the graph for ``stack``; see the module docstring for the steps.

    Args:
        stack: The parser output.
        catalog: Supplies defaults, edge rules and expansion rules.

    Returns:
        The graph, with derived resources added.
    """
    linked = apply_links(
        {r.address: with_region_code(r) for r in stack.resources}, stack.edges, catalog
    )
    linked = count_listener_rules(linked, stack.edges)
    linked = with_storage_policies(linked, stack.edges)
    linked = with_ready_functions(linked, stack.edges)
    linked = count_balancer_rules(linked, stack.edges)
    resources = {
        a: with_access_client(complete_platform(apply_defaults(r, catalog)))
        for a, r in linked.items()
    }
    edges = list(stack.edges)
    rule_edges = _rule_edges(stack.edges, resources, catalog)
    edges.extend(rule_edges)
    _resolve_placement(resources, rule_edges, catalog)
    _place_plans(resources)
    hosts: dict[str, str] = {}
    bound = bind_clusters(resources, edges, lambda r: apply_defaults(r, catalog))
    if bound is not None:
        resources, hosts = bound.resources, bound.hosts
        edges.extend(bound.edges)
    ordered = [resources[a] for a in sorted(resources)]
    derived, derived_edges = apply_expansions(ordered, catalog, _zones_by_region(ordered))
    for resource in derived:
        resources[resource.address] = resource
    edges.extend(derived_edges)
    accounts, account_edges = access_accounts(ordered)
    for account in accounts:
        resources[account.address] = account
    edges.extend(account_edges)
    services, calls = outside_hosts(ordered, edges)
    for service in services:
        resources[service.address] = service
    edges.extend(calls)
    unique = {(e.source, e.target, e.kind, e.attribute or ""): e for e in edges}
    types = {r.type for r in resources.values()}
    zonal = sorted(
        t for t in types if any(r.kind is EdgeKind.PLACEMENT for r in catalog.edge_rules(t))
    )
    of_subnet: dict[str, list[str]] = {}
    gateways = internet_gateways(resources, stack.edges, of_subnet)
    ways = ways_out(resources, stack.edges, gateways, of_subnet)
    # Pods leave the cluster through the gateway of the nodes they run on.
    gateways |= {a: gateways[host] for a, host in sorted(hosts.items()) if host in gateways}
    ways |= {a: ways[host] for a, host in sorted(hosts.items()) if host in ways}
    return StackGraph(
        resources={a: resources[a] for a in sorted(resources)},
        edges=[unique[k] for k in sorted(unique)],
        zonal_types=zonal,
        gateways=gateways,
        ways=ways,
        left_out=left_out(stack.warnings),
    )


def _rule_for(
    resource: Resource | None, attribute: str | None, catalog: Catalog
) -> EdgeRule | None:
    if resource is None or attribute is None:
        return None
    for rule in catalog.edge_rules(resource.type):
        if rule.attribute == attribute:
            return rule
    return None


def _rule_edges(
    edges: list[Edge], resources: Mapping[str, Resource], catalog: Catalog
) -> list[Edge]:
    out = []
    for edge in edges:
        if edge.kind is not EdgeKind.REFERENCE or edge.target not in resources:
            continue
        rule = _rule_for(resources.get(edge.source), edge.attribute, catalog)
        if rule is not None:
            out.append(edge.model_copy(update={"kind": rule.kind}))
    return out


def _resolve_placement(
    resources: dict[str, Resource], rule_edges: list[Edge], catalog: Catalog
) -> None:
    targets: dict[tuple[str, str], list[str]] = {}
    for edge in rule_edges:
        if edge.attribute is not None:
            targets.setdefault((edge.source, edge.attribute), []).append(edge.target)
    for _ in range(_MAX_PASSES):
        changed = False
        for (source, attribute), addresses in sorted(targets.items()):
            resource = resources[source]
            rule = _rule_for(resource, attribute, catalog)
            if rule is None or rule.placement_from is None:
                continue
            updated = _placed(resource, [resources[a] for a in addresses], rule.placement_from)
            if updated is not None:
                resources[source] = updated
                changed = True
        if not changed:
            break


def _placed(resource: Resource, targets: list[Resource], placement_from: str) -> Resource | None:
    placement = resource.placement
    update: dict[str, AttrValue] = {}
    if placement.zone.is_unknown:
        zones = [_target_zones(t, placement_from) for t in targets]
        if zones and all(zones):
            update["zone"] = _combined(sorted({z for group in zones for z in group}))
    if placement.network_id.is_unknown:
        networks = [known_strings(t.placement.network_id) for t in targets]
        if networks and all(networks):
            distinct = sorted({n for group in networks for n in group})
            if len(distinct) == 1:
                update["network_id"] = _combined(distinct)
    if not update:
        return None
    return resource.model_copy(update={"placement": placement.model_copy(update=update)})


_FOR_A_SUBSCRIPTION: Final = frozenset({"azurerm_security_center_subscription_pricing"})
"""Types without a place of their own that bill the resources of a whole subscription."""


def _place_plans(resources: dict[str, Resource]) -> None:
    """Give a plan for a subscription the region that most of its resources are in."""
    plans = [r for r in resources.values() if r.type in _FOR_A_SUBSCRIPTION]
    known = Counter(
        r.placement.region.value
        for r in resources.values()
        if r.provider == "azure" and isinstance(r.placement.region.value, str)
    )
    if not plans or not known:
        return
    usual = min(known, key=lambda region: (-known[region], str(region)))
    for plan in plans:
        if plan.placement.region.is_unknown:
            place = {"region": AttrValue(value=usual, source=Source.DERIVED)}
            placement = plan.placement.model_copy(update=place)
            resources[plan.address] = plan.model_copy(update={"placement": placement})


def _target_zones(target: Resource, placement_from: str) -> list[str]:
    attribute = target.attributes.get(placement_from)
    if attribute is not None:
        return known_strings(attribute)
    return known_strings(target.placement.zone)


def _combined(values: list[str]) -> AttrValue:
    value: JSONValue = values[0] if len(values) == 1 else list(values)
    return AttrValue(value=value, source=Source.DERIVED)


def _zones_by_region(resources: list[Resource]) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for resource in resources:
        regions = known_strings(resource.placement.region)
        if len(regions) == 1:
            found.setdefault(regions[0], set()).update(known_strings(resource.placement.zone))
    return {region: sorted(zones) for region, zones in sorted(found.items())}
