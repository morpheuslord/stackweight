"""Find out which running resource each resource of the code is.

Before it is applied, code holds no identifiers, so the two sides are matched by what they share,
the surest first:

1. the Terraform state, when it is given: it names the running resource of every address;
2. the CloudFormation tags on a running resource, which name its stack and its logical id;
3. the name: a bucket, a queue or a database has the name that the code gives it, and a machine or
   a network its Name tag;
4. the links, for what has no name in the code: the one security group on an instance that is
   matched already is the group that the code puts there.

When several running resources could be the one, none is taken: a guess would show the wrong
resource as open or as changed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from stackweight.access.reader import GraphReader
from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource
from stackweight.security.kinds import TAGS, kinds, kinds_of_type
from stackweight.security.model import LiveCloud, LiveResource

__all__ = ["Matches", "match"]

type By = Literal["state", "stack", "name", "links"]

_ROUNDS: Final = 8


@dataclass(slots=True)
class Matches:
    """Which running resource each address is.

    Attributes:
        by_address: The running resource and how it was found.
        by_id: The address, by the running resource's id.
        several: How many running resources an address could be, where it was not settled.
        named: The addresses whose name the code gives.
    """

    by_address: dict[str, tuple[LiveResource, By]] = field(default_factory=dict)
    by_id: dict[str, str] = field(default_factory=dict)
    several: dict[str, int] = field(default_factory=dict)
    named: set[str] = field(default_factory=set)

    def take(self, address: str, live: LiveResource, by: By) -> None:
        """Note that ``address`` is ``live``."""
        self.by_address[address] = (live, by)
        self.by_id[live.id] = address
        self.several.pop(address, None)

    def live(self, address: str) -> LiveResource | None:
        """Return the running resource of an address."""
        found = self.by_address.get(address)
        return found[0] if found is not None else None


def match(reader: GraphReader, live: LiveCloud) -> Matches:
    """Return which running resource each resource of the code is."""
    return _Matcher(reader, live).run(live.addresses)


class _Matcher:
    def __init__(self, reader: GraphReader, live: LiveCloud) -> None:
        self.reader = reader
        self.out = Matches()
        self.code = [
            r
            for r in reader.graph.resources.values()
            if r.mode == "managed" and r.derived_from is None and r.type in kinds_of_type()
        ]
        self.live = {r.id: r for r in live.resources}
        self.by_kind: dict[str, list[LiveResource]] = {}
        for item in live.resources:
            self.by_kind.setdefault(item.kind, []).append(item)
        self.near = _neighbours(reader)

    def run(self, state: Mapping[str, str]) -> Matches:
        self._from_state(state)
        self._from_stacks()
        groups = self._by_name()
        self._alone(groups)
        self._from_links()
        self._together(groups)
        self._from_links()
        return self.out

    # -- what could be what ----------------------------------------------------------------------

    def _candidates(self, resource: Resource) -> list[LiveResource]:
        """Return the free running resources of the right kind, in the right place."""
        return [
            item
            for kind in kinds_of_type()[resource.type]
            for item in self.by_kind.get(kind, ())
            if item.id not in self.out.by_id and self._same_place(resource, item)
        ]

    def _same_place(self, resource: Resource, item: LiveResource) -> bool:
        region = resource.placement.region.value
        if isinstance(region, str) and item.region != "global" and not item.region.startswith("k8"):
            here = item.region.lower()
            if here != region.lower() and not here.startswith(f"{region.lower()}-"):
                return False
        group = self.reader.known(resource, "resource_group_name")
        if isinstance(group, str) and "/resourcegroups/" in item.id.lower():
            return f"/resourcegroups/{group.lower()}/" in item.id.lower()
        return True

    def _names(self, resource: Resource, kind: str) -> list[str]:
        out: list[str] = []
        for name in kinds()[kind].name:
            value = self.reader.known(resource, name)
            if name == TAGS:
                value = value.get("Name") if isinstance(value, Mapping) else None
            if isinstance(value, str) and value:
                out.append(value)
                break
        if out and kind.startswith("kubernetes/"):
            space = self.reader.known(resource, "namespace")
            return [f"{space or 'default'}/{kind.partition('/')[2]}/{out[0]}"]
        return out

    # -- the ways to tell ------------------------------------------------------------------------

    def _from_state(self, state: Mapping[str, str]) -> None:
        for resource in self.code:
            item = self.live.get(state.get(resource.address, ""))
            kinds_ = kinds_of_type()[resource.type]
            if item is not None and item.kind in kinds_ and item.id not in self.out.by_id:
                self.out.take(resource.address, item, "state")

    def _from_stacks(self) -> None:
        for resource in self.code:
            file = resource.source_ref.file if resource.source_ref is not None else ""
            if resource.address in self.out.by_address or file.endswith((".tf", ".tf.json")):
                continue
            found = [
                i for i in self._candidates(resource) if i.labels.get("logical_id") == resource.name
            ]
            if len(found) == 1:
                self.out.take(resource.address, found[0], "stack")

    def _by_name(self) -> list[tuple[list[Resource], list[LiveResource]]]:
        """Return the resources of the code by name, with the running ones of that name."""
        called: dict[tuple[str, str], list[LiveResource]] = {}
        for kind, items in self.by_kind.items():
            for item in items:
                for name in _live_names(item):
                    called.setdefault((kind, name), []).append(item)
        groups: dict[tuple[str, ...], tuple[list[Resource], list[LiveResource]]] = {}
        for resource in self.code:
            for kind in kinds_of_type()[resource.type]:
                for name in self._names(resource, kind):
                    self.out.named.add(resource.address)
                    folded = name.casefold() if kind.startswith("azure/") else name
                    found = [
                        i for i in called.get((kind, folded), ()) if self._same_place(resource, i)
                    ]
                    key = (kind, folded, *sorted(i.id for i in found))
                    codes, items = groups.setdefault(key, ([], found))
                    codes.append(resource)
        return [g for g in groups.values() if g[1]]

    def _open(
        self, group: tuple[list[Resource], list[LiveResource]]
    ) -> tuple[list[Resource], list[LiveResource]]:
        codes, items = group
        return (
            [c for c in codes if c.address not in self.out.by_address],
            [i for i in items if i.id not in self.out.by_id],
        )

    def _alone(self, groups: Iterable[tuple[list[Resource], list[LiveResource]]]) -> None:
        """Match a name that one resource has on each side."""
        for group in groups:
            codes, items = self._open(group)
            if len(codes) == 1 and len(items) == 1:
                self.out.take(codes[0].address, items[0], "name")

    def _together(self, groups: Iterable[tuple[list[Resource], list[LiveResource]]]) -> None:
        """Match a name that several resources have, such as the machines of a ``count``."""
        for group in groups:
            codes, items = self._open(group)
            if not codes or not items:
                continue
            ranked = sorted(
                (
                    (self._shared(code, item), n, m)
                    for n, code in enumerate(codes)
                    for m, item in enumerate(items)
                ),
                key=lambda t: (-t[0], t[1], t[2]),
            )
            enough = len(items) <= len(codes)
            taken: set[int] = set()
            for score, n, m in ranked:
                if codes[n].address in self.out.by_address or m in taken:
                    continue
                if score or enough:
                    taken.add(m)
                    self.out.take(codes[n].address, items[m], "name")
            for code in codes:
                if code.address not in self.out.by_address and len(items) > len(taken):
                    self.out.several[code.address] = len(items) - len(taken)

    def _shared(self, resource: Resource, item: LiveResource) -> int:
        """Return how many of the running resource's links are links of the code as well."""
        mine = self.near.get(resource.address, frozenset())
        return sum(1 for i in {*item.links, *(item.groups or ())} if self.out.by_id.get(i) in mine)

    def _from_links(self) -> None:
        """Match what has no name in the code by what it is connected to, until nothing is new."""
        for _ in range(_ROUNDS):
            found: dict[str, list[str]] = {}
            free = [
                r
                for r in self.code
                if r.address not in self.out.by_address and r.address not in self.out.named
            ]
            for resource in free:
                best = self._linked(resource)
                if len(best) == 1:
                    found.setdefault(best[0].id, []).append(resource.address)
                elif best:
                    self.out.several[resource.address] = len(best)
            new = {i: a[0] for i, a in found.items() if len(a) == 1}
            if not new:
                return
            for identifier, address in new.items():
                self.out.take(address, self.live[identifier], "links")

    def _linked(self, resource: Resource) -> list[LiveResource]:
        scored = [(self._shared(resource, i), i) for i in self._candidates(resource)]
        top = max((s for s, _ in scored), default=0)
        best = [i for s, i in scored if s == top and s > 0]
        if len(best) > 1 or not best:
            told = [i for i in best or [i for _, i in scored] if self._told_apart(resource, i)]
            return told if told and (best or len(told) == 1) else best
        return best

    def _told_apart(self, resource: Resource, item: LiveResource) -> bool:
        """Whether a network has the address range that the code gives it."""
        value = self.reader.known(resource, "cidr_block")
        return isinstance(value, str) and item.settings.get("cidr_block") == value


