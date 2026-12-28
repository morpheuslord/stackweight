"""Find the gateway each resource's traffic to the internet goes through.

An instance or function in a private subnet reaches the internet, and every service outside
its cloud, through a NAT gateway that charges per GB. The subnet's route table says which.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue

__all__ = ["SUBNETS", "References", "internet_gateways", "is_network", "subnets_of"]

SUBNETS: Final = ("aws_subnet", "azurerm_subnet", "google_compute_subnetwork")
_LINKS: Final = {
    "aws_route_table_association": ("aws_route_table",),
    "azurerm_subnet_nat_gateway_association": ("azurerm_nat_gateway",),
}
_GATEWAYS: Final = ("aws_nat_gateway", "azurerm_nat_gateway")


class References:
    """Reference edges by source and by target, limited to managed resources."""

    def __init__(self, resources: Mapping[str, Resource], edges: Iterable[Edge]) -> None:
        """Index the reference edges between ``resources``."""
        self.resources = resources
        self.out: dict[str, list[str]] = {}
        self.back: dict[str, list[str]] = {}
        for edge in edges:
            if edge.kind is EdgeKind.REFERENCE and edge.target in resources:
                self.out.setdefault(edge.source, []).append(edge.target)
                self.back.setdefault(edge.target, []).append(edge.source)

    def to(self, address: str, *types: str) -> list[str]:
        """Return what ``address`` refers to, of the given types."""
        found = dict.fromkeys(self.out.get(address, ()))
        return [a for a in found if self.resources[a].type in types]

    def by(self, address: str, *types: str) -> list[str]:
        """Return what refers to ``address``, of the given types."""
        found = dict.fromkeys(self.back.get(address, ()))
        return [a for a in found if a in self.resources and self.resources[a].type in types]


def _of_subnet(refs: References, subnet: str) -> list[str]:
    """Return the NAT gateways a subnet's default route leads to."""
    tables = refs.by(subnet, "aws_route_table")
    for link in refs.by(subnet, *_LINKS):
        tables.extend(refs.to(link, *_LINKS[refs.resources[link].type]))
    found: list[str] = []
    for table in tables:
        if refs.resources[table].type in _GATEWAYS:
            found.append(table)
            continue
        found.extend(refs.to(table, *_GATEWAYS))
        for route in refs.by(table, "aws_route"):
            found.extend(refs.to(route, *_GATEWAYS))
    return found


def subnets_of(refs: References, address: str) -> list[str]:
    """Return the subnets a resource is in, also through its network interfaces."""
    subnets = refs.to(address, *SUBNETS)
    if subnets:
        return subnets
    nics = refs.to(address, "azurerm_network_interface")
    return [s for n in nics for s in refs.to(n, *SUBNETS)]


def is_network(type_: str) -> bool:
    """Whether a type describes the network itself, not something that sends traffic."""
    return type_.startswith(("aws_route", "aws_lb")) or type_.endswith("_subnet_group")


def _has_public_address(resource: Resource) -> bool:
    value = resource.attributes.get("network_interface")
    interfaces: JSONValue = value.value if value is not None else None
    return isinstance(interfaces, list) and any(
        isinstance(i, dict) and "access_config" in i for i in interfaces
    )


def internet_gateways(
    resources: Mapping[str, Resource],
    edges: Iterable[Edge],
    by_subnet: dict[str, list[str]] | None = None,
) -> dict[str, list[str]]:
    """Return, per resource, the NAT gateways its traffic to the internet goes through.

    Args:
        resources: The graph's resources by address.
        edges: Its edges; only references are read.
        by_subnet: Where to put the gateways of each subnet that is looked at.

    Returns:
        Gateway addresses by resource address. A resource in a public subnet, or whose route
        is not in the code, has no entry.
    """
    refs = References(resources, edges)
    if not any(r.type in (*_GATEWAYS, "google_compute_router_nat") for r in resources.values()):
        return {}
    by_subnet = {} if by_subnet is None else by_subnet
    out: dict[str, list[str]] = {}
    google = [a for a, r in resources.items() if r.type == "google_compute_router_nat"]
    for address, resource in resources.items():
        if resource.derived_from is not None or resource.type in (*SUBNETS, *_GATEWAYS):
            continue
        if resource.type == "google_compute_instance":
            if google and not _has_public_address(resource):
                out[address] = google
            continue
        found: list[str] = []
        for subnet in subnets_of(refs, address):
            if subnet not in by_subnet:
                by_subnet[subnet] = _of_subnet(refs, subnet)
            found.extend(by_subnet[subnet])
        if found and not is_network(resource.type):
            out[address] = list(dict.fromkeys(found))
    return out
