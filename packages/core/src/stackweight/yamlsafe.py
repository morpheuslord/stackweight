"""A safe YAML loader with limits on size, aliases and nesting.

Every YAML file in an uploaded stack is hostile until proven otherwise. The loader:

- builds only plain data: the standard YAML 1.1 safe tags, plus Ansible's ``!vault``
  (loaded as :class:`VaultValue`, an ``Unknown``) and ``!unsafe`` (loaded as
  :class:`UnsafeText`). Any other tag, including every ``!!python/...`` tag, is refused;
- counts alias references, and the nodes they add, with nested aliases expanded, so an alias
  bomb such as "billion laughs" fails while composing instead of when a consumer walks the
  result;
- refuses recursive aliases, documents over a byte limit and documents nested too deeply.

Three options change what a load returns. ``timestamps_as_text`` keeps dates and times as the
text written, as Terraform's ``yamldecode`` and JSON output need. ``track_lines`` loads every
mapping as a :class:`MarkedDict` that records the line it starts on, so parsers can point at
the source of each item. ``core_schema`` reads plain values as YAML 1.2 does, where ``on``, ``yes``
and ``12:30`` are text, for the tools that follow that version.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Final, Protocol, cast

import yaml
from yaml.composer import Composer
from yaml.events import AliasEvent, NodeEvent
from yaml.nodes import Node
from yaml.reader import ReaderError
from yaml.scanner import ScannerError
from yaml.tokens import ScalarToken

from stackweight.characters import UNSTORABLE
from stackweight.errors import StackweightError
from stackweight.models.values import Unknown

MAX_YAML_ALIASES = 1000
"""Most alias references a load may expand, counting aliases inside aliased nodes."""

MAX_YAML_BYTES = 10_485_760
"""Largest document, in UTF-8 bytes, a load accepts (10 MiB)."""

MAX_YAML_ALIAS_NODES = 100_000
"""Most nodes that alias references may add to a load once expanded."""

MAX_YAML_DEPTH = 100
"""Deepest nesting of collections a load accepts."""

_MAX_INT_BITS = 4096
"""Longest whole number read; Python refuses to write numbers much longer than that as text."""

VAULT_REASON = "ansible vault encrypted"
"""The reason carried by every :class:`VaultValue`."""


class YamlLoadError(StackweightError):
    """A YAML document could not be loaded: bad syntax, a refused tag, or a broken limit.

    Messages give the problem and its line and column, never the document's text.
    """


class YamlLimitExceeded(YamlLoadError):
    """A YAML document broke the size, alias or nesting limit."""


@dataclass(frozen=True, slots=True)
class VaultValue(Unknown):
    """A value encrypted with Ansible Vault. The ciphertext is not kept."""

    reasons: frozenset[str] = field(default=frozenset({VAULT_REASON}))


class UnsafeText(str):
    """Text marked ``!unsafe`` in Ansible: used as written and never templated."""

    __slots__ = ()


class MarkedDict(dict[Any, Any]):
    """A mapping loaded with ``track_lines``: a plain ``dict`` with the line it starts on.

    Attributes:
        line: One-based line of the mapping's first key, or ``None`` when built in code.
    """

    __slots__ = ("line",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Build the mapping as ``dict`` does, with no line."""
        super().__init__(*args, **kwargs)
        self.line: int | None = None


@dataclass(frozen=True, slots=True)
class _Limits:
    aliases: int
    alias_nodes: int
    depth: int


@dataclass(slots=True)
class _Tally:
    """Alias references and nodes inside a node, with every alias expanded."""

    aliases: int = 0
    nodes: int = 0