def _tail(identifier: str) -> str:
    return identifier.replace(":", "/").rpartition("/")[2]


def _live_names(item: LiveResource) -> set[str]:
    if item.kind.startswith("kubernetes/"):
        return {"/".join(item.id.split("/")[-3:])}
    names = {item.name, _tail(item.id), item.labels.get("name", "")} - {""}
    if item.kind == "aws/secretsmanager:secret":
        return {item.name}
    if item.kind.startswith("gcp/iam."):
        names |= {n.partition("@")[0] for n in names}
    return {n.casefold() for n in names} if item.kind.startswith("azure/") else names


def _neighbours(reader: GraphReader) -> dict[str, frozenset[str]]:
    """Return what the code connects, in both directions, also through a resource between them.

    An attachment, an association or an instance profile is a resource of its own in the code and
    only a link in the running cloud.
    """
    near: dict[str, set[str]] = {}
    for edge in reader.graph.edges:
        if edge.kind is EdgeKind.REFERENCE:
            near.setdefault(edge.source, set()).add(edge.target)
            near.setdefault(edge.target, set()).add(edge.source)
    resources = reader.graph.resources
    for address, around in {a: frozenset(n) for a, n in near.items()}.items():
        resource = resources.get(address)
        if resource is None or resource.type in kinds_of_type():
            continue
        ends = [n for n in around if n != address]
        for one in ends:
            near[one] |= {n for n in ends if n != one}
    return {a: frozenset(n) for a, n in near.items()}
