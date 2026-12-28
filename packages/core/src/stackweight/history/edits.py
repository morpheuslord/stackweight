"""What was edited in the code between two versions, and the system with some edits applied.

Both versions are read under the later one's addresses (:class:`Both`), so a resource that was
renamed or moved to another framework is one resource. :func:`find_edits` lists the edits, and
:meth:`Both.with_applied` gives the system that has only some of them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from stackweight.catalog import Catalog
from stackweight.catalog.defaults import apply_defaults
from stackweight.history.matching import Matching, local_address, match_stacks
from stackweight.history.model import AttributeChange
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import Deployment, Framework, ParsedStack, UnknownRecord
from stackweight.models.resource import Resource, with_region_code
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["Both", "Edit", "attribute_changes", "find_edits", "framework_of"]

_GONE: Final = "~before"
"""Added to the address of a removed resource whose address something else has now."""
_REFERENCE: Final = re.compile(r"\$\{([^}]*)\}")
_FRAMEWORKS: Final[tuple[Framework, ...]] = (
    "ansible", "cloudformation", "cdk", "arm", "bicep", "kubernetes",
)  # fmt: skip
_MOST_LEAVES: Final = 12
_MAX_DOCUMENT: Final = 200_000
_BLOCK_NAMES: Final = ("device_name", "name", "key", "id")

type Reader = Callable[[str, AttrValue], JSONValue]
"""Reads a value of the resource at an address, with the addresses in it renamed."""

type EditKind = Literal["add", "remove", "change"]


@dataclass(slots=True)
class Edit:
    """One edit: the same thing done to one resource, or to several like it.

    Attributes:
        kind: What was done.
        addresses: The resources, under the later version's addresses.
        attributes: The settings that differ, of the first resource.
        resource: The first resource, as it is after the edit (before it, when removed).
    """

    kind: EditKind
    addresses: list[str]
    attributes: list[AttributeChange]
    resource: Resource


@dataclass(slots=True)
class _Side:
    """One version: its resources, the edges by their source, and the unknowns by address."""

    resources: dict[str, Resource]
    edges: dict[str, list[Edge]]
    unknowns: dict[str, list[UnknownRecord]]


@dataclass(slots=True)
class Both:
    """Two versions under one set of addresses, those of the later one.

    Attributes:
        before: The earlier version, renamed.
        after: The later version.
        names: The later address of each earlier address.
        matching: How the resources were paired.
        template: The later stack, for everything but resources, edges and unknowns.
    """

    before: _Side
    after: _Side
    names: dict[str, str]
    matching: Matching
    template: ParsedStack
    crossed: set[str] = field(default_factory=set)
    """Addresses whose two sides are written in different frameworks."""
    old: dict[str, Resource] = field(default_factory=dict)
    """The earlier resources as they were written, by their later address."""
    readers: tuple[Reader, Reader] | None = None
    gone: list[Deployment] = field(default_factory=list)
    """Deployments that only the earlier version has."""

    @classmethod
    def of(cls, before: ParsedStack, after: ParsedStack) -> Both:
        """Pair two stacks and rename the earlier one."""
        matching = match_stacks(before, after)
        taken = {r.address for r in after.resources}
        names = dict(matching.pairs)
        for address in matching.removed:
            names[address] = address + _GONE if address in taken else address
        old_kind, new_kind = framework_of(before), framework_of(after)
        old = {r.address: r for r in before.resources}
        new = {r.address: r for r in after.resources}
        crossed = {
            b for a, b in matching.pairs.items() if a != b and old_kind(old[a]) != new_kind(new[b])
        }
        moved = {a: b for a, b in names.items() if a != b}
        written = {names[a]: r for a, r in old.items()}
        readers = _reader(names), _reader({a: a for a in new})
        homes = {b: new[b].deployment for b in matching.pairs.values()}
        sides = _side(before, moved, homes), _side(after, {}, {})
        kept = {d.name for d in after.deployments}
        gone = [d for d in before.deployments if d.name not in kept]
        return cls(*sides, names, matching, after, crossed, written, readers, gone)

    @property
    def addresses(self) -> set[str]:
        """Every address of either version."""
        return self.before.resources.keys() | self.after.resources.keys()

    def changes(self, address: str, catalog: Catalog) -> list[AttributeChange]:
        """Return the settings that differ on a resource both versions have.

        ``catalog`` holds the provider defaults, which two frameworks leave out differently.
        """
        after = self.after.resources[address]
        if address in self.crossed:
            return _crossed_changes(self.old[address], after, catalog)
        return attribute_changes(self.old[address], after, self.readers)

    def with_applied(self, applied: set[str]) -> ParsedStack:
        """Return the earlier system with the later version of the ``applied`` addresses."""
        resources: dict[str, Resource] = {}
        chosen: list[tuple[str, _Side]] = []
        for address in sorted(self.addresses):
            side = self.after if address in applied else self.before
            resource = side.resources.get(address)
            if resource is not None:
                resources[address] = resource
                chosen.append((address, side))
        edges = [
            edge
            for address, side in chosen
            for edge in (*side.edges.get(address, ()), *self._with_target(address, side))
            if edge.target in resources
        ]
        unknowns = [u for address, side in chosen for u in side.unknowns.get(address, ())]
        # What is written without its deployment is looked up in the deployments that are there.
        homes = {r.deployment for r in resources.values()}
        left = [d for d in self.gone if d.name in homes]
        return self.template.model_copy(
            update={
                "resources": list(resources.values()),
                "edges": edges,
                "unknowns": unknowns,
                "deployments": [*self.template.deployments, *left],
            }
        )

    def _with_target(self, address: str, side: _Side) -> list[Edge]:
        """Return the edges of a resource no one edited to what only the other version has.

        They come and go with their target, whichever version is the earlier one.
        """
        other = self.before if side is self.after else self.after
        mine, theirs = side.resources[address], other.resources.get(address)
        if theirs is None or mine.attributes != theirs.attributes:
            return []
        return [e for e in other.edges.get(address, ()) if e.target not in side.resources]


def framework_of(stack: ParsedStack) -> Callable[[Resource], str]:
    """Return a function that says which framework declares a resource."""
    named = {d.name: d.framework for d in stack.deployments}
    only = stack.stack_kind if stack.stack_kind != "mixed" else "terraform"

    def find(resource: Resource) -> str:
        if resource.deployment is not None and resource.deployment in named:
            return named[resource.deployment]
        for framework in _FRAMEWORKS:
            if resource.address.startswith(framework + "."):
                return framework
        return only if only not in _FRAMEWORKS else "terraform"

    return find


def _side(stack: ParsedStack, names: Mapping[str, str], homes: Mapping[str, str | None]) -> _Side:
    """Index one version, renamed.

    ``homes`` is the deployment of each paired resource in the later version. A system that had
    one deployment does not name it on its resources; without the name, a load definition that
    leaves the deployment out would mean another deployment's resource while edits are applied.
    """

    def name(address: str) -> str:
        return names.get(address, address)

    resources: dict[str, Resource] = {}
    for resource in stack.resources:
        update: dict[str, object] = {}
        if resource.address in names:
            update["address"] = names[resource.address]
        if resource.derived_from is not None and resource.derived_from in names:
            update["derived_from"] = names[resource.derived_from]
        home = homes.get(name(resource.address), resource.deployment)
        if home != resource.deployment:
            update["deployment"] = home
        found = resource.model_copy(update=update) if update else resource
        resources[found.address] = found
    edges: dict[str, list[Edge]] = {}
    for edge in stack.edges:
        if edge.source in names or edge.target in names:
            ends = {"source": name(edge.source), "target": name(edge.target)}
            edge = edge.model_copy(update=ends)
        edges.setdefault(edge.source, []).append(edge)
    unknowns: dict[str, list[UnknownRecord]] = {}
    for record in stack.unknowns:
        if record.address is not None:
            moved = record.model_copy(update={"address": name(record.address)})
            unknowns.setdefault(name(record.address), []).append(moved)
    return _Side(resources, edges, unknowns)


def _reader(names: Mapping[str, str]) -> Reader:
    """Return a function that reads a value with the addresses it mentions renamed.

    A deployment's own text has no deployment name in front of its addresses, so what
    ``${aws_vpc.main.id}`` means depends on the resource it is written on.
    """

    def read(resource_address: str, value: AttrValue) -> JSONValue:
        if value.value is None or not value.is_unknown:
            return value.value
        local = local_address(resource_address)
        head = resource_address.removesuffix(local)

        def expression(match: re.Match[str]) -> str:
            text = match[1]
            end = len(text)
            while end > 0:  # the longest address the expression starts with
                for address in (head + text[:end], text[:end]):
                    found = names.get(address)
                    if found is not None:
                        return f"${{{found}{text[end:]}}}"
                end = text.rfind(".", 0, end)
            return match[0]

        def walk(item: JSONValue) -> JSONValue:
            if isinstance(item, str):
                return _REFERENCE.sub(expression, item) if "${" in item else item
            if isinstance(item, list):
                return [walk(i) for i in item]
            if isinstance(item, dict):
                return {key: walk(i) for key, i in item.items()}
            return item

        return walk(value.value)

    return read


def _leaves(name: str, before: JSONValue, after: JSONValue) -> Iterator[tuple[str, Any, Any]]:
    """Yield the parts of a nested setting that differ, with their path."""
    if (before == after and type(before) is type(after)) or _same_document(before, after):
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            yield from _leaves(f"{name}.{key}", before.get(key), after.get(key))
        return
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        blocks = all(isinstance(v, dict | list) for v in (*before, *after))
        if blocks:
            before = _in_order_of(before, after)
            for i, (a, b) in enumerate(zip(before, after, strict=True)):
                yield from _leaves(name if len(before) == 1 else f"{name}[{i}]", a, b)
            return
    if before != after:
        yield name, before, after


def _same_document(before: JSONValue, after: JSONValue) -> bool:
    """Whether two texts are one JSON document, such as a policy with its keys in another order."""
    if not isinstance(before, str) or not isinstance(after, str) or len(before) > _MAX_DOCUMENT:
        return False
    if not all(text.lstrip()[:1] in ("{", "[") for text in (before, after)):
        return False
    try:
        return bool(json.loads(before) == json.loads(after))
    except (ValueError, RecursionError):
        return False


def _in_order_of(before: list[Any], after: list[Any]) -> list[Any]:
    """Return the blocks of a setting in the order that ``after`` has them.

    The order of blocks such as disks says nothing. A block is the same one when all of it is
    equal, or else when it has the same name.
    """
    left = [*before]
    found: list[Any] = [None] * len(after)
    for alike in (lambda a, b: a == b, lambda a, b: (n := _block_name(a)) and n == _block_name(b)):
        for i, wanted in enumerate(after):
            if found[i] is None:
                at = next((j for j, block in enumerate(left) if alike(block, wanted)), None)
                found[i] = left.pop(at) if at is not None else None
    rest = iter(left)
    return [block if block is not None else next(rest) for block in found]


def _block_name(block: Any) -> str | None:  # noqa: ANN401
    if not isinstance(block, dict):
        return None
    found = (block.get(key) for key in _BLOCK_NAMES)
    return next((name for name in found if isinstance(name, str) and name), None)


def _where(resource: Resource, name: str) -> tuple[str | None, int | None]:
    value = resource.attributes.get(name)
    origin = value.origin if value is not None and value.origin else resource.source_ref
    return (origin.file, origin.line) if origin is not None else (None, None)


def attribute_changes(
    before: Resource, after: Resource, readers: tuple[Reader, Reader] | None = None
) -> list[AttributeChange]:
    """Return the settings that differ between two versions of one resource.

    What an unknown value refers to is compared as written; ``readers`` give the text of each
    side with the addresses in it renamed alike. A setting that only comes from another place
    now (a variable instead of the code) is the same setting.
    """
    out: list[AttributeChange] = []
    for name in sorted(before.attributes.keys() | after.attributes.keys()):
        a, b = before.attributes.get(name), after.attributes.get(name)
        if a is b:
            continue
        old, new = (v.value if v is not None else None for v in (a, b))
        if readers is not None and old != new and a is not None and b is not None:
            old, new = readers[0](before.address, a), readers[1](after.address, b)
        file, line = _where(after, name)
        if a is not None and b is not None and old == new and a.is_unknown == b.is_unknown:
            continue
        found = list(_leaves(name, old, new))
        if not found and (a is None or b is None or a.is_unknown == b.is_unknown):
            continue  # an explicit null, or two reasons for the same unknown value
        if not found or len(found) > _MOST_LEAVES:
            found = [(name, old, new)]
        out.extend(
            AttributeChange(name=leaf, before=x, after=y, file=file, line=line)
            for leaf, x, y in found
        )
    old_place, new_place = with_region_code(before).placement, with_region_code(after).placement
    for name in ("region", "zone"):
        a, b = getattr(old_place, name), getattr(new_place, name)
        if a.value != b.value:
            file, line = _where(after, name)
            out.append(
                AttributeChange(
                    name=f"placement.{name}", before=a.value, after=b.value, file=file, line=line
                )
            )
    return out


def _crossed_changes(before: Resource, after: Resource, catalog: Catalog) -> list[AttributeChange]:
    """Compare two resources written in different frameworks.

    Each framework leaves out other things, so provider defaults are filled in first and only
    settings both sides give count; names and tags are how each one writes them.
    """
    a, b = apply_defaults(before, catalog), apply_defaults(after, catalog)
    skipped = {"tags", "tags_all", "name", "description", "labels", "effective_labels"}
    skipped |= {"region", "location"}  # compared as where the two are
    shared = (a.attributes.keys() & b.attributes.keys()) - skipped
    one = {k: v for k, v in a.attributes.items() if k in shared and not v.is_unknown}
    two = {k: v for k, v in b.attributes.items() if k in one and not v.is_unknown}
    one = {k: v for k, v in one.items() if k in two}
    found = attribute_changes(
        a.model_copy(update={"attributes": one}), b.model_copy(update={"attributes": two})
    )
    return [c for c in found if str(c.before).lower() != str(c.after).lower()]


def _edges_of(side: _Side, address: str) -> set[tuple[str, str]]:
    return {(e.target, e.attribute or "") for e in side.edges.get(address, ())}


def _connection_changes(both: Both, address: str) -> list[AttributeChange]:
    """Return the connections one resource got or lost to resources that did not go away."""
    old, new = _edges_of(both.before, address), _edges_of(both.after, address)
    if old == new:
        return []
    out = []
    lost = sorted(e for e in old - new if e[0] in both.after.resources)
    got = sorted(e for e in new - old if e[0] in both.before.resources)
    for name in sorted({n for _, n in (*lost, *got)}):
        before = [t for t, n in lost if n == name]
        after = [t for t, n in got if n == name]
        out.append(
            AttributeChange(
                name=name or "connection",
                before=", ".join(before) or None,
                after=", ".join(after) or None,
            )
        )
    return out


def _group(address: str) -> str:
    return re.sub(r"\[[^\]]*\]$", "", address)


def find_edits(
    both: Both,
    catalog: Catalog,
    moved: Callable[[str], bool],
    team: Callable[[EditKind, str], object] | None = None,
) -> list[Edit]:
    """Return the edits between the two versions, like ones together, in address order.

    Args:
        both: The two versions.
        catalog: Provider defaults, to compare resources of different frameworks.
        moved: Whether a resource costs or holds something else now. A resource that is only
            written in another framework is an edit when it does.
        team: What a resource belongs to. The same thing done to several of one team is one edit;
            by default those of one block with a count are a team.
    """
    groups: dict[tuple[object, ...], Edit] = {}
    for address in sorted(both.addresses):
        old, new = both.before.resources.get(address), both.after.resources.get(address)
        kind: EditKind
        changes: list[AttributeChange]
        if old is None and new is not None:
            kind, changes, resource = "add", [], new
        elif new is None and old is not None:
            kind, changes, resource = "remove", [], old
        elif old is not None and new is not None:
            kind, resource = "change", new
            if address in both.crossed:
                changes = both.changes(address, catalog) if moved(address) else []
            elif old is new:
                changes = _connection_changes(both, address)
            else:
                changes = both.changes(address, catalog)
                told = {c.name.partition(".")[0].partition("[")[0] for c in changes}
                changes += [c for c in _connection_changes(both, address) if c.name not in told]
            if not changes:
                continue
        else:  # pragma: no cover - every address is on one side at least
            continue
        what = tuple((c.name, repr(c.before), repr(c.after)) for c in changes)
        key = (
            kind,
            resource.deployment,
            team(kind, address) if team is not None else _group(address),
            what,
            _size(resource),
        )
        found = groups.get(key)
        if found is None:
            groups[key] = Edit(kind, [address], changes, resource)
        else:
            found.addresses.append(address)
    return list(groups.values())


def _size(resource: Resource) -> str:
    """Tell members of one group apart that differ in more than their index."""
    return repr(
        sorted(
            (k, repr(v.value))
            for k, v in resource.attributes.items()
            if k not in ("tags", "subnet_id") and v.source is not Source.UNKNOWN
        )
    )


def dependencies(both: Both, edits: Sequence[Edit]) -> list[tuple[int, int]]:
    """Return ``(first, then)`` pairs: what is added before what uses it, dropped after."""
    owner = {a: i for i, e in enumerate(edits) for a in e.addresses}
    out: set[tuple[int, int]] = set()
    for i, edit in enumerate(edits):
        for address in edit.addresses:
            for target in _targets(both.after, address):
                j = owner.get(target)
                if j is not None and j != i and edits[j].kind == "add":
                    out.add((j, i))
            for target in _targets(both.before, address):
                j = owner.get(target)
                if j is not None and j != i and edits[j].kind == "remove":
                    out.add((i, j))
    return sorted(out)


def _targets(side: _Side, address: str) -> Iterable[str]:
    return (e.target for e in side.edges.get(address, ()))