class _LimitedComposer(Composer):
    """A composer that counts expanded aliases, their size and nesting while composing.

    Aliases share the node they point to, so loading stays cheap, but anything that walks
    the result visits each alias in full. The counts below bound that walk: the number of
    alias references and the number of nodes they add, both with nested aliases expanded.
    Merge keys (``<<: *x``) are aliases too, so the entries they copy are counted.
    """

    def _limit(self, limits: _Limits) -> None:
        """Set the limits; call it before composing."""
        self._limits = limits
        self._added = _Tally()
        self._frames: list[_Tally] = []
        # Expanded size of each anchored node; None while that node is still composing.
        self._anchored: dict[str, _Tally | None] = {}

    def compose_document(self) -> Node | None:
        self._anchored = {}
        node: Node | None = super().compose_document()
        return node

    def compose_node(self, parent: Node | None, index: Any) -> Node | None:  # noqa: ANN401
        if isinstance(_peek(self), AliasEvent):
            self._count_alias(_peek(self))
            alias: Node | None = super().compose_node(parent, index)
            return alias
        if len(self._frames) >= self._limits.depth:
            msg = f"document nested more than {self._limits.depth} levels deep"
            raise YamlLimitExceeded(msg)
        event = _peek(self)
        anchor = event.anchor if isinstance(event, NodeEvent) else None
        if anchor is not None and anchor not in self._anchored:
            self._anchored[anchor] = None
        inner = _Tally()
        self._frames.append(inner)
        try:
            node: Node | None = super().compose_node(parent, index)
        finally:
            self._frames.pop()
        size = _Tally(aliases=inner.aliases, nodes=inner.nodes + 1)
        if anchor is not None:
            self._anchored[anchor] = size
        self._add_to_parent(size)
        return node

    def _add_to_parent(self, size: _Tally) -> None:
        if self._frames:
            self._frames[-1].aliases += size.aliases
            self._frames[-1].nodes += size.nodes

    def _count_alias(self, event: yaml.Event) -> None:
        anchor = event.anchor if isinstance(event, NodeEvent) else None
        if anchor is None or anchor not in self._anchored:
            return  # PyYAML reports the undefined alias
        target = self._anchored[anchor]
        if target is None:
            msg = f"recursive alias at {_where(event.start_mark)}"
            raise YamlLimitExceeded(msg)
        cost = _Tally(aliases=1 + target.aliases, nodes=target.nodes)
        self._added.aliases += cost.aliases
        self._added.nodes += cost.nodes
        self._add_to_parent(cost)
        if self._added.aliases > self._limits.aliases:
            msg = f"more than {self._limits.aliases} alias references after expansion"
            raise YamlLimitExceeded(msg)
        if self._added.nodes > self._limits.alias_nodes:
            msg = f"aliases expand to more than {self._limits.alias_nodes} nodes"
            raise YamlLimitExceeded(msg)


class TextLoader(yaml.SafeLoader):
    """``SafeLoader`` whose reader says where a text cannot be read, and never fails otherwise.

    PyYAML's own fails with a plain ``ValueError`` on an escape above 10FFFF. It reads the escapes
    D800 to DFFF, which are halves of a character that no file or database takes; two that belong
    together, as JSON writes characters outside Unicode's first plane, are joined here. U+FFFD
    stands for the character 0, which PostgreSQL refuses (:mod:`stackweight.characters`).
    """

    def scan_flow_scalar(self, style: str) -> ScalarToken:
        """Read a quoted text."""
        start = self.get_mark()
        try:
            token: ScalarToken = super().scan_flow_scalar(style)
            if style == '"':
                token.value = token.value.encode("utf-16", "surrogatepass").decode("utf-16")
                token.value = token.value.replace("\0", "\ufffd")
        except (ValueError, OverflowError):  # Python 3.12 has the second for the largest numbers
            problem = "found an escape that stands for no character in the quoted text"
            raise ScannerError(None, None, problem, start) from None
        return token

    def scan_yaml_directive_number(self, start_mark: yaml.Mark) -> int:
        """Read one part of the version in ``%YAML 1.1``."""
        try:
            number: int = super().scan_yaml_directive_number(start_mark)
        except ValueError:
            raise ScannerError(None, None, "found a version that is too long", start_mark) from None
        return number


