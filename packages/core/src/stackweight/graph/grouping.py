"""Containment groups and security group hulls for the diagram.

Groups nest provider, region, network, zone and subnet. Every resource is a member of
exactly one group, the deepest its placement supports:

- a resource in one known zone sits in that zone, or in its subnet when it has exactly one;
- a resource that spans zones (a load balancer, a database with a standby) sits in its
  network group, or its region group when it has no network;
- a resource that belongs in a zone whose zone is not known sits in a ``Zone not known``
  group; a resource is treated as zonal when it has a subnet, or its type has a catalog
  ``placement`` edge rule (:attr:`StackGraph.zonal_types`);
- anything else (a bucket, an IAM role, a data source) sits in its network or region group.

A network or subnet resource is a member of its own group, so the group and the resource
stay together on the diagram.

Group ids are paths from the provider down, such as
``provider:aws/region:eu-west-1/network:aws_vpc.main/zone:eu-west-1a``, so a zone that
appears in two networks gets two distinct groups.

Security groups are not containment, because a resource can belong to several. They are
returned separately by :func:`security_group_hulls`.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from stackweight.graph.build import StackGraph, known_strings
from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource
from stackweight.providers import PLATFORMS

__all__ = ["GroupKind", "GroupNode", "group_tree", "security_group_hulls"]

type GroupKind = Literal["provider", "region", "network", "zone", "subnet"]

PROVIDER_LABELS: Final = {name: platform.label for name, platform in PLATFORMS.items()}
UNKNOWN_REGION: Final = "Region not known"
UNKNOWN_ZONE: Final = "Zone not known"


class GroupNode(BaseModel):
    """One containment group.

    Attributes:
        id: Path of the group from its provider, unique in the tree.
        kind: The level.
        label: Text shown on the diagram.
        children: Nested groups, sorted by id.
        members: Addresses of the resources placed directly in this group, sorted.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: GroupKind
    label: str
    children: list[GroupNode] = []
    members: list[str] = []


type _Step = tuple[GroupKind, str, str]


def group_tree(graph: StackGraph) -> list[GroupNode]:
    """Return the containment tree of ``graph``, one root per provider, sorted by id."""
    networks = _referenced(graph, "network_id")
    subnets = _referenced(graph, "subnet_id")
    zonal_types = set(graph.zonal_types)
    roots: dict[str, _Builder] = {}
    for address in sorted(graph.resources):
        resource = graph.resources[address]
        steps = _path(resource, networks, subnets, resource.type in zonal_types)
        node: _Builder | None = None
        level = roots
        for kind, key, label in steps:
            parent_id = "" if node is None else f"{node.id}/"
            node_id = f"{parent_id}{kind}:{key}"
            node = level.setdefault(node_id, _Builder(node_id, kind, label))
            level = node.children
        if node is not None:
            node.members.append(address)
    return [roots[k].build() for k in sorted(roots)]


def security_group_hulls(graph: StackGraph) -> dict[str, list[str]]:
    """Return each security group's address with the sorted addresses of its members."""
    hulls: dict[str, set[str]] = {}
    for edge in graph.edges:
        if edge.kind is EdgeKind.SECURITY_GROUP:
            hulls.setdefault(edge.target, set()).add(edge.source)
    return {group: sorted(members) for group, members in sorted(hulls.items())}


class _Builder:
    __slots__ = ("children", "id", "kind", "label", "members")

    def __init__(self, node_id: str, kind: GroupKind, label: str) -> None:
        self.id = node_id
        self.kind: GroupKind = kind
        self.label = label
        self.children: dict[str, _Builder] = {}
        self.members: list[str] = []

    def build(self) -> GroupNode:
        children = [self.children[k].build() for k in sorted(self.children)]
        return GroupNode(
            id=self.id,
            kind=self.kind,
            label=self.label,
            children=children,
            members=sorted(self.members),
        )


def _referenced(graph: StackGraph, field: Literal["network_id", "subnet_id"]) -> set[str]:
    found: set[str] = set()
    for resource in graph.resources.values():
        found.update(known_strings(getattr(resource.placement, field)))
    return found & set(graph.resources)


def _single(values: list[str]) -> str | None:
    return values[0] if len(values) == 1 else None


def _path(
    resource: Resource, networks: set[str], subnets: set[str], zonal_type: bool
) -> list[_Step]:
    provider = resource.provider
    steps: list[_Step] = [("provider", provider, PROVIDER_LABELS.get(provider, provider))]
    region = _single(known_strings(resource.placement.region))
    steps.append(("region", region or "unknown", region or UNKNOWN_REGION))
    network = _single(known_strings(resource.placement.network_id))
    if network is None and resource.address in networks:
        network = resource.address
    if network is not None:
        steps.append(("network", network, network))
    zones = known_strings(resource.placement.zone)
    subnet = _single(known_strings(resource.placement.subnet_id))
    if subnet is None and resource.address in subnets:
        subnet = resource.address
    if len(zones) == 1:
        steps.append(("zone", zones[0], zones[0]))
        if subnet is not None:
            steps.append(("subnet", subnet, subnet))
    elif not zones and _zonal(resource, zonal_type):
        steps.append(("zone", "unknown", UNKNOWN_ZONE))
    return steps


def _zonal(resource: Resource, zonal_type: bool) -> bool:
    if zonal_type:
        return True
    subnet = resource.placement.subnet_id
    return bool(known_strings(subnet)) or (
        subnet.is_unknown and subnet.reason not in (None, "not set")
    )
