"""Apply a mapping file to declared resources; see :mod:`.schema` for the format.

The caller evaluates its own template language first and hands over plain values in which
anything not known statically is an :class:`~stackweight.models.values.Unknown`. A reference
to another resource is an ``Unknown`` made by :func:`after_apply`, which the shared linker
turns into an edge.
"""

from __future__ import annotations

import functools
import importlib.resources
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.resource import Placement, ProviderName, Resource
from stackweight.models.values import AttrValue, JSONValue, Origin, Source, Unknown
from stackweight.parsers.ansible.linking import Linker
from stackweight.parsers.ansible.module_build import PendingReference
from stackweight.parsers.mapped.schema import (
    AttrSpec,
    Cast,
    ChildSpec,
    Constant,
    Hook,
    Lookup,
    MappingFile,
    Nested,
    PlacementSpec,
    Reference,
    Tags,
    TypeSpec,
)
from stackweight.yamlsafe import load_yaml

AFTER_APPLY: Final = "known after apply: "
"""Prefix of the reason for a value that exists only once a resource does."""

MAX_INSTANCES: Final = 10_000
"""Most resources one declaration may repeat to; more becomes one placeholder."""

_ABSENT: Final = object()
_SECRET: Final = re.compile(
    r"passw|passphrase|secret|token|credential|(private|auth|api|access|shared|license)_?key", re.I
)
_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_NOT_SET: Final = "not set"


type HookFunction = Callable[[Mapping[str, Any]], Any]
"""A mapping hook: gets the resource's properties, returns a value or ``None`` to leave out."""


def after_apply(address: str, attribute: str = "id") -> Unknown:
    """Return the value of ``address.attribute``, which exists only after deployment."""
    return Unknown(frozenset({f"{AFTER_APPLY}{address}"}), text=f"${{{address}.{attribute}}}")


class Assumed(str):
    """Text that is a stated assumption, such as the name of an account's first zone."""

    __slots__ = ("reason",)

    reason: str

    def __new__(cls, text: str, reason: str) -> Assumed:
        """Mark ``text`` as assumed because of ``reason``."""
        made = super().__new__(cls, text)
        made.reason = reason
        return made


@dataclass(frozen=True, slots=True)
class Documented:
    """A value the provider documents for a property that is not set, for a hook to return."""

    value: JSONValue


@dataclass(frozen=True, slots=True)
class Declared:
    """One resource as its template declares it, with every value evaluated.

    Attributes:
        key: The name the address ends with: a logical id, or a name and an index.
        type: The source type (``AWS::EC2::Instance``).
        properties: Evaluated properties.
        origin: Where it is declared.
        region: The region it is deployed to, unknown with a reason when not given.
        conditional: Whether a condition can leave it out.
        variable_paths: Properties whose value came from a parameter, with the parameter's
            name. A key is a top-level property or a longer path (``properties.sku.name``),
            which then covers everything inside it.
        default_paths: Properties, written the same way, whose value is a parameter's default.
        prefix: What goes before the canonical type in the address, such as the modules
            around the declaration (``module.network.``).
        existing: Whether it only refers to a resource made elsewhere, which then takes part
            in the graph and carries no cost.
    """

    key: str
    type: str
    properties: Mapping[str, Any]
    origin: Origin
    region: AttrValue
    conditional: bool = False
    variable_paths: Mapping[str, str] = field(default_factory=dict)
    default_paths: frozenset[str] = frozenset()
    prefix: str = ""
    existing: bool = False


@dataclass(slots=True)
class Built:
    """What a set of declarations became."""

    resources: dict[str, Resource] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)
    unmapped: dict[str, int] = field(default_factory=dict)
    """Source types with no mapping, with how often each was declared."""