# libyaml reads several times faster; the published PyYAML wheels all include it.
_Events: Any = yaml.cyaml.CParser if yaml.__with_libyaml__ else TextLoader  # type: ignore[attr-defined]


class _LimitedLoader(_LimitedComposer, TextLoader):
    """``SafeLoader`` that composes within limits."""

    def __init__(self, stream: str, limits: _Limits) -> None:
        super().__init__(stream)
        self._limit(limits)


class _TextNodeLoader(_LimitedComposer, TextLoader):
    """Composes nodes within limits, with PyYAML's own reader."""

    def __init__(self, stream: str, limits: _Limits) -> None:
        super().__init__(stream)
        self._limit(limits)


class _NodeLoader(_LimitedComposer, _Events, yaml.resolver.Resolver):  # type: ignore[misc]
    """Composes nodes within limits, reading events from libyaml where it is installed."""

    def __init__(self, stream: str, limits: _Limits) -> None:
        _Events.__init__(self, stream)
        _LimitedComposer.__init__(self)
        yaml.resolver.Resolver.__init__(self)
        self._limit(limits)


def _construct_undefined(_loader: yaml.SafeLoader, node: Node) -> None:
    msg = f"tag not allowed: {node.tag} at {_where(node.start_mark)}"
    raise YamlLoadError(msg)


def _construct_vault(_loader: yaml.SafeLoader, _node: Node) -> VaultValue:
    return VaultValue()


def _construct_unsafe(loader: yaml.SafeLoader, node: Node) -> UnsafeText:
    if not isinstance(node, yaml.ScalarNode):
        msg = f"!unsafe needs a plain value at {_where(node.start_mark)}"
        raise YamlLoadError(msg)
    return UnsafeText(loader.construct_scalar(node))


def _checked(
    kind: str, build: Callable[[yaml.SafeLoader, Node], object]
) -> Callable[[yaml.SafeLoader, Node], object]:
    """Return ``build`` with an error of ours when the text is not the ``kind`` it looks like."""

    def construct(loader: yaml.SafeLoader, node: Node) -> object:
        try:
            value = build(loader, node)
        except (ValueError, OverflowError, LookupError, AttributeError):
            msg = f"not {kind} at {_where(node.start_mark)}"
            raise YamlLoadError(msg) from None
        if isinstance(value, int) and value.bit_length() > _MAX_INT_BITS:
            msg = f"a number that is too long at {_where(node.start_mark)}"
            raise YamlLoadError(msg)
        return value

    return construct


def _construct_float(loader: yaml.SafeLoader, node: Node) -> float | str:
    """Return a number, or the text of ``.nan``, ``.inf`` and of one too large to hold.

    They are no size or count of anything, and JSON has no way to write them.
    """
    number: float = yaml.SafeLoader.construct_yaml_float(loader, node)  # type: ignore[arg-type]
    return number if math.isfinite(number) else str(node.value)


for _name, _kind in (
    ("bool", "true or false"),
    ("int", "a valid whole number"),
    ("float", "a valid number"),
    ("timestamp", "a valid date"),
):
    _LimitedLoader.add_constructor(
        f"tag:yaml.org,2002:{_name}",
        _checked(
            _kind,
            _construct_float
            if _name == "float"
            else yaml.SafeLoader.yaml_constructors[f"tag:yaml.org,2002:{_name}"],
        ),
    )
_LimitedLoader.add_constructor("!vault", _construct_vault)
_LimitedLoader.add_constructor("!unsafe", _construct_unsafe)
_LimitedLoader.add_constructor(None, _construct_undefined)

_TIMESTAMP_TAG = "tag:yaml.org,2002:timestamp"


class _TextTimestampLoader(_LimitedLoader):
    """Loader that leaves timestamps as the text written."""


_TextTimestampLoader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] != _TIMESTAMP_TAG]
    for first, resolvers in _LimitedLoader.yaml_implicit_resolvers.items()
}


