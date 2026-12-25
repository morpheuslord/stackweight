"""A fast, bounded reader for YAML streams of Kubernetes objects.

Stacks hold thousands of small documents, so this reader builds plain values straight from
parser events (libyaml's when PyYAML has it) in one pass. It differs from
:mod:`stackweight.yamlsafe` in three ways that matter here:

- each ``---`` document is read on its own, so one broken document costs only itself;
- plain text follows the rules ``kubectl`` applies: no dates and no base-60 numbers, which
  would turn the port mapping ``22:22`` into a number;
- every mapping remembers its line.

The same limits hold: size, nesting, and what aliases may add once expanded. Only the
standard data tags are read; any other tag refuses the document.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final

import yaml
from yaml.events import (
    AliasEvent,
    DocumentStartEvent,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
    SequenceEndEvent,
    SequenceStartEvent,
)

from stackweight.yamlsafe import (
    MAX_YAML_ALIAS_NODES,
    MAX_YAML_BYTES,
    MAX_YAML_DEPTH,
    MarkedDict,
)

__all__ = ["MAX_DOCUMENTS", "Document", "plain_scalar", "read_documents"]

MAX_DOCUMENTS: Final = 50_000
"""Most documents one stream may hold."""

_LOADER: Final[type[Any]] = getattr(yaml, "CLoader", yaml.Loader)
"""Only its event parser is used; nothing is constructed by it."""

_START: Final = re.compile(r"^---(?=[ \t\r\n]|\Z)", re.MULTILINE)
_NULLS: Final = frozenset({"", "~", "null", "Null", "NULL"})
_TRUE: Final = frozenset({"true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"})
_FALSE: Final = frozenset({"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"})
_INT: Final = re.compile(r"[-+]?(?:0b[01]+|0o?[0-7]+|0x[0-9a-fA-F]+|[1-9][0-9]*|0)")
_FLOAT: Final = re.compile(r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
_MAX_DIGITS: Final = 40
_TAG: Final = "tag:yaml.org,2002:"
_SPECIAL: Final = {".inf": math.inf, "+.inf": math.inf, "-.inf": -math.inf, ".nan": math.nan}


@dataclass(frozen=True, slots=True)
class Document:
    """One document of a stream.

    Attributes:
        line: The one-based line it starts on.
        data: Its value, or ``None`` when it could not be read.
        problem: Why it could not be read, with the line, never the document's text.
    """

    line: int
    data: Any
    problem: str | None = None


class _Refused(Exception):
    """A document breaks a limit or uses something that is not plain data."""


@lru_cache(maxsize=65_536)
def plain_scalar(text: str) -> object:
    """Return what an unquoted scalar stands for."""
    if text in _NULLS:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    first = text[0]
    if first not in "0123456789+-." or len(text) > _MAX_DIGITS:
        return text
    if _INT.fullmatch(text):
        sign = -1 if first == "-" else 1
        digits = text.lstrip("+-")
        for prefix, base in (("0b", 2), ("0x", 16), ("0o", 8)):
            if digits.startswith(prefix):
                return sign * int(digits[2:], base)
        octal = len(digits) > 1 and digits[0] == "0"
        return sign * int(digits, 8 if octal else 10)
    if _FLOAT.fullmatch(text):
        value = float(text)
        return value if math.isfinite(value) else text
    return _SPECIAL.get(text.lower(), text)


class _Reader:
    """Builds one document's value from its events."""

    def __init__(self, text: str, line: int) -> None:
        self.offset = line
        self.events: Iterator[Any] = iter(yaml.parse(text, Loader=_LOADER))
        self.anchors: dict[str, tuple[object, int] | None] = {}
        self.added = 0
        self.nodes = 0

    def read(self) -> object:
        for event in self.events:
            if isinstance(event, DocumentStartEvent):
                value = self.node(next(self.events), 0)
                for later in self.events:
                    if isinstance(later, DocumentStartEvent):
                        raise _Refused("a second document starts without ---")
                return value
        return None

    def node(self, event: Any, depth: int) -> object:  # noqa: ANN401
        if isinstance(event, ScalarEvent):
            value = self.scalar(event)
            self.nodes += 1
            if event.anchor is not None:
                self.anchors[event.anchor] = (value, 1)
            return value
        if isinstance(event, AliasEvent):
            return self.alias(event)
        if depth >= MAX_YAML_DEPTH:
            raise _Refused(f"nested more than {MAX_YAML_DEPTH} levels deep")
        before = self.nodes
        if event.anchor is not None:
            self.anchors[event.anchor] = None
        made: object
        if isinstance(event, MappingStartEvent):
            self.tag(event, "map")
            made = self.mapping(event, depth)
        else:
            self.tag(event, "seq")
            made = self.sequence(depth)
        self.nodes += 1
        if event.anchor is not None:
            self.anchors[event.anchor] = (made, self.nodes - before)
        return made

    def tag(self, event: MappingStartEvent | SequenceStartEvent, kind: str) -> None:
        if event.tag is not None and event.tag not in ("!", _TAG + kind):
            raise _Refused(f"tag not allowed at line {self.line(event)}")

    def line(self, event: Any) -> int:  # noqa: ANN401
        return self.offset + int(event.start_mark.line)

    def sequence(self, depth: int) -> list[object]:
        out: list[object] = []
        for event in self.events:
            if isinstance(event, SequenceEndEvent):
                return out
            out.append(self.node(event, depth + 1))
        return out  # pragma: no cover - the parser always closes what it opens

    def mapping(self, start: MappingStartEvent, depth: int) -> MarkedDict:
        out = MarkedDict()
        out.line = self.line(start)
        merged: list[object] = []
        for event in self.events:
            if isinstance(event, MappingEndEvent):
                break
            key = self.node(event, depth + 1)
            value = self.node(next(self.events), depth + 1)
            if key == "<<" and isinstance(event, ScalarEvent) and event.implicit[0]:
                merged.extend(value if isinstance(value, list) else [value])
                continue
            if isinstance(key, bool | int | float) or key is None:
                key = _key(event)
            if not isinstance(key, str):
                raise _Refused(f"a mapping key at line {self.line(event)} is not text")
            out[key] = value
        for extra in merged:
            if not isinstance(extra, dict):
                raise _Refused(f"<< at line {self.line(start)} needs a mapping")
            for key, value in extra.items():
                out.setdefault(key, value)
        return out

    def alias(self, event: AliasEvent) -> object:
        name = event.anchor or ""
        if name not in self.anchors:
            raise _Refused(f"undefined alias at line {self.line(event)}")
        found = self.anchors[name]
        if found is None:
            raise _Refused(f"recursive alias at line {self.line(event)}")
        value, size = found
        self.added += size
        self.nodes += size
        if self.added > MAX_YAML_ALIAS_NODES:
            raise _Refused(f"aliases expand to more than {MAX_YAML_ALIAS_NODES} nodes")
        return value

    def scalar(self, event: ScalarEvent) -> object:
        if event.tag is None or event.tag == "!":
            return plain_scalar(event.value) if event.implicit[0] else event.value
        kind = event.tag.removeprefix(_TAG)
        if kind in ("str", "binary"):
            return event.value
        if kind in ("int", "float", "bool", "null"):
            return plain_scalar(event.value)
        raise _Refused(f"tag not allowed at line {self.line(event)}")