class Mappings:
    """Every mapping file of one format, looked up by source type."""

    def __init__(self, files: Sequence[MappingFile], *, fold_case: bool = False) -> None:
        """Index ``files``. ARM type names compare without case (``fold_case``)."""
        self._fold = fold_case
        self._types: dict[str, tuple[ProviderName, TypeSpec]] = {}
        self._free: set[str] = set()
        for file in files:
            self._free.update(self._key(t) for t in file.free)
            for name, spec in file.types.items():
                key = self._key(name)
                if key in self._types:
                    msg = f"{name} is mapped twice"
                    raise ValueError(msg)
                if file.rest and not spec.rest:
                    spec = spec.model_copy(update={"rest": True})
                self._types[key] = (file.provider, spec)

    def _key(self, name: str) -> str:
        return name.lower() if self._fold else name

    def get(self, source_type: str) -> tuple[ProviderName, TypeSpec] | None:
        """Return the provider and mapping of ``source_type``, or ``None``."""
        return self._types.get(self._key(source_type))

    def is_free(self, source_type: str) -> bool:
        """Whether ``source_type`` is known to carry no charge and is not kept."""
        return self._key(source_type) in self._free

    def types(self) -> list[str]:
        """Every mapped source type, sorted."""
        return sorted(self._types)

    def free_types(self) -> list[str]:
        """Every source type listed as free, sorted."""
        return sorted(self._free)


def load_mappings(name: str, *, fold_case: bool = False) -> Mappings:
    """Load ``catalog/data/<name>/*.yaml`` from the package."""
    folder = importlib.resources.files("stackweight.catalog") / "data" / name
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".yaml")), key=lambda f: f.name)
    parsed = [MappingFile.model_validate(load_yaml(f.read_text("utf-8"))) for f in files]
    return Mappings(parsed, fold_case=fold_case)


class MappingSource(Protocol):
    """Where the builder looks types up; :class:`Mappings` is one."""

    def get(self, source_type: str) -> tuple[ProviderName, TypeSpec] | None:
        """Return the provider and mapping of a type, or ``None``."""
        ...

    def is_free(self, source_type: str) -> bool:
        """Whether a type is known to carry no charge and is not kept."""
        ...


class MappedBuilder:
    """Builds canonical resources, links and unknown records from declarations."""

    def __init__(
        self,
        mappings: MappingSource,
        *,
        prefix: str = "",
        hooks: Mapping[str, HookFunction] | None = None,
    ) -> None:
        """Create a builder whose addresses start with ``prefix``."""
        self.mappings = mappings
        self.prefix = prefix
        self.hooks = dict(hooks or {})

    def address(
        self, key: str, source_type: str, properties: Mapping[str, Any], prefix: str = ""
    ) -> str | None:
        """Return the address a declaration will get, or ``None`` when its type is unmapped.

        Call it for every declaration first, so references can be written as
        :func:`after_apply` values before anything is built. ``properties`` matters only for
        types whose mapping has a ``type_choice``. ``prefix`` is the declaration's own.
        """
        found = self.mappings.get(source_type)
        if found is None:
            return None
        return f"{self.prefix}{prefix}{_type_of(found[1], properties)}.{key}"

    def build(self, declared: Sequence[Declared]) -> Built:
        """Build every declaration, then link them and fill in placement."""
        out = Built()
        names: dict[str, str] = {}
        pending: list[PendingReference] = []
        for item in declared:
            found = self.mappings.get(item.type)
            if found is None:
                if not self.mappings.is_free(item.type):
                    out.unmapped[item.type] = out.unmapped.get(item.type, 0) + 1
                continue
            _One(self, item, *found, out, names, pending).run()
        linker = Linker(out.resources, names, {})
        out.edges = _with_direct(linker.link(pending), pending, out.resources)
        out.resources = linker.resources
        return out


