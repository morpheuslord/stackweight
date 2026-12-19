"""Edges and derived placement for Ansible resources.

Two static signals link resources:

- an attribute whose value came from another task's registered result carries the reason
  ``known after apply: <address>``; it gives a reference edge to that address;
- an argument whose value is the cloud name of another resource of the expected type (for
  example an Azure subnet's ``virtual_network_name``) gives a reference edge to it.

Placement then follows the edges: a subnet or network that resolves to a resource becomes
its address (source ``derived``), and a resource without a zone, network or region takes
them from its subnet, network or the resource its mapping names in ``region_via``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.parsers.ansible.modules_map import AFTER_APPLY, PendingReference

SUBNET_TYPES = frozenset({"aws_subnet", "azurerm_subnet", "google_compute_subnetwork"})
NETWORK_TYPES = frozenset({"aws_vpc", "azurerm_virtual_network", "google_compute_network"})
_NOT_SET = ("not set", "region not set in the task")
_PASSES = 4


class Linker:
    """Builds reference edges and fills in derived placement."""

    def __init__(
        self,
        resources: Mapping[str, Resource],
        names: Mapping[str, str],
        region_via: Mapping[str, str],
    ) -> None:
        """Link ``resources``, whose cloud names and ``region_via`` attributes are given."""
        self.resources = dict(resources)
        self.region_via = region_via
        self.by_name: dict[str, list[str]] = {}
        for address, name in sorted(names.items()):
            self.by_name.setdefault(name, []).append(address)
        self.edges: dict[tuple[str, str, str], Edge] = {}

    def link(self, references: Sequence[PendingReference]) -> list[Edge]:
        """Return the reference edges, sorted, after updating placement in ``resources``."""
        for resource in self.resources.values():
            for attribute, value in sorted(resource.attributes.items()):
                for target in self._after_apply(value):
                    self._edge(resource.address, target, attribute)
        for ref in references:
            for name in ref.values:
                for target in self._named(name, {ref.type}):
                    self._edge(ref.source, target, ref.attribute)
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

    def _resolve(self, value: AttrValue, types: frozenset[str]) -> str | None:
        if value.source is Source.DERIVED:
            return None
        if value.is_unknown:
            targets = [a for a in self._after_apply(value) if self.resources[a].type in types]
        elif isinstance(value.value, str):
            targets = self._named(value.value, types)
        else:
            return None
        return targets[0] if len(targets) == 1 else None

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
        parent = self._parent(placement)
        if parent is not None:
            self._inherit(placement, parent.placement)
        self._region_via(address, placement)
        if placement == old:
            return False
        self.resources[address] = resource.model_copy(update={"placement": placement})
        return True

    def _parent(self, placement: Placement) -> Resource | None:
        for value in (placement.subnet_id, placement.network_id):
            if value.source is Source.DERIVED and isinstance(value.value, str):
                return self.resources.get(value.value)
        return None

    def _inherit(self, placement: Placement, parent: Placement) -> None:
        for key in ("network_id", "zone", "region"):
            mine: AttrValue = getattr(placement, key)
            theirs: AttrValue = getattr(parent, key)
            if mine.reason in _NOT_SET and not theirs.is_unknown:
                setattr(placement, key, theirs.model_copy(update={"source": Source.DERIVED}))

    def _region_via(self, address: str, placement: Placement) -> None:
        attribute = self.region_via.get(address)
        if attribute is None or placement.region.reason not in _NOT_SET:
            return
        for (source, target, attr), _edge in self.edges.items():
            region = self.resources[target].placement.region
            if source == address and attr == attribute and not region.is_unknown:
                placement.region = region.model_copy(update={"source": Source.DERIVED})
                return
