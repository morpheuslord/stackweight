"""Build canonical resources from one mapped task; used by :mod:`.modules_map`."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.resource import Placement, ProviderName, Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.parsers.ansible.mapping_schema import (
    AttrSpec,
    Child,
    Constant,
    ModuleMapping,
    Reference,
    Shape,
)
from stackweight.parsers.ansible.mapping_schema import Placement as PlacementSpec
from stackweight.parsers.ansible.models import Task
from stackweight.parsers.ansible.shapes import SHAPES
from stackweight.parsers.ansible.templating import (
    AFTER_APPLY,
    OMIT,
    Rendered,
    Templar,
    find_unknown,
    is_template,
    strip_unknown,
)

MAX_INSTANCES = 10_000
"""Most resources one task may expand to through a count; more becomes one placeholder."""

UNDEFINED = "undefined variable: "
_ZONE = re.compile(r"^([a-z]+(?:-[a-z0-9]+)+?)-[a-z]$")
_AWS_ZONE = re.compile(r"^([a-z]{2}(?:-[a-z]+)+-\d+)[a-z]$")
_REGION = re.compile(r"^[a-z]+(?:-[a-z]+)+-?\d+$")
_BARE_VAR = re.compile(r"^\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}$")
_ABSENT: Final = object()


@dataclass(slots=True)
class PendingReference:
    """An argument that names other resources; the parser matches the names."""

    source: str
    attribute: str
    type: str
    values: list[str]


@dataclass(slots=True)
class MappedTask:
    """What one task (one loop item) produced.

    Attributes:
        resources: Resources, in order.
        unknowns: Unknown records for attributes and counts.
        names: The cloud name of each resource, by address, for reference matching.
        references: Arguments naming other resources.
        skipped: The task's ``state`` removes the resource (``absent``).
        children: The resources made from a child mapping (a load balancer's listeners), which
            the task's registered result does not describe, with the one each belongs to.
    """

    resources: list[Resource] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    references: list[PendingReference] = field(default_factory=list)
    skipped: bool = False
    children: dict[str, str] = field(default_factory=dict)


class TaskBuild:
    """Builds the resources of one task for one loop item."""

    def __init__(
        self,
        templar: Templar,
        task: Task,
        provider: ProviderName,
        spec: ModuleMapping,
        args: Mapping[str, Rendered],
        raw: Mapping[str, Any],
    ) -> None:
        """Prepare a build of ``task`` with its rendered and raw arguments."""
        self.templar = templar
        self.task = task
        self.provider = provider
        self.spec = spec
        self.args = dict(args)
        self.raw = raw
        self.origin = task.origin
        self.out = MappedTask()

    def run(
        self, prefix: str, name: str, index: list[int | str], item: Rendered | None
    ) -> MappedTask:
        """Build the resources at addresses starting with ``prefix``."""
        conditional = False
        state_unknown: list[tuple[str, Unknown]] = []
        for arg, values in self.spec.skip_when.items():
            value = get_path(self.args, arg)
            if isinstance(value, Unknown):
                conditional = True
                state_unknown.append((arg, value))
            elif value is not _ABSENT and str(value).lower() in values:
                self.out.skipped = True
                return self.out
        type_ = self._type()
        count = self._count()
        if isinstance(count, Unknown):
            address = f"{prefix}.{type_}{_suffix([*index, '*'])}"
            self._resource(address, type_, name, conditional, prefix, [*index, "*"], item)
            self.out.unknowns.append(self._record(address, "count", count, self._count_raw()))
            return self.out
        positions: list[list[int | str]] = (
            [index] if count is None else [[*index, i] for i in range(count)]
        )
        for position in positions:
            address = f"{prefix}.{type_}{_suffix(position)}"
            self._resource(address, type_, name, conditional, prefix, position, item)
        for resource in list(self.out.resources):
            for arg, unknown in state_unknown:
                raw = get_path(self.raw, arg)
                self.out.unknowns.append(self._record(resource.address, arg, unknown, raw))
        return self.out

    def _type(self) -> str:
        choice = self.spec.type_choice
        if choice is not None:
            value = get_path(self.args, choice.arg)
            if isinstance(value, str) and value in choice.values:
                return choice.values[value]
        return self.spec.type

    def _count_raw(self) -> object:
        for arg in self.spec.count_from:
            raw = get_path(self.raw, arg)
            if raw is not _ABSENT:
                return raw
        return None

    def _count(self) -> int | Unknown | None:
        for arg in self.spec.count_from:
            value = get_path(self.args, arg)
            if value is _ABSENT or value is None:
                continue
            if isinstance(value, Unknown):
                return value
            if isinstance(value, bool) or not str(value).strip().lstrip("-").isdigit():
                return Unknown.of(f"{arg} is not a whole number")
            number = int(str(value))
            if number > MAX_INSTANCES:
                return Unknown.of(f"{arg} above the limit of {MAX_INSTANCES}")
            return max(number, 0)
        return None

    def _resource(
        self,
        address: str,
        type_: str,
        name: str,
        conditional: bool,
        prefix: str,
        position: list[int | str],
        item: Rendered | None,
    ) -> None:
        attributes = self._attributes(address, self.spec.attributes, self.args, self.raw, item)
        for key in ("tags", "labels"):  # every module calls them so, mapped or not
            value = _tag_map(self.args.get(key))
            if key not in attributes and value is not None:
                attributes[key] = self._value(value, self.raw.get(key), key)
        resource = Resource(
            address=address,
            provider=self.provider,
            type=type_,
            name=name,
            mode=self.spec.mode,
            attributes=attributes,
            placement=self._placement(self.spec.placement, self.args, self.raw),
            conditional=conditional,
            source_ref=self.origin,
        )
        self.out.resources.append(resource)
        cloud_name = _first_text(self.args, self.spec.name_from)
        if cloud_name is not None:
            self.out.names[address] = cloud_name
        self._references(address, self.spec.references, self.args)
        for child in self.spec.children:
            self._children(child, resource, prefix, position)

    def _children(
        self, child: Child, parent: Resource, prefix: str, position: list[int | str]
    ) -> None:
        if child.each is None:
            address = f"{prefix}.{child.type}{_suffix(position)}"
            self._child(child, parent, address, None, None)
            return
        items, raw_items = self._resolve(child.each, self.args, self.raw, None, None)
        if items is _ABSENT or items is None:
            return
        if isinstance(items, Unknown) or not isinstance(items, list):
            unknown = (
                items if isinstance(items, Unknown) else Unknown.of(f"{_said(child)} is not a list")
            )
            address = f"{prefix}.{child.type}{_suffix([*position, '*'])}"
            self._child(child, parent, address, None, None)
            self.out.unknowns.append(self._record(address, "count", unknown, raw_items))
            return
        plain = isinstance(child.each, str) and not is_template(child.each)
        given = raw_items if plain and isinstance(raw_items, list) else []
        for k, value in enumerate(items):
            raw_item = given[k] if k < len(given) else value
            address = f"{prefix}.{child.type}{_suffix([*position, k])}"
            self._child(child, parent, address, value, raw_item)

    def _child(
        self, child: Child, parent: Resource, address: str, item: Rendered | None, raw_item: object
    ) -> None:
        if child.when is not None:
            wanted = self.templar.render(child.when, {"args": dict(self.args), "item": item})
            if wanted is False:
                return
            if isinstance(wanted, Unknown):
                parent = parent.model_copy(update={"conditional": True})
                self.out.unknowns.append(self._record(address, "when", wanted, None))
        values: Mapping[str, Rendered] = item if isinstance(item, dict) else {}
        raw_values: Mapping[str, Any] = raw_item if isinstance(raw_item, dict) else {}
        attributes = self._attributes(address, child.attributes, values, raw_values, item, raw_item)
        if child.link:
            attributes[child.link] = AttrValue(
                value=None,
                source=Source.UNKNOWN,
                reason=f"{AFTER_APPLY}{parent.address}",
                origin=self.origin,
            )
        placement = parent.placement.model_copy()
        if not child.inherit_placement:
            placement = Placement(region=parent.placement.region)
        own = self._placement(child.placement, values, raw_values, item)
        for key in ("zone", "network_id", "subnet_id"):
            value = getattr(own, key)
            if value.reason != "not set":
                setattr(placement, key, value)
        self.out.children[address] = parent.address
        self.out.resources.append(
            Resource(
                address=address,
                provider=self.provider,
                type=child.type,
                name=parent.name,
                attributes=attributes,
                placement=placement,
                conditional=parent.conditional,
                source_ref=self.origin,
            )
        )
        self._references(address, child.references, values, item)

    def _attributes(
        self,
        address: str,
        specs: Mapping[str, AttrSpec],
        args: Mapping[str, Rendered],
        raw: Mapping[str, Any],
        item: Rendered | None,
        raw_item: object = None,
    ) -> dict[str, AttrValue]:
        out: dict[str, AttrValue] = {}
        for attribute, spec in specs.items():
            value, raw_value = self._resolve(spec, args, raw, item, raw_item)
            if value is _ABSENT:
                continue
            out[attribute] = self._value(value, raw_value, spec)
            unknown = find_unknown(value)
            if unknown is not None and not _after_apply_only(unknown):
                self.out.unknowns.append(self._record(address, attribute, unknown, raw_value))
        return out

    def _resolve(
        self,
        spec: AttrSpec,
        args: Mapping[str, Rendered],
        raw: Mapping[str, Any],
        item: Rendered | None,
        raw_item: object,
    ) -> tuple[Any, object]:
        if isinstance(spec, Constant):
            return spec.value, None
        if isinstance(spec, Shape):
            given = dict(args) if spec.arg == "." else get_path(args, spec.arg)
            if given is _ABSENT or given == OMIT:
                return _ABSENT, None
            found = given if isinstance(given, Unknown) else SHAPES[spec.shape](given)
            return (found if found is not None else _ABSENT), get_path(raw, spec.arg)
        paths = [spec] if isinstance(spec, str) else spec
        for path in paths:
            if is_template(path):
                variables = {"args": dict(args), "item": item}
                value = self.templar.render(path, variables)
                if value != OMIT:
                    return value, _template_source(path, raw, raw_item)
                continue
            if path == ".":
                return item, raw_item
            value = get_path(args, path)
            if value is not _ABSENT and value != OMIT:
                return value, get_path(raw, path)
        return _ABSENT, None

    def _value(self, value: Rendered, raw_value: object, spec: AttrSpec) -> AttrValue:
        unknown = find_unknown(value)
        if unknown is not None:
            return AttrValue(
                value=strip_unknown(value),
                source=Source.UNKNOWN,
                reason=unknown.reason_text(),
                origin=self.origin,
            )
        source = Source.DEFAULT if isinstance(spec, Constant) else _source(raw_value)
        return AttrValue(value=strip_unknown(value), source=source, origin=self.origin)

    def _placement(
        self,
        spec: PlacementSpec,
        args: Mapping[str, Rendered],
        raw: Mapping[str, Any],
        item: Rendered | None = None,
    ) -> Placement:
        placement = Placement()
        for key, paths in (
            ("region", spec.region),
            ("zone", spec.zone),
            ("network_id", spec.network),
            ("subnet_id", spec.subnet),
        ):
            for path in paths:
                value = item if path == "." else get_path(args, path)
                if value is _ABSENT or value is None:
                    continue
                raw_value = get_path(raw, path) if path != "." else value
                setattr(placement, key, self._value(value, raw_value, path))
                break
        zone = placement.zone
        if spec.region_from_zone and isinstance(zone.value, str) and not zone.is_unknown:
            region = _region_of(zone.value)
            if (
                region is None
                and _REGION.match(zone.value)
                and placement.region.reason == "not set"
            ):
                # A location that is a region, not a zone (GCP ``location``).
                placement.region, placement.zone = zone, AttrValue.unknown("not set")
            elif region is not None and placement.region.reason == "not set":
                placement.region = zone.model_copy(update={"value": region})
        if placement.region.reason == "not set":
            placement.region = AttrValue.unknown("region not set in the task", self.origin)
        return placement

    def _references(
        self,
        address: str,
        specs: Sequence[Reference],
        args: Mapping[str, Rendered],
        item: Rendered | None = None,
    ) -> None:
        for ref in specs:
            if ref.arg == ".":
                values: list[Any] = [item]
            elif "*" in ref.arg.split("."):
                values = get_all(args, ref.arg)
            else:
                values = [get_path(args, ref.arg)]
            names = [
                v
                for value in values
                for v in (value if isinstance(value, list) else [value])
                if isinstance(v, str)
            ]
            if names:
                self.out.references.append(
                    PendingReference(address, ref.attribute or ref.arg, ref.type, names)
                )

    def _record(self, address: str, attribute: str, unknown: Unknown, raw: object) -> UnknownRecord:
        undefined = sorted(
            r.removeprefix(UNDEFINED) for r in unknown.reasons if r.startswith(UNDEFINED)
        )
        match = _BARE_VAR.match(raw) if isinstance(raw, str) else None
        return UnknownRecord(
            address=address,
            attribute=attribute,
            reason=unknown.reason_text(),
            fillable=all(r.startswith(UNDEFINED) for r in unknown.reasons),
            variable=match.group(1) if match else None,
            depends_on_vars=undefined,
        )


_WHOLE = re.compile(r"-?\d+")
_DECIMAL = re.compile(r"-?\d+\.\d+")


def as_number(value: Rendered) -> Rendered:
    """Text that is a number as that number; anything else stays."""
    if isinstance(value, str):
        text = value.strip()
        if _WHOLE.fullmatch(text) and len(text) < 20:
            return int(text)
        if _DECIMAL.fullmatch(text) and len(text) < 40:
            return float(text)
    return value


def as_flag(value: Rendered) -> Rendered:
    """Text or a number that a module reads as true or false as such; anything else stays."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return value
    text = str(value).strip().lower()
    known = {**dict.fromkeys(("yes", "on", "true", "1", "y", "t"), True)}
    known |= dict.fromkeys(("no", "off", "false", "0", "n", "f"), False)
    return known.get(text, value)


def as_text(value: Rendered) -> Rendered:
    """A number as text, such as a version; anything else stays."""
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return str(value) if number else value


def converted(value: Any, path: Sequence[str], read: Callable[[Rendered], Rendered]) -> Any:  # noqa: ANN401
    """Return ``value`` with what is at ``path`` read anew; ``*`` takes every item of a list."""
    if not path:
        return read(value)
    head, *rest = path
    if head == "*":
        return [converted(v, rest, read) for v in value] if isinstance(value, list) else value
    if not isinstance(value, dict) or head not in value:
        return value
    return {**value, head: converted(value[head], rest, read)}


def get_path(value: object, path: str) -> Any:  # noqa: ANN401
    """Read ``a.b.0`` from nested dicts and lists.

    Returns:
        The value; an ``Unknown`` met on the way; or a sentinel when the path is not set.
    """
    current: Any = value
    for part in path.split("."):
        if isinstance(current, Unknown):
            return current
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return _ABSENT
    return current


def get_all(value: object, path: str) -> list[Any]:
    """Read ``a.*.b``: like :func:`get_path`, where ``*`` takes every item of a list.

    Returns:
        Every value found, in order; paths that are not set are left out.
    """
    head, _, rest = path.partition("*")
    base = get_path(value, head.rstrip(".")) if head.rstrip(".") else value
    if not isinstance(base, list):
        return []
    tail = rest.lstrip(".")
    found: list[Any] = []
    for entry in base:
        if not tail:
            found.append(entry)
        elif "*" in tail.split("."):
            found.extend(get_all(entry, tail))
        else:
            got = get_path(entry, tail)
            if got is not _ABSENT:
                found.append(got)
    return found


def is_absent(value: object) -> bool:
    """Whether :func:`get_path` found nothing."""
    return value is _ABSENT


def _said(child: Child) -> str:
    return child.each.arg if isinstance(child.each, Shape) else str(child.each)


def _suffix(index: Sequence[int | str]) -> str:
    if not index:
        return ""
    if len(index) == 1:
        only = index[0]
        if only == "*":
            return "[*]"
        return f"[{only}]" if isinstance(only, int) else f'["{only}"]'
    return '["' + "-".join(str(i) for i in index) + '"]'


def _first_text(args: Mapping[str, Rendered], paths: Sequence[str]) -> str | None:
    for path in paths:
        value = get_path(args, path)
        if isinstance(value, str):
            return value
    return None


def _source(raw: object) -> Source:
    return Source.VARIABLE if _templated(raw) else Source.CODE


def _templated(raw: object) -> bool:
    if is_template(raw):
        return True
    if isinstance(raw, dict):
        return any(_templated(v) for v in raw.values())
    if isinstance(raw, list):
        return any(_templated(v) for v in raw)
    return False


def _template_source(template: str, raw: Mapping[str, Any], raw_item: object) -> object:
    """The raw values a mapping template reads, so templated inputs count as variables."""
    names = re.findall(r"args\.([A-Za-z_][A-Za-z0-9_]*)", template)
    picked: list[object] = [raw.get(n) for n in names if n in raw]
    if "item" in template:
        picked.append(raw_item)
    return picked


def _after_apply_only(unknown: Unknown) -> bool:
    return all(r.startswith(AFTER_APPLY) for r in unknown.reasons)


def _region_of(zone: str) -> str | None:
    for pattern in (_AWS_ZONE, _ZONE):
        match = pattern.match(zone)
        if match:
            return match.group(1)
    return None


def _tag_map(value: Rendered) -> dict[str, Rendered] | None:
    """Return tags as a map; the module of Auto Scaling groups takes a list of small ones."""
    given: list[Rendered] = [value] if isinstance(value, dict) else []
    if isinstance(value, list):
        given = [*value]
    out: dict[str, Rendered] = {}
    for tags in given:
        if not isinstance(tags, dict):
            return None
        out.update(tags)
    if isinstance(value, list):
        out.pop("propagate_at_launch", None)
    return out if out or isinstance(value, dict) else None