class _One:
    """Builds the resources of one declaration."""

    def __init__(
        self,
        builder: MappedBuilder,
        item: Declared,
        provider: ProviderName,
        spec: TypeSpec,
        out: Built,
        names: dict[str, str],
        pending: list[PendingReference],
    ) -> None:
        self.hooks = builder.hooks
        self.prefix = builder.prefix + item.prefix
        self.item = item
        self.provider = provider
        self.spec = spec
        self.out = out
        self.names = names
        self.pending = pending
        self.root = item.properties

    def run(self) -> None:
        type_ = _type_of(self.spec, self.root)
        base = f"{self.prefix}{type_}.{self.item.key}"
        for address in self._addresses(base):
            mode = "data" if self.item.existing else self.spec.mode
            resource = self._resource(address, type_, self.item.key, mode, self.root, "")
            name = self._cloud_name()
            if name is not None:
                self.names[address] = name
            for ref in self.spec.references:
                self._reference(address, ref, self.root)
            for child in self.spec.children:
                self._child(child, resource)

    def _addresses(self, base: str) -> list[str]:
        if self.spec.count is None:
            return [base]
        value = self._read(self.spec.count, self.root)
        if value is _ABSENT or value is None:
            return [base]
        if isinstance(value, Unknown):
            self._record(f"{base}[*]", "count", value, self.spec.count)
            return [f"{base}[*]"]
        try:
            count = int(str(value))
        except ValueError:
            return [base]
        if count > MAX_INSTANCES:
            reason = Unknown.of(f"{self.spec.count} above the limit of {MAX_INSTANCES}")
            self._record(f"{base}[*]", "count", reason, self.spec.count)
            return [f"{base}[*]"]
        return [f"{base}[{i}]" for i in range(max(count, 0))]

    def _cloud_name(self) -> str | None:
        for path in self.spec.name_from:
            value = self._read(path, self.root)
            if isinstance(value, str) and value:
                return value
        return None

    def _resource(
        self,
        address: str,
        type_: str,
        name: str,
        mode: Any,  # noqa: ANN401
        scope: Any,  # noqa: ANN401
        within: str,
        specs: Mapping[str, AttrSpec] | None = None,
    ) -> Resource:
        attributes: dict[str, AttrValue] = {}
        wanted = self._own_attributes() if specs is None else specs
        for attribute, spec in wanted.items():
            value = self._resolve(spec, scope)
            if value is _ABSENT or value is None:
                continue
            if isinstance(value, Documented):
                attributes[attribute] = AttrValue(
                    value=value.value, source=Source.DEFAULT, origin=self.item.origin
                )
                continue
            attributes[attribute] = self._value(value, spec, within)
            unknown = _find_unknown(value)
            if unknown is not None and not _only_after_apply(unknown):
                self._record(address, attribute, unknown, within or _first_path(spec))
        resource = Resource(
            address=address,
            provider=self.provider,
            type=type_,
            name=name,
            mode=mode,
            attributes=attributes,
            placement=self._placement(self.spec.placement),
            conditional=self.item.conditional,
            source_ref=self.item.origin,
        )
        self.out.resources[address] = resource
        return resource

    def _own_attributes(self) -> Mapping[str, AttrSpec]:
        """Return the mapped attributes and, with ``rest``, the other properties by name."""
        if not self.spec.rest:
            return self.spec.attributes
        read = {p.split(".", 1)[0] for s in self.spec.attributes.values() for p in spec_paths(s)}
        read |= {c.each.split(".", 1)[0] for c in self.spec.children if c.each is not None}
        others: dict[str, AttrSpec] = {
            snake_case(name): _Rest(name)
            for name in self.root
            if name not in read and not _SECRET.search(name)
        }
        # The names of tags are a person's own, so they stay as written. A few types keep them
        # under a name of their own.
        held = next((n for n in _TAG_PROPERTIES if n.partition(".")[0] in self.root), None)
        if held is not None:
            others["tags"] = Tags(tags=held)
        return {**others, **self.spec.attributes}

    def _child(self, child: ChildSpec, parent: Resource) -> None:
        if child.when is not None:
            wanted = self._read(child.when, self.root)
            if wanted in (_ABSENT, None, False) or str(wanted).lower() == "false":
                return
        base = f"{self.prefix}{child.type}.{self.item.key}"
        if parent.address.endswith("]"):
            base += parent.address[parent.address.rindex("[") :]
        if child.each is None:
            self._add_child(child, parent, base, self.root, "")
            return
        items = self._read(child.each, self.root)
        if items is _ABSENT or items is None:
            return
        head = child.each.split(".", 1)[0]
        if not isinstance(items, list):
            unknown = items if isinstance(items, Unknown) else Unknown.of(f"{head} is not a list")
            self._add_child(child, parent, f"{base}[*]", {}, head)
            self._record(f"{base}[*]", "count", unknown, head)
            return
        for index, item in enumerate(items):
            self._add_child(child, parent, f"{base}[{index}]", item, head)

    def _add_child(
        self,
        child: ChildSpec,
        parent: Resource,
        address: str,
        scope: Any,  # noqa: ANN401
        within: str,
    ) -> None:
        resource = self._resource(
            address, child.type, parent.name, "managed", scope, within, child.attributes
        )
        attributes = dict(resource.attributes)
        placement = parent.placement
        if child.link is not None:
            attributes[child.link] = AttrValue.unknown(
                f"{AFTER_APPLY}{parent.address}", self.item.origin
            )
            if child.link == "subnet_id":  # what a subnet is linked with is in that subnet
                placement = placement.model_copy(update={"subnet_id": attributes[child.link]})
        self.out.resources[address] = resource.model_copy(
            update={"attributes": attributes, "placement": placement}
        )
        for ref in child.references:
            self._reference(address, ref, scope)

    def _reference(self, address: str, ref: Reference, scope: Any) -> None:  # noqa: ANN401
        found = self._read(ref.path, scope)
        values = found if isinstance(found, list) else [found]
        texts = [v for v in values if isinstance(v, str)]
        texts.extend(
            reason
            for v in values
            if isinstance(v, Unknown)
            for reason in sorted(v.reasons)
            if reason.startswith(AFTER_APPLY)
        )
        if texts:
            self.pending.append(PendingReference(address, ref.attribute, ref.type, texts))

    # Values

    def _read(self, path: str, scope: Any) -> Any:  # noqa: ANN401
        if path == ".":
            return scope
        if path.startswith("^"):
            return read_path(self.root, path[1:])
        return read_path(scope, path)

    def _first(self, paths: str | Sequence[str], scope: Any) -> Any:  # noqa: ANN401
        for path in [paths] if isinstance(paths, str) else paths:
            value = self._read(path, scope)
            if value is not _ABSENT and value is not None:
                return value
        return _ABSENT

    def _resolve(self, spec: AttrSpec, scope: Any) -> Any:  # noqa: ANN401
        match spec:
            case _Rest():
                return snake_keys(self._read(str(spec), scope))
            case str() | list():
                return self._first(spec, scope)
            case Constant():
                return spec.value
            case Lookup():
                return self._lookup(spec, scope)
            case Cast():
                found = self._first(spec.source, scope)
                if found is _ABSENT and spec.default is not None:
                    return Documented(spec.default)
                return cast_value(found, spec.kind)
            case Tags():
                return _tag_map(self._read(spec.tags, scope), spec)
            case Hook():
                return self.hooks[spec.hook](scope if isinstance(scope, Mapping) else self.root)
            case Nested():
                return self._nested(spec, scope)

    def _lookup(self, spec: Lookup, scope: Any) -> Any:  # noqa: ANN401
        value = self._first(spec.source, scope)
        if value is _ABSENT and self.item.existing:
            return value  # the code only names it, so there is nothing to settle here
        if value is _ABSENT and spec.default is not None:
            return Documented(spec.default)
        if value is _ABSENT and spec.missing is not None:
            return Unknown.of(spec.missing)
        if value is _ABSENT or isinstance(value, Unknown):
            return value
        key = str(value).lower() if isinstance(value, bool) else str(value)
        if key in spec.values:
            return spec.values[key]
        if spec.otherwise == "drop":
            return _ABSENT
        if spec.otherwise == "unknown":
            return Unknown.of(f"{key} is not a value this version knows")
        return value

    def _nested(self, spec: Nested, scope: Any) -> Any:  # noqa: ANN401
        items: Any = [scope]
        if spec.each is not None:
            items = self._read(spec.each, scope)
            if items is _ABSENT or items is None or isinstance(items, Unknown):
                return items
            if isinstance(items, Mapping):
                items = [items]
            if not isinstance(items, list):
                return _ABSENT
        blocks: list[Any] = []
        for item in items:
            if isinstance(item, Unknown):
                blocks.append(item)
                continue
            block = {k: self._resolve(v, item) for k, v in spec.attributes.items()}
            block = {k: v for k, v in block.items() if v is not _ABSENT and v is not None}
            if any(not isinstance(v, Documented) for v in block.values()):
                block = {k: v.value if isinstance(v, Documented) else v for k, v in block.items()}
                blocks.append(block)
        return blocks or _ABSENT

    def _value(self, value: Any, spec: AttrSpec, within: str) -> AttrValue:  # noqa: ANN401
        origin = self.item.origin
        unknown = _find_unknown(value)
        plain = _strip_unknown(value)
        if unknown is not None:
            return AttrValue(
                value=plain, source=Source.UNKNOWN, reason=unknown.reason_text(), origin=origin
            )
        assumed = _find_assumed(value)
        if assumed is not None:
            return AttrValue(
                value=plain, source=Source.ASSUMED, reason=assumed.reason, origin=origin
            )
        source = Source.CODE
        if isinstance(spec, Constant):
            source = Source.DEFAULT
        else:
            path = within or _first_path(spec).lstrip("^")
            while path and source is Source.CODE:
                if path in self.item.default_paths:
                    source = Source.DEFAULT
                elif path in self.item.variable_paths:
                    source = Source.VARIABLE
                path = path.rpartition(".")[0]
        return AttrValue(value=plain, source=source, origin=origin)

    def _placement(self, spec: PlacementSpec) -> Placement:
        placement = Placement(region=self.item.region)
        for key, paths in (
            ("region", spec.region),
            ("zone", spec.zone),
            ("network_id", spec.network),
            ("subnet_id", spec.subnet),
        ):
            value = self._first(paths, self.root) if paths else _ABSENT
            if value is not _ABSENT:
                setattr(placement, key, self._value(value, paths, ""))
        return placement

    def _record(self, address: str, attribute: str, unknown: Unknown, path: str) -> None:
        path = path.lstrip("^")
        head = path.split(".", 1)[0]
        missing = sorted(unknown.params)
        self.out.unknowns.append(
            UnknownRecord(
                address=address,
                attribute=attribute,
                reason=unknown.reason_text(),
                fillable=bool(missing),
                variable=self.item.variable_paths.get(path, self.item.variable_paths.get(head)),
                depends_on_vars=missing,
            )
        )


