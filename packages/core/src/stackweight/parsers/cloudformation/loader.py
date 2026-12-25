"""Load a CloudFormation template, YAML or JSON, as plain data that remembers its lines.

The short tags of YAML templates (``!Sub``, ``!GetAtt``) become the long forms that JSON
templates use (``{"Fn::Sub": ...}``), so everything after this module sees one form. Numbers
that lose text when read as numbers stay text: ``Version: 1.30`` is ``"1.30"``, not ``1.3``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from stackweight.errors import StackweightError
from stackweight.ingest.finders import MAX_TEMPLATE_BYTES
from stackweight.models.values import Origin
from stackweight.yamlsafe import YamlLoadError, compose_yaml

__all__ = [
    "MAX_DEPTH",
    "SECTIONS",
    "Template",
    "TemplateError",
    "load_template",
    "parse_template",
    "well_formed",
]

MAX_DEPTH: Final = 100
"""Deepest nesting of a template, and of the intrinsic functions in it."""

SECTIONS: Final = (
    *("Parameters", "Mappings", "Conditions", "Resources", "Outputs", "Metadata", "Globals"),
    *("Transform", "Rules", "Hooks", "Description", "AWSTemplateFormatVersion"),
)
"""The top-level sections a template can have."""

_YAML_TAG: Final = "tag:yaml.org,2002:"
_TRUE: Final = frozenset({"true", "yes", "on"})
_INT: Final = re.compile(r"[-+]?(?:0|[1-9][0-9]*)")
_PLAIN_TAGS: Final = frozenset({"Ref", "Condition"})
_JSON_MARK: Final = re.compile(r'"(?:[^"\\\n]|\\.)*"|[{}\[\]:\n]')
_LINE: Final = re.compile(r"line (\d+)")
_SURROGATE: Final = re.compile(r"\\u[dD][89a-fA-F]")
"""An escape for half a character outside Unicode's first plane."""


class TemplateError(StackweightError):
    """A template could not be read; ``line`` is where, when that is known."""

    def __init__(self, message: str, line: int | None = None) -> None:
        """Keep the message and the line."""
        super().__init__(message)
        self.line = line


@dataclass(frozen=True, slots=True)
class Template:
    """One template file.

    Attributes:
        file: The file, relative to the stack root.
        path: The file on disk.
        document: The template as plain data, intrinsic functions in their long form. Values
            may be shared between places (YAML aliases), so nothing may change them.
        lines: One-based line of each entry of a section, by section and name.
    """

    file: str
    path: Path
    document: Mapping[str, Any]
    lines: Mapping[tuple[str, str], int] = field(default_factory=dict)

    def section(self, name: str) -> Mapping[str, Any]:
        """Return a section that holds named entries; empty when absent or malformed."""
        found = self.document.get(name)
        return found if isinstance(found, Mapping) else {}

    def origin(self, section: str, name: str) -> Origin:
        """Return where an entry of a section is."""
        return Origin(file=self.file, line=self.lines.get((section, name)))

    def transforms(self) -> list[str]:
        """Return the names of the transforms (macros) the template asks for."""
        found = self.document.get("Transform")
        items = found if isinstance(found, list) else [found]
        names = [i.get("Name") if isinstance(i, Mapping) else i for i in items]
        return [n for n in names if isinstance(n, str)]


def load_template(path: Path, stack_root: Path) -> Template:
    """Load the template at ``path``.

    Raises:
        TemplateError: The file is too large, not UTF-8, not valid YAML or JSON, or does not
            hold a mapping.
    """
    file = path.relative_to(stack_root).as_posix()
    if path.stat().st_size > MAX_TEMPLATE_BYTES:
        msg = f"larger than {MAX_TEMPLATE_BYTES // (1024 * 1024)} MiB"
        raise TemplateError(msg)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        msg = "not UTF-8 text"
        raise TemplateError(msg) from None
    document, lines = parse_template(text)
    return Template(file=file, path=path, document=document, lines=lines)


def parse_template(text: str) -> tuple[dict[str, Any], dict[tuple[str, str], int]]:
    """Return a template's data, and the line of each entry of its sections.

    Raises:
        TemplateError: The text is not a YAML or JSON mapping within the limits.
    """
    if text.lstrip()[:1] == "{":
        try:
            loaded = json.loads(text, parse_float=_number, parse_constant=str)
        except (ValueError, RecursionError):
            loaded = None  # a YAML flow mapping, or JSON whose error YAML describes as well
        if isinstance(loaded, dict):
            return well_formed(_checked(loaded), text), _json_lines(text)
    try:
        node = compose_yaml(text, max_bytes=MAX_TEMPLATE_BYTES, max_depth=MAX_DEPTH)
    except YamlLoadError as exc:
        found = _LINE.search(str(exc))
        raise TemplateError(str(exc), int(found[1]) if found else None) from None
    if not isinstance(node, MappingNode):
        msg = "not a template: the file holds no mapping"
        raise TemplateError(msg)
    document = _Builder().build(node)
    return document, _node_lines(node)


