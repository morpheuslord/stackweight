"""Turn the resources of a deployment into canonical resources and links."""

from __future__ import annotations

import functools
import re
from collections import Counter
from collections.abc import Mapping
from typing import Any, Final

from stackweight.endpoints import host_links
from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.values import AttrValue, Origin, Source, Unknown
from stackweight.parsers.azure.blanks import Blank, Blanks, LimitReached, has_token
from stackweight.parsers.azure.context import group_location
from stackweight.parsers.azure.engine import LOCATION, NO_LOCATION, Engine, Trace
from stackweight.parsers.azure.evaluator import Dynamic
from stackweight.parsers.azure.facts import Facts
from stackweight.parsers.azure.identity import GROUP_TYPE, split_id
from stackweight.parsers.azure.inline import with_inline
from stackweight.parsers.azure.items import Collected, Item
from stackweight.parsers.azure.limits import MAX_VALUE_DEPTH
from stackweight.parsers.azure.spelling import settle
from stackweight.parsers.mapped.build import (
    Built,
    Declared,
    MappedBuilder,
    Mappings,
    after_apply,
    load_mappings,
)
from stackweight.providers import region_code

__all__ = ["build_items", "mappings", "normalised_location"]

_GLOBAL: Final = "global"
_ID: Final = re.compile(r"^(/subscriptions/|/providers/).*", re.IGNORECASE | re.DOTALL)


@functools.cache
def mappings() -> Mappings:
    """Return the mapping files for Azure resource types, loaded once per process."""
    return load_mappings("arm", fold_case=True)


def normalised_location(value: str) -> str:
    """Return the short name of a region: templates may write ``West Europe``."""
    return region_code("azure", value)


def build_items(engine: Engine, collected: Collected) -> tuple[Built, set[str]]:
    """Map every item.

    Returns:
        What was built, and the parameters without a value that something depends on.
    """
    for item in collected.items:
        settle(item)
    items = with_inline(collected.items)
    facts = Facts(items)
    for item in items:
        _common(item)
        facts.add(item)
    for item, message in facts.guessed:
        engine.files.warn(
            "azure_assumed",
            f"{engine.blanks.show(item.name)}: {message}",
            item.file,
            item.line,
        )
    builder = MappedBuilder(mappings())
    addresses = _Addresses(builder, engine.blanks, items)
    finish = _Finisher(engine.blanks, addresses)
    regions = _Regions(engine, items, finish)
    declared = [_declared(item, finish, regions) for item in items]
    built = builder.build([d for d in declared if d is not None])
    for item in items:
        if item.count is not None and item in addresses.of:
            built.unknowns.append(_count_record(addresses.of[item], item.count))
    built.unknowns.extend(collected.unknowns)
    built.edges.extend(host_links(built.resources.values(), built.edges))
    return built, finish.params


def _count_record(address: str, blank: Blank) -> UnknownRecord:
    return UnknownRecord(
        address=address,
        attribute="count",
        reason="; ".join(sorted(blank.reasons)) or "the loop's length is not known",
        fillable=bool(blank.params),
        depends_on_vars=sorted(blank.params),
    )


def _common(item: Item) -> None:
    """Store the facts every mapping may read."""
    blanks = item.deployment.engine.blanks
    extra = item.extra
    extra["name"] = blanks.value(item.short_name)
    extra["fullName"] = item.name
    identities = item.get("identity", "userAssignedIdentities")
    if isinstance(identities, Mapping):  # the ids are the keys
        extra["identityIds"] = list(identities)
    if item.parent is not None:
        extra["parent"] = item.parent
        extra["parentName"] = blanks.value(item.parent.rpartition("/")[2])
    elif item.deployment.place.group is not None and item.kind != GROUP_TYPE:
        extra["group"] = item.deployment.place.id
        extra["groupName"] = blanks.value(item.deployment.place.group)