def read_path(value: Any, path: str) -> Any:  # noqa: ANN401
    """Read ``A.0.B`` or ``A.*.B`` from nested values.

    Returns:
        The value; an ``Unknown`` met on the way; a list for a path with ``*``; or a sentinel
        that :func:`is_absent` recognises when nothing is set there.
    """
    current = value
    parts = path.split(".")
    for position, part in enumerate(parts):
        if isinstance(current, Unknown):
            return current
        if part == "*":
            if not isinstance(current, list):
                return _ABSENT
            rest = ".".join(parts[position + 1 :])
            found = [read_path(item, rest) if rest else item for item in current]
            return [item for item in found if item is not _ABSENT]
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return _ABSENT
    return current


def is_absent(value: object) -> bool:
    """Whether :func:`read_path` found nothing."""
    return value is _ABSENT


def _type_of(spec: TypeSpec, properties: Mapping[str, Any]) -> str:
    choice = spec.type_choice
    if choice is not None:
        value = read_path(properties, choice.path)
        if choice.present is not None and value is not _ABSENT and value is not None:
            return choice.present
        if isinstance(value, str | bool | int):
            key = str(value).lower() if isinstance(value, bool) else str(value)
            return choice.values.get(key, spec.type)
    return spec.type


_TAG_PROPERTIES: Final = (
    *("Tags", "AccessPointTags", "BackupPlanTags", "BackupVaultTags", "FileSystemTags"),
    *("HealthCheckTags", "HostedZoneTags", "IdentityPoolTags", "UserPoolTags"),
    "TagSpecifications.0.Tags",
)
"""Where CloudFormation's types have the tags of a resource."""