def well_formed[T](data: T, text: str) -> T:
    r"""Return the data read from ``text`` without halves of characters.

    An escape such as ``\ud83d`` alone is valid JSON, but the character it makes cannot be
    written to a file. Two halves that belong together are joined. YAML refuses such escapes.
    """
    return _joined_halves(data) if _SURROGATE.search(text) else data


def _joined_halves(data: Any) -> Any:  # noqa: ANN401
    if isinstance(data, str):
        return data.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(data, dict):
        return {_joined_halves(k): _joined_halves(v) for k, v in data.items()}
    return [_joined_halves(v) for v in data] if isinstance(data, list) else data


def _checked(document: dict[str, Any]) -> dict[str, Any]:
    """Refuse JSON nested deeper than :data:`MAX_DEPTH`."""
    level: list[Any] = [document]
    for _ in range(MAX_DEPTH):
        level = [
            child
            for item in level
            for child in (item.values() if isinstance(item, dict) else item)
            if isinstance(child, dict | list)
        ]
        if not level:
            return document
    msg = f"document nested more than {MAX_DEPTH} levels deep"
    raise TemplateError(msg)


def _number(text: str) -> float | str:
    value = float(text)
    return value if repr(value) == text else text


class _Builder:
    """Turns YAML nodes into plain data; a node that aliases repeat is built once."""

    def __init__(self) -> None:
        self._built: dict[int, Any] = {}

    def build(self, node: Node) -> Any:  # noqa: ANN401
        if isinstance(node, ScalarNode):
            value: Any = _scalar(node)
        else:
            key = id(node)
            if key in self._built:
                return self._built[key]
            if isinstance(node, MappingNode):
                value = self._mapping(node)
            elif isinstance(node, SequenceNode):
                value = [self.build(item) for item in node.value]
            else:  # pragma: no cover - YAML has three kinds of node
                value = None
            value = _tagged(node.tag, value)
            self._built[key] = value
            return value
        return _tagged(node.tag, value)

    def _mapping(self, node: MappingNode) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, item in node.value:
            if key.tag == f"{_YAML_TAG}merge":
                merged = self.build(item)
                for part in merged if isinstance(merged, list) else [merged]:
                    if isinstance(part, dict):
                        out.update({k: v for k, v in part.items() if k not in out})
            elif isinstance(key, ScalarNode):
                out[key.value] = self.build(item)
        return out


def _scalar(node: ScalarNode) -> Any:  # noqa: ANN401
    text: str = node.value
    kind = node.tag.removeprefix(_YAML_TAG)
    if kind == "null":
        return None
    if kind == "bool":
        return text.lower() in _TRUE
    if kind == "int" and _INT.fullmatch(text):
        return int(text)
    if kind == "float":
        try:
            return _number(text)
        except ValueError:
            return text
    return text


def _tagged(tag: str, value: Any) -> Any:  # noqa: ANN401
    if not tag.startswith("!") or tag == "!":
        return value
    name = tag[1:]
    if name == "GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {name if name in _PLAIN_TAGS or "::" in name else f"Fn::{name}": value}


def _node_lines(root: MappingNode) -> dict[tuple[str, str], int]:
    lines: dict[tuple[str, str], int] = {}
    for key, section in root.value:
        if isinstance(section, MappingNode) and key.value in SECTIONS:
            for name, _ in section.value:
                if isinstance(name, ScalarNode):
                    lines[key.value, name.value] = name.start_mark.line + 1
    return lines


def _json_lines(text: str) -> dict[tuple[str, str], int]:
    """Find the line of each key two levels down, reading the text once."""
    lines: dict[tuple[str, str], int] = {}
    depth, line, section, last = 0, 1, "", ""
    for match in _JSON_MARK.finditer(text):
        mark = match.group()
        if mark == "\n":
            line += 1
        elif mark in "{[":
            depth += 1
        elif mark in "}]":
            depth -= 1
        elif mark == ":":
            if depth == 1:
                section = last
            elif depth == 2 and section in SECTIONS:
                lines.setdefault((section, last), line)
        elif depth <= 2:
            last = mark[1:-1]
    return lines