class _TerraformLoader(_LimitedLoader):
    """Loader that reads unquoted values as Terraform's ``yamldecode`` does.

    ``010`` is ten, ``0o10`` eight and ``1e3`` a thousand. ``22:30``, ``1_000``, ``0b11`` and
    dates are text.
    """


_TerraformLoader.add_constructor(  # it has an error for infinity, which its reader gives
    "tag:yaml.org,2002:float",
    _checked("a valid number", yaml.SafeLoader.yaml_constructors["tag:yaml.org,2002:float"]),
)


def _terraform_whole(_loader: yaml.SafeLoader, node: Node) -> int:
    text = str(node.value)
    base = {"0x": 16, "0o": 8}.get(text[:2], 10)
    return int(text, base)


_TERRAFORM_VALUES: tuple[tuple[str, str, str], ...] = (
    (
        "bool",
        r"y|Y|yes|Yes|YES|true|True|TRUE|on|On|ON|n|N|no|No|NO|false|False|FALSE|off|Off|OFF",
        "yYnNtTfFoO",
    ),
    ("int", r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+", "-+0123456789"),
    (
        "float",
        r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)",
        "-+0123456789.",
    ),
    ("null", r"~|null|Null|NULL|", "~nN\0"),
    ("merge", r"<<", "<"),
)
_TerraformLoader.yaml_implicit_resolvers = {}
for _name, _pattern, _first in _TERRAFORM_VALUES:
    _TerraformLoader.add_implicit_resolver(
        f"tag:yaml.org,2002:{_name}",
        re.compile(rf"(?:{_pattern})\Z"),
        [c.strip("\0") for c in _first],
    )
_TerraformLoader.add_constructor(
    "tag:yaml.org,2002:int", _checked("a valid whole number", _terraform_whole)
)
_TerraformLoader.add_constructor(
    "tag:yaml.org,2002:bool",
    lambda _loader, node: str(node.value).lower() in ("y", "yes", "true", "on"),
)


def _construct_marked_map(loader: yaml.SafeLoader, node: Node) -> Iterator[MarkedDict]:
    data = MarkedDict()
    data.line = node.start_mark.line + 1
    yield data
    if not isinstance(node, yaml.MappingNode):  # pragma: no cover - the tag is for mappings
        return
    data.update(loader.construct_mapping(node))


class _MarkedLoader(_LimitedLoader):
    """Loader that records the line of every mapping."""


class _MarkedTextTimestampLoader(_TextTimestampLoader):
    """Loader that records mapping lines and leaves timestamps as text."""


for _marked in (_MarkedLoader, _MarkedTextTimestampLoader):
    _marked.add_constructor("tag:yaml.org,2002:map", _construct_marked_map)

_LOADERS: dict[tuple[bool, bool], type[_LimitedLoader]] = {
    (False, False): _LimitedLoader,
    (True, False): _TextTimestampLoader,
    (False, True): _MarkedLoader,
    (True, True): _MarkedTextTimestampLoader,
}