class _Rest(str):
    """The path of a property kept by :attr:`~.schema.TypeSpec.rest`."""

    __slots__ = ()


def snake_case(name: str) -> str:
    """Return a property name as Terraform writes it: ``DBClusterArn`` is ``db_cluster_arn``."""
    return "_".join(w.lower() for w in _WORD.findall(name))


def snake_keys(value: Any) -> Any:  # noqa: ANN401
    """Return a property with every name in it in snake case and objects as blocks."""
    if isinstance(value, Mapping):
        return [_snake_block(value)]
    return [_snake_inner(v) for v in value] if isinstance(value, list) else value


def _snake_block(value: Mapping[str, Any]) -> dict[str, Any]:
    return {snake_case(k): snake_keys(v) for k, v in value.items() if not _SECRET.search(k)}


def _snake_inner(value: Any) -> Any:  # noqa: ANN401
    return _snake_block(value) if isinstance(value, Mapping) else snake_keys(value)


def cast_value(value: Any, kind: str) -> Any:  # noqa: ANN401
    """Read ``value`` as ``number``, ``bool``, ``text``, ``list`` or ``json`` text.

    An unknown and a value that is not set stay as they are.
    """
    if value is _ABSENT or value is None or isinstance(value, Unknown):
        return value
    match kind:
        case "number":
            return _number(value)
        case "bool":
            return _flag(value)
        case "text":
            return str(value).lower() if isinstance(value, bool) else str(value)
        case "list":
            return value if isinstance(value, list) else [value]
        case _:
            text = value if isinstance(value, str) else _json_text(value)
            unknown = _find_unknown(value)
            return text if unknown is None else unknown.with_text(text)


