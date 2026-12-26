"""Edges and derived placement for Ansible resources.

Two static signals link resources:

- an attribute whose value came from another task's registered result carries the reason
  ``known after apply: <address>``; it gives a reference edge to that address;
- an argument whose value is the cloud name of another resource of the expected type (for
  example an Azure subnet's ``virtual_network_name``) gives a reference edge to it.

Placement then follows the edges: a subnet or network that resolves to a resource becomes
its address (source ``derived``), and a resource without a zone, network or region takes
them from its subnet, network or the resource its mapping names in ``region_via``. What a task
makes besides its resource is in the region of that resource.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.parsers.ansible.modules_map import AFTER_APPLY, PendingReference

SUBNET_TYPES = frozenset({"aws_subnet", "azurerm_subnet", "google_compute_subnetwork"})
NETWORK_TYPES = frozenset({"aws_vpc", "azurerm_virtual_network", "google_compute_network"})
_NOT_SET = ("not set", "region not set in the task")
_PASSES = 4
# Values that are already a cloud id or ARN name something that exists outside the stack.
_CLOUD_ID = re.compile(r"^(arn:|/subscriptions/|projects/|[a-z]+(-[a-z]+)*-[0-9a-f]{8,17}$)")


@dataclass(frozen=True, slots=True)
class MissingReference:
    """A name an argument gives for a resource of ``type`` that no task creates."""

    source: str
    attribute: str
    type: str
    name: str


class Linker:
    """Builds reference edges and fills in derived placement."""

    def __init__(
        self,
        resources: Mapping[str, Resource],
        names: Mapping[str, str],
        region_via: Mapping[str, str],
        children: Mapping[str, str] | None = None,
    ) -> None:
        """Link ``resources``, whose cloud names and ``region_via`` attributes are given.

        ``children`` names the resource that a resource made besides it belongs to.
        """
        self.resources = dict(resources)
        self.region_via = region_via
        self.children = children or {}
        self.by_name: dict[str, list[str]] = {}
        for address, name in sorted(names.items()):
            self.by_name.setdefault(name, []).append(address)
        self.edges: dict[tuple[str, str, str], Edge] = {}
        self.missing: list[MissingReference] = []

    def link(self, references: Sequence[PendingReference]) -> list[Edge]:
        """Return the reference edges, sorted, after updating placement in ``resources``."""
        for resource in self.resources.values():
            for attribute, value in sorted(resource.attributes.items()):
                for target in self._after_apply(value):
                    self._edge(resource.address, target, attribute)
        for ref in references:
            for name in ref.values:
                targets = self._named(name, {ref.type})
                for target in targets:
                    self._edge(ref.source, target, ref.attribute)
                if not targets and not _CLOUD_ID.match(name):
                    self.missing.append(MissingReference(ref.source, ref.attribute, ref.type, name))
        for _ in range(_PASSES):
            changed = False
            for address in sorted(self.resources):
                changed = self._place(address) or changed
            if not changed:
                break
        return [self.edges[k] for k in sorted(self.edges)]

    def _edge(self, source: str, target: str, attribute: str) -> None:
        if source != target and target in self.resources:
            edge = Edge(source=source, target=target, kind=EdgeKind.REFERENCE, attribute=attribute)
            self.edges[(source, target, attribute)] = edge

    def _after_apply(self, value: AttrValue) -> list[str]:
        if not value.is_unknown or not value.reason:
            return []
        reasons = value.reason.split("; ")
        found = [r.removeprefix(AFTER_APPLY) for r in reasons if r.startswith(AFTER_APPLY)]
        return [a for a in found if a in self.resources]

    def _named(self, name: str, types: Iterable[str]) -> list[str]:
        wanted = set(types)
        return [a for a in self.by_name.get(name, []) if self.resources[a].type in wanted]

    def _resolve(self, value: AttrValue, types: frozenset[str]) -> JSONValue | None:
        """The address, or addresses in order, that a subnet or network value names.

        A list resolves only when every item does (a load balancer's subnets), as the
        Terraform parser records the subnets a resource is placed in.
        """
        if value.source is Source.DERIVED:
            return None
        if value.is_unknown:
            targets = [a for a in self._after_apply(value) if self.resources[a].type in types]
            if not targets or (isinstance(value.value, list) and len(value.value) != len(targets)):
                return None
        elif isinstance(value.value, str):
            targets = self._named(value.value, types)
            if len(targets) != 1:
                return None
        elif isinstance(value.value, list) and value.value:
            targets = []
            for item in value.value:
                found = self._named(item, types) if isinstance(item, str) else []
                if len(found) != 1:
                    return None
                targets.extend(found)
        else:
            return None
        unique = list(dict.fromkeys(targets))
        return unique[0] if len(unique) == 1 else list(unique)

    def _place(self, address: str) -> bool:
        resource = self.resources[address]
        old = resource.placement
        placement = old.model_copy()
        subnet = self._resolve(placement.subnet_id, SUBNET_TYPES)
        if subnet is not None:
            placement.subnet_id = AttrValue(
                value=subnet, source=Source.DERIVED, origin=resource.source_ref
            )
        network = self._resolve(placement.network_id, NETWORK_TYPES)
        if network is not None:
            placement.network_id = AttrValue(
                value=network, source=Source.DERIVED, origin=resource.source_ref
            )
        parents = self._parents(placement)
        if parents:
            self._inherit(placement, [p.placement for p in parents])
        self._region_via(address, placement)
        if placement == old:
            return False
        self.resources[address] = resource.model_copy(update={"placement": placement})
        return True

    def _parents(self, placement: Placement) -> list[Resource]:
        for value in (placement.subnet_id, placement.network_id):
            if value.source is not Source.DERIVED:
                continue
            addresses = value.value if isinstance(value.value, list) else [value.value]
            found = [self.resources.get(a) for a in addresses if isinstance(a, str)]
            parents = [p for p in found if p is not None]
            if parents and len(parents) == len(addresses):
                return parents
        return []

    def _inherit(self, placement: Placement, parents: Sequence[Placement]) -> None:
        """Take each unset network, zone and region from the parents, when all know it."""
        for key in ("network_id", "zone", "region"):
            mine: AttrValue = getattr(placement, key)
            theirs: list[AttrValue] = [getattr(p, key) for p in parents]
            if mine.reason not in _NOT_SET or any(t.is_unknown for t in theirs):
                continue
            distinct: list[JSONValue] = []
            for value in theirs:
                if value.value not in distinct:
                    distinct.append(value.value)
            combined = distinct[0] if len(distinct) == 1 else distinct
            setattr(
                placement,
                key,
                theirs[0].model_copy(update={"value": combined, "source": Source.DERIVED}),
            )

    def _region_via(self, address: str, placement: Placement) -> None:
        if placement.region.reason not in _NOT_SET:
            return
        parent = self.resources.get(self.children.get(address, ""))
        if parent is not None and not parent.placement.region.is_unknown:
            region = parent.placement.region
            placement.region = region.model_copy(update={"source": Source.DERIVED})
            return
        attribute = self.region_via.get(address)
        if attribute is None:
            return
        for (source, target, attr), _edge in self.edges.items():
            region = self.resources[target].placement.region
            if source == address and attr == attribute and not region.is_unknown:
                placement.region = region.model_copy(update={"source": Source.DERIVED})
                return