_CORE_SCHEMA: Final = (
    ("null", r"^(?:~|null|Null|NULL|)$", ["~", "n", "N", ""]),
    ("bool", r"^(?:true|True|TRUE|false|False|FALSE)$", list("tTfF")),
    ("int", r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$", list("-+0123456789")),
    (
        "float",
        r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$",
        list("-+0123456789."),
    ),
    ("merge", r"^(?:<<)$", ["<"]),
)
"""How YAML 1.2 tells plain values apart: https://yaml.org/spec/1.2.2/#103-core-schema"""


def _construct_core_int(loader: yaml.SafeLoader, node: Node) -> int:
    text = str(loader.construct_scalar(node))  # type: ignore[arg-type]
    return int(text, 8 if text[:2] == "0o" else 16 if text[:2] == "0x" else 10)


class _CoreLoader(_LimitedLoader):
    """Loader that reads plain values as YAML 1.2 does."""


_CoreLoader.yaml_implicit_resolvers = {}
for _name, _pattern, _starts in _CORE_SCHEMA:
    _CoreLoader.add_implicit_resolver(
        f"tag:yaml.org,2002:{_name}", re.compile(_pattern), list(_starts)
    )
_CoreLoader.add_constructor(
    "tag:yaml.org,2002:int", _checked("a valid whole number", _construct_core_int)
)


class _FastLoader(
    _LimitedComposer,
    _Events,  # type: ignore[misc]
    yaml.constructor.SafeConstructor,
    yaml.resolver.Resolver,
):
    """``_LimitedLoader`` with libyaml reading the text."""

    def __init__(self, stream: str, limits: _Limits) -> None:
        _Events.__init__(self, stream)
        _LimitedComposer.__init__(self)
        yaml.constructor.SafeConstructor.__init__(self)
        yaml.resolver.Resolver.__init__(self)
        self._limit(limits)


def _fast(loader_class: type[_LimitedLoader]) -> type[_FastLoader]:
    """Return a loader with the tags and value rules of ``loader_class``."""
    rules = {
        "yaml_constructors": loader_class.yaml_constructors,
        "yaml_implicit_resolvers": loader_class.yaml_implicit_resolvers,
    }
    return type(f"{loader_class.__name__}Fast", (_FastLoader,), rules)


_FAST_LOADERS: dict[type[_LimitedLoader], type[_FastLoader]] = (
    {loader: _fast(loader) for loader in (*_LOADERS.values(), _TerraformLoader, _CoreLoader)}
    if yaml.__with_libyaml__
    else {}
)


_BYTE_IN_TAG = re.compile(r"%[89a-fA-F][0-9a-fA-F]")
"""A byte past ASCII as a tag may write it, which libyaml takes without looking at it."""
_READ_DIFFERENTLY = re.compile(rf"[\t\ufeff]|!(?![^\s,\]}}])|{_BYTE_IN_TAG.pattern}")
"""Tabs, a byte order mark inside the text, a tag that is only ``!`` and a byte in a tag."""


def reader_for(text: str) -> type[Any]:
    """Return the fastest PyYAML loader for ``text``, to read events or nodes only.

    That is libyaml's, except for the halves of characters that JSON may write, which libyaml
    refuses also where two make a character, for the character 0 and for bytes in a tag.
    """
    slow = UNSTORABLE.search(text) or _BYTE_IN_TAG.search(text) or not yaml.__with_libyaml__
    return TextLoader if slow else yaml.CSafeLoader


class _Mark(Protocol):
    @property
    def line(self) -> int: ...

    @property
    def column(self) -> int: ...


def _peek(loader: Composer) -> yaml.Event:
    # The parser half of the loader has this method; the stubs leave it unannotated.
    peek = cast(Callable[[], yaml.Event], loader.peek_event)  # type: ignore[attr-defined]
    return peek()


def _where(mark: _Mark | None) -> str:
    if mark is None:
        return "unknown position"
    return f"line {mark.line + 1}, column {mark.column + 1}"


def _describe(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError):
        problem = error.problem or error.context or "invalid YAML"
        return f"{problem} at {_where(error.problem_mark or error.context_mark)}"
    if isinstance(error, ReaderError):
        return f"{error.reason} at character {error.position + 1}"
    return "invalid YAML"  # pragma: no cover - loading raises only marked and reader errors


def _check_limits(text: str, limits: _Limits, max_bytes: int) -> None:
    for name, value in (
        ("max_aliases", limits.aliases),
        ("max_alias_nodes", limits.alias_nodes),
        ("max_depth", limits.depth),
        ("max_bytes", max_bytes),
    ):
        if value <= 0:
            msg = f"{name} must be positive, got {value}"
            raise ValueError(msg)
    # Half a character counts here, and is refused with its position when the text is read.
    if len(text) > max_bytes or len(text.encode("utf-8", "surrogatepass")) > max_bytes:
        msg = f"document larger than {max_bytes} bytes"
        raise YamlLimitExceeded(msg)


def _load(text: str, limits: _Limits, *, every: bool, loader_class: type[_LimitedLoader]) -> Any:  # noqa: ANN401
    """Load with libyaml, and again with PyYAML's own reader when that finds a mistake.

    PyYAML reads some text libyaml refuses, and its messages are the ones documented. Text
    the two are known to read differently goes to PyYAML's reader at once.
    """
    fast = _FAST_LOADERS.get(loader_class)
    if fast is not None and not (_READ_DIFFERENTLY.search(text) or UNSTORABLE.search(text)):
        try:
            return _read(text, limits, every=every, loader_class=fast)
        except YamlLimitExceeded:
            raise
        except YamlLoadError:
            pass
    return _read(text, limits, every=every, loader_class=loader_class)


def _read(
    text: str,
    limits: _Limits,
    *,
    every: bool,
    loader_class: type[_LimitedLoader] | type[_FastLoader],
) -> Any:  # noqa: ANN401
    loader: _LimitedLoader | _FastLoader | None = None
    try:
        loader = loader_class(text, limits)
        if every:
            documents: list[Any] = []
            more = cast(Callable[[], bool], loader.check_data)
            while more():
                documents.append(loader.get_data())
            return documents
        return loader.get_single_data()
    except yaml.YAMLError as e:
        raise YamlLoadError(_describe(e)) from None
    except RecursionError:
        msg = "document nested too deeply to load"
        raise YamlLimitExceeded(msg) from None
    finally:
        if loader is not None:
            loader.dispose()


def load_yaml(
    text: str,
    *,
    max_aliases: int = MAX_YAML_ALIASES,
    max_bytes: int = MAX_YAML_BYTES,
    max_depth: int = MAX_YAML_DEPTH,
    max_alias_nodes: int = MAX_YAML_ALIAS_NODES,
    timestamps_as_text: bool = False,
    track_lines: bool = False,
    terraform_values: bool = False,
    core_schema: bool = False,
) -> Any:  # noqa: ANN401
    """Load one YAML document as plain data.

    Args:
        text: The document.
        max_aliases: Most alias references allowed, counting each alias's expansion.
        max_bytes: Largest document size in UTF-8 bytes.
        max_depth: Deepest nesting of collections.
        max_alias_nodes: Most nodes that aliases may add once expanded.
        timestamps_as_text: Keep dates and times as the text written.
        track_lines: Load mappings as :class:`MarkedDict` with their line.
        terraform_values: Read unquoted values as Terraform does instead; the two options above
            do not count then.
        core_schema: Read plain values as YAML 1.2 does; the same goes for the two options.

    Returns:
        The loaded value; ``None`` for an empty document.

    Raises:
        YamlLimitExceeded: The document breaks a limit or holds a recursive alias.
        YamlLoadError: The document is not valid YAML, holds more than one document, or
            uses a tag that is not allowed.
        ValueError: A limit is not positive.
    """
    limits = _Limits(aliases=max_aliases, alias_nodes=max_alias_nodes, depth=max_depth)
    _check_limits(text, limits, max_bytes)
    loader_class = _LOADERS[timestamps_as_text, track_lines]
    if terraform_values:
        loader_class = _TerraformLoader
    elif core_schema:
        loader_class = _CoreLoader
    return _load(text, limits, every=False, loader_class=loader_class)


def load_yaml_all(
    text: str,
    *,
    max_aliases: int = MAX_YAML_ALIASES,
    max_bytes: int = MAX_YAML_BYTES,
    max_depth: int = MAX_YAML_DEPTH,
    max_alias_nodes: int = MAX_YAML_ALIAS_NODES,
    timestamps_as_text: bool = False,
    track_lines: bool = False,
) -> list[Any]:
    """Load every document of a YAML stream as plain data.

    The alias limit applies to the whole stream, not to each document.

    Args:
        text: The stream.
        max_aliases: Most alias references allowed across the stream.
        max_bytes: Largest stream size in UTF-8 bytes.
        max_depth: Deepest nesting of collections.
        max_alias_nodes: Most nodes that aliases may add once expanded.
        timestamps_as_text: Keep dates and times as the text written.
        track_lines: Load mappings as :class:`MarkedDict` with their line.

    Returns:
        One value per document, in order; an empty list for an empty stream.

    Raises:
        YamlLimitExceeded: The stream breaks a limit or holds a recursive alias.
        YamlLoadError: The stream is not valid YAML or uses a tag that is not allowed.
        ValueError: A limit is not positive.
    """
    limits = _Limits(aliases=max_aliases, alias_nodes=max_alias_nodes, depth=max_depth)
    _check_limits(text, limits, max_bytes)
    loader_class = _LOADERS[timestamps_as_text, track_lines]
    documents: list[Any] = _load(text, limits, every=True, loader_class=loader_class)
    return documents


def compose_yaml(
    text: str,
    *,
    max_aliases: int = MAX_YAML_ALIASES,
    max_bytes: int = MAX_YAML_BYTES,
    max_depth: int = MAX_YAML_DEPTH,
    max_alias_nodes: int = MAX_YAML_ALIAS_NODES,
) -> Node | None:
    """Read one YAML document as nodes, for formats with their own tags.

    Nothing is constructed, so a tag such as ``!Sub`` is only a name on its node and the
    caller decides what it means. An alias gives the same node object again.

    Args:
        text: The document.
        max_aliases: Most alias references allowed, counting each alias's expansion.
        max_bytes: Largest document size in UTF-8 bytes.
        max_depth: Deepest nesting of collections.
        max_alias_nodes: Most nodes that aliases may add once expanded.

    Returns:
        The root node; ``None`` for an empty document.

    Raises:
        YamlLimitExceeded: The document breaks a limit or holds a recursive alias.
        YamlLoadError: The document is not valid YAML or the stream holds more than one.
        ValueError: A limit is not positive.
    """
    limits = _Limits(aliases=max_aliases, alias_nodes=max_alias_nodes, depth=max_depth)
    _check_limits(text, limits, max_bytes)
    slow = reader_for(text) is TextLoader
    return _compose(_TextNodeLoader if slow else _NodeLoader, text, limits)


def _compose(
    loader_class: type[_NodeLoader | _TextNodeLoader], text: str, limits: _Limits
) -> Node | None:
    loader: _NodeLoader | _TextNodeLoader | None = None
    try:
        loader = loader_class(text, limits)
        node: Node | None = loader.get_single_node()
    except yaml.YAMLError as e:
        raise YamlLoadError(_describe(e)) from None
    except RecursionError:
        msg = "document nested too deeply to load"
        raise YamlLimitExceeded(msg) from None
    finally:
        if loader is not None:
            loader.dispose()
    return node


def repeated_keys(text: str) -> list[tuple[str, int]]:
    """Return each key given twice in one mapping, as a dotted path with its second line.

    YAML forbids it and loaders keep the last one without a word, so what was written first is
    lost. ``text`` is a document that loads.
    """
    root = compose_yaml(text)
    found: list[tuple[str, int]] = []
    todo: list[tuple[str, Node]] = [("", root)] if root is not None else []
    seen: set[int] = set()  # an alias gives the same node again
    while todo:
        path, node = todo.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, yaml.SequenceNode):
            todo.extend((f"{path}[{i}]", item) for i, item in enumerate(node.value))
        elif isinstance(node, yaml.MappingNode):
            keys: set[str] = set()
            for key, value in node.value:
                name = key.value if isinstance(key, yaml.ScalarNode) else ""
                inner = f"{path}.{name}" if path else name
                if name in keys and name != "<<":
                    found.append((inner, key.start_mark.line + 1))
                keys.add(name)
                todo.append((inner, value))
    return sorted(found, key=lambda item: item[1])