class _Addresses:
    """The address of every item, and the resources that ids name."""

    def __init__(self, builder: MappedBuilder, blanks: Blanks, items: list[Item]) -> None:
        self.blanks = blanks
        self.of: dict[Item, str] = {}
        self.by_id: dict[str, str] = {}
        taken: Counter[str] = Counter()
        for item in sorted(items, key=lambda i: i.existing):  # a real resource wins its id
            properties = {**item.body, "_": item.extra}
            address = builder.address(item.key, item.type, properties, item.prefix)
            if address is None:
                continue
            taken[address] += 1
            if taken[address] > 1:
                head, mark, tail = item.key.partition("[")
                item.key = f"{head}-{taken[address]}{mark}{tail}"
                found = builder.address(item.key, item.type, properties, item.prefix)
                address = found if found is not None else address
            self.of[item] = address
            self.by_id.setdefault(item.id.lower(), address)

    def find(self, id_: str) -> str | None:
        """Return the resource an id names, or the one that holds the part it names."""
        text = id_.lower().rstrip("/")
        found = self.by_id.get(text)
        while found is None:
            head, _, tail = text.rpartition("/")
            text = head.rpartition("/")[0]
            if not tail or "/providers/" not in text or text.endswith("/providers"):
                return None
            found = self.by_id.get(text)
        return found

    def rest(self, id_: str) -> str:
        """Return what an id says after the id of the resource that :meth:`find` gives."""
        parts = id_.rstrip("/").split("/")
        for end in range(len(parts), 0, -2):
            if "/".join(parts[:end]).lower() in self.by_id:
                return "/".join(parts[end:])
        return ""


class _Finisher:
    """Rewrites evaluated values as the mapping engine takes them."""

    def __init__(self, blanks: Blanks, addresses: _Addresses) -> None:
        self.blanks = blanks
        self.addresses = addresses
        self.params: set[str] = set()

    def value(self, value: Any, depth: int = 0) -> Any:  # noqa: ANN401
        if value is None or isinstance(value, bool | int | float):
            return value
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Blank):
            return self.blank(value)
        if depth > MAX_VALUE_DEPTH:
            return Unknown.of("the value is nested too deeply")
        if isinstance(value, Mapping):
            show = self.blanks.show
            return _Folded({show(str(k)): self.value(v, depth + 1) for k, v in value.items()})
        if isinstance(value, list):
            return [self.value(v, depth + 1) for v in value]
        if isinstance(value, Dynamic):
            return self.value(value.plain(), depth + 1)
        return Unknown.of("the value cannot be written down")

    def text(self, value: str) -> Any:  # noqa: ANN401
        """Turn an id into a link, and a text with unknown parts into an unknown."""
        if value[:1] == "/" and _ID.match(value):
            address = self.addresses.find(value)
            if address is not None:
                made = after_apply(address)
                # A part of it, such as one pool of a gateway, keeps its name behind the id.
                part = self.addresses.rest(value)
                return made.with_text(f"{made.text}/{part}") if part else made
        if not has_token(value):
            return value
        blanks = self.blanks.within(value)
        if all(b.identity for b in blanks):
            return self.blanks.show(value)
        reasons: set[str] = set()
        params: set[str] = set()
        shown: list[str] = []
        for piece in self.blanks.pieces(value):
            if isinstance(piece, str) or piece.identity:
                shown.append(piece if isinstance(piece, str) else piece.text)
                continue
            part = self.blank(piece)
            reasons |= part.reasons
            params |= piece.params
            shown.append(part.text or f"{{{piece.text}}}")
        return Unknown(frozenset(reasons), "".join(shown), frozenset(params))

    def blank(self, value: Blank) -> Any:  # noqa: ANN401
        """Return an unknown with its reasons, or a link for a deployed value."""
        if value.identity:
            return value.text
        reasons = set(value.reasons)
        text = None
        for id_, attribute in sorted(value.refs):
            address = self.addresses.find(id_)
            if address is not None:
                link = after_apply(address, attribute.rpartition(".")[2])
                reasons |= link.reasons
                text = link.text
            else:
                reasons.add(f"known only once {self.outside(id_)} is deployed")
        self.params |= value.params
        return Unknown(
            frozenset(reasons or {"not known before deployment"}),
            text if len(value.refs) == 1 and not value.reasons else None,
            value.params,
        )

    def outside(self, id_: str) -> str:
        """Describe a resource that is not in the stack."""
        parts = split_id(id_)
        if parts is None:
            return self.blanks.show(id_) or "another resource"
        return f"{parts[0]} {self.blanks.show(parts[1])}"