def _json_text(value: Any) -> str:  # noqa: ANN401
    return json.dumps(_strip_unknown(value), separators=(",", ":"), ensure_ascii=False)


def _number(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        found = float(text)
    except ValueError:
        found = float("nan")
    if not math.isfinite(found):
        return _misread(f"{text[:80]!r} is not a number")
    return int(found) if found.is_integer() else found


def _flag(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "false"):
        return text == "true"
    return _misread(f"{text[:80]!r} is neither true nor false")


def _misread(reason: str) -> Unknown:
    return Unknown(frozenset({reason}), text="${unknown}")


def _tag_map(value: Any, spec: Tags) -> Any:  # noqa: ANN401
    if value is _ABSENT or value is None or isinstance(value, Unknown | Mapping):
        return value
    if not isinstance(value, list):
        return _ABSENT
    pairs = [t for t in value if isinstance(t, Mapping) and isinstance(t.get(spec.key), str)]
    return {t[spec.key]: t.get(spec.value) for t in pairs}


def _first_path(spec: AttrSpec) -> str:
    match spec:
        case str():
            return spec
        case list():
            return spec[0] if spec else ""
        case Lookup() | Cast():
            return spec.source if isinstance(spec.source, str) else spec.source[0]
        case Hook():
            return spec.reads[0] if spec.reads else ""
        case Tags():
            return spec.tags
        case Nested():
            if spec.each is not None:
                return spec.each
            return next((_first_path(s) for s in spec.attributes.values()), "")
        case _:
            return ""


def spec_paths(spec: AttrSpec) -> list[str]:
    """Return every path a mapping reads; paths inside ``each`` are written ``Items.*.Name``."""
    match spec:
        case str():
            return [spec]
        case list():
            return list(spec)
        case Lookup() | Cast():
            return [spec.source] if isinstance(spec.source, str) else list(spec.source)
        case Tags():
            return [spec.tags]
        case Hook():
            return list(spec.reads)
        case Nested():
            inner = [p for s in spec.attributes.values() for p in spec_paths(s)]
            if spec.each is None:
                return inner
            within = f"{spec.each}.*"
            return [spec.each, *(within if p == "." else _joined(within, p) for p in inner)]
        case _:
            return []


def type_paths(spec: TypeSpec) -> list[str]:
    """Return every path the mapping of a type reads, those of its children included."""
    out = [*spec.name_from, *(p for s in spec.attributes.values() for p in spec_paths(s))]
    out += [r.path for r in spec.references]
    place = spec.placement
    out += [*place.region, *place.zone, *place.network, *place.subnet]
    out += [p for p in (spec.count, spec.type_choice and spec.type_choice.path) if p]
    for child in spec.children:
        within = f"{child.each}.*" if child.each else ""
        inner = [p for s in child.attributes.values() for p in spec_paths(s)]
        inner += [r.path for r in child.references]
        out += [p for p in (child.each, child.when) if p]
        for path in inner:
            if path == ".":
                out.append(within)
            else:
                out.append(_joined(within, path) if within else path.removeprefix("^"))
    return out


def _joined(within: str, path: str) -> str:
    return path[1:] if path.startswith("^") else f"{within}.{path}"


def _find_unknown(value: Any) -> Unknown | None:  # noqa: ANN401
    if isinstance(value, Unknown):
        return value
    children: list[Any] = []
    if isinstance(value, Mapping):
        children = list(value.values())
    elif isinstance(value, list):
        children = value
    found = [u for u in map(_find_unknown, children) if u is not None]
    return functools.reduce(Unknown.merge, found) if found else None


def _find_assumed(value: Any) -> Assumed | None:  # noqa: ANN401
    if isinstance(value, Assumed):
        return value
    children = value.values() if isinstance(value, Mapping) else value
    if not isinstance(value, Mapping | list):
        return None
    return next((a for a in map(_find_assumed, children) if a is not None), None)


def _with_direct(
    edges: list[Edge], pending: Sequence[PendingReference], resources: Mapping[str, Resource]
) -> list[Edge]:
    """Add the references that name a resource of the template instead of a cloud name."""
    found = {(e.source, e.target, e.attribute): e for e in edges}
    for ref in pending:
        for text in ref.values:
            target = text.removeprefix(AFTER_APPLY)
            if target != text and target in resources and target != ref.source:
                found.setdefault(
                    (ref.source, target, ref.attribute),
                    Edge(
                        source=ref.source,
                        target=target,
                        kind=EdgeKind.REFERENCE,
                        attribute=ref.attribute,
                    ),
                )
    return [found[k] for k in sorted(found, key=lambda k: (k[0], k[1], k[2] or ""))]


def _strip_unknown(value: Any) -> JSONValue:  # noqa: ANN401
    """Write a value as JSON: an unknown becomes its text when it has one, or ``null``."""
    if isinstance(value, Unknown):
        return value.text
    if isinstance(value, Mapping):
        return {str(k): _strip_unknown(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_strip_unknown(v) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return str(value)


def _only_after_apply(unknown: Unknown) -> bool:
    return all(r.startswith(AFTER_APPLY) for r in unknown.reasons)