def _holds_something(part: str) -> bool:
    """Whether a document has more than blank lines and comments."""
    return any((line := raw.strip()) and line[0] != "#" for raw in part.split("\n"))


def _key(event: object) -> str | None:
    """A key such as ``8080:`` or ``on:`` is the text written, as JSON objects need."""
    return str(event.value) if isinstance(event, ScalarEvent) else None


def _describe(error: yaml.YAMLError, line: int) -> str:
    if isinstance(error, yaml.MarkedYAMLError):
        mark = error.problem_mark or error.context_mark
        problem = error.problem or error.context or "invalid YAML"
        return f"{problem} at line {line + mark.line if mark is not None else line}"
    return "invalid characters in the file"


def read_documents(text: str) -> list[Document]:
    """Read every document of a YAML (or JSON) stream.

    Args:
        text: The stream.

    Returns:
        The documents that hold something, in order. One that is broken or over a limit has
        a ``problem`` and no data.
    """
    if len(text) > MAX_YAML_BYTES:
        return [Document(1, None, f"larger than {MAX_YAML_BYTES} bytes")]
    text = text.removeprefix("\ufeff")
    starts = [m.start() for m in _START.finditer(text)]
    if not starts or starts[0] != 0:
        starts.insert(0, 0)
    out: list[Document] = []
    line = 1
    if len(starts) > MAX_DOCUMENTS:
        return [Document(1, None, f"more than {MAX_DOCUMENTS} documents")]
    for index, start in enumerate(starts):
        part = text[start : starts[index + 1] if index + 1 < len(starts) else len(text)]
        here, line = line, line + part.count("\n")
        if not _holds_something(part.removeprefix("---")):
            continue
        try:
            data = _Reader(part, here).read()
        except _Refused as exc:
            out.append(Document(here, None, str(exc)))
        except yaml.YAMLError as exc:
            out.append(Document(here, None, _describe(exc, here)))
        except (RecursionError, ValueError):
            out.append(Document(here, None, f"could not be read at line {here}"))
        else:
            if data is not None:
                out.append(Document(here, data))
    return out