class _Folded(dict[str, Any]):
    """An object whose properties are found without case, as Azure finds them."""

    __slots__ = ("_names",)
    _names: dict[str, str] | None

    def _name(self, key: object) -> str | None:
        names = getattr(self, "_names", None)
        if names is None:
            names = self._names = {k.lower(): k for k in self}
        return names.get(key.lower()) if isinstance(key, str) else None

    def __contains__(self, key: object) -> bool:
        return super().__contains__(key) or self._name(key) is not None

    def __missing__(self, key: str) -> Any:  # noqa: ANN401
        name = self._name(key)
        if name is None:
            raise KeyError(key)
        return super().__getitem__(name)


class _Regions:
    """Where each item runs, with where that is known from."""

    def __init__(self, engine: Engine, items: list[Item], finish: _Finisher) -> None:
        self.engine = engine
        self.finish = finish
        self.by_id = {i.id.lower(): i for i in items}
        self._found: dict[Item, AttrValue] = {}
        known = Counter(
            normalised_location(location)
            for i in items
            if isinstance(location := i.body.get("location"), str) and not has_token(location)
        )
        known.pop(_GLOBAL, None)
        self.usual = known.most_common(1)[0][0] if known else None

    def of(self, item: Item) -> AttrValue:
        """Return the region of an item."""
        if item not in self._found:
            self._found[item] = AttrValue.unknown("its place depends on itself")
            self._found[item] = self._find(item)
        return self._found[item]

    def _find(self, item: Item) -> AttrValue:
        origin = Origin(file=item.file, line=item.line)
        own = item.get("location")
        if isinstance(own, str) and normalised_location(own) == _GLOBAL:
            own = None
        if own is not None:
            value = self._value(own, item.traces.get("location"), origin)
            if value.is_unknown and own == self.engine.root_location:
                return self._assumed("the resource group's location is not in the template", origin)
            return value
        parent = self.by_id.get(item.parent.lower()) if item.parent is not None else None
        if parent is not None and parent is not item:
            region = self.of(parent)
            return (
                region.model_copy(update={"source": Source.DERIVED})
                if (not region.is_unknown)
                else region
            )
        group = group_location(item.deployment, item.deployment.place)
        value = self._value(group, None, origin)
        if value.is_unknown and self.usual is not None:
            return self._assumed("the resource has no region of its own", origin)
        return value

    def _assumed(self, reason: str, origin: Origin) -> AttrValue:
        """Take the region that most of the template names, or say how to give one."""
        if self.usual is None:
            return AttrValue.unknown(NO_LOCATION, origin)
        return AttrValue(
            value=self.usual,
            source=Source.ASSUMED,
            reason=f"{reason}; the region most of the template uses is taken",
            origin=origin,
        )

    def _value(self, location: Any, trace: Trace | None, origin: Origin) -> AttrValue:  # noqa: ANN401
        found = self.finish.value(location)
        if isinstance(found, Unknown):
            return AttrValue.unknown(found.reason_text(), origin)
        if not isinstance(found, str) or not found:
            return AttrValue.unknown("the location is not a region's name", origin)
        source = Source.CODE
        if trace:
            source = Source.DEFAULT if all(trace.values()) else Source.VARIABLE
        return AttrValue(value=normalised_location(found), source=source, origin=origin)


def _declared(item: Item, finish: _Finisher, regions: _Regions) -> Declared | None:
    """Return one item as the mapping engine takes it."""
    region = regions.of(item)
    body = dict(item.body)
    location = body.get("location")
    if isinstance(location, str):
        body["location"] = normalised_location(location)
    try:
        properties = finish.value({**body, "_": item.extra})
    except LimitReached as exc:
        properties = {"_": {"name": Unknown.of(str(exc))}}
    if region.is_unknown and location is None:
        finish.params.add(LOCATION)
    return Declared(
        key=item.key,
        type=item.type,
        properties=properties,
        origin=Origin(file=item.file, line=item.line),
        region=region,
        conditional=item.conditional,
        variable_paths={p: _variable(t) for p, t in item.traces.items() if not all(t.values())},
        default_paths=frozenset(p for p, t in item.traces.items() if t and all(t.values())),
        prefix=item.prefix,
        existing=item.existing,
    )


def _variable(trace: Trace) -> str:
    """Return the parameter a value came from; the first that was set when several did."""
    return next(name for name, default in trace.items() if not default)
