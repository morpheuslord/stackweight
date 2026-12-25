"""Change a load file in place, leaving every comment and line that has nothing to do with it.

A load file is written by a person as much as by this program, so it is never written again
from its data. Each change finds its place through the positions the YAML reader reports and
replaces or inserts only that text. :class:`LoadText` keeps the data beside the text and
compares the two after each change, so a file that is written in an unusual way is refused
rather than damaged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from stackweight.errors import StackweightError
from stackweight.yamlsafe import load_yaml

__all__ = ["LoadText", "LoadTextError", "flow_text"]

# libyaml finds the positions many times faster; the published PyYAML wheels all include it.
_LOADER: Final[Any] = yaml.CSafeLoader if yaml.__with_libyaml__ else yaml.SafeLoader
_PLAIN: Final = re.compile(r"[A-Za-z][A-Za-z0-9_./-]*(?: [A-Za-z0-9_./-]+)*")
_MEASURE: Final = re.compile(r"\d+(?:\.\d+)?(?:ms|s|min|h|B|[KMGTP]i?B)")
_NOT_PLAIN: Final = frozenset({"true", "false", "yes", "no", "on", "off", "null", "y", "n"})

type Path = tuple[str | int, ...]


class LoadTextError(StackweightError):
    """The file is written in a way that this program can read but not change safely."""


def _scalar(value: object) -> str:
    if isinstance(value, str):
        if _PLAIN.fullmatch(value) and value.lower() not in _NOT_PLAIN:
            return value
        if _MEASURE.fullmatch(value):
            return value
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float) and value == int(value) and abs(value) < 1e15:
        value = int(value)
    return json.dumps(value)


def flow_text(value: object) -> str:
    """Return data on one line, as a person would write it in a load file."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{k}: {flow_text(v)}" for k, v in value.items()) + "}"
    if isinstance(value, Sequence) and not isinstance(value, str):
        return "[" + ", ".join(flow_text(v) for v in value) + "]"
    return _scalar(value)


def _node_at(root: Node, path: Path) -> Node | None:
    node: Node | None = root
    for part in path:
        if isinstance(node, MappingNode):
            node = next((v for k, v in node.value if k.value == part), None)
        elif isinstance(node, SequenceNode) and isinstance(part, int) and part < len(node.value):
            node = node.value[part]
        else:
            return None
    return node


def _last(node: Node) -> Node:
    """Return the last thing written inside a node; a block ends where its last part does."""
    while isinstance(node, MappingNode | SequenceNode) and not node.flow_style and node.value:
        end = node.value[-1]
        node = end[1] if isinstance(node, MappingNode) else end
    return node


def _apart(value: Any) -> Any:  # noqa: ANN401
    """Copy data so that nothing in it is shared, as YAML's ``*name`` makes it."""
    if isinstance(value, dict):
        return {k: _apart(v) for k, v in value.items()}
    return [_apart(v) for v in value] if isinstance(value, list) else value


class LoadText:
    """The text of a load file and what it says.

    Attributes:
        text: The text, with every change made so far.
        data: The same as plain data.
    """

    def __init__(self, text: str) -> None:
        """Read ``text``.

        Raises:
            LoadTextError: It is not a YAML mapping.
        """
        self.text = text if text.endswith("\n") or not text else f"{text}\n"
        data = load_yaml(self.text)
        if not isinstance(data, dict):
            msg = "the load file is not a list of settings"
            raise LoadTextError(msg)
        self.data: dict[str, Any] = data

    def _root(self) -> MappingNode:
        found = yaml.compose(self.text, Loader=_LOADER)
        if not isinstance(found, MappingNode):
            msg = "the load file is not a list of settings"
            raise LoadTextError(msg)
        return found

    def _take(self, text: str, data: dict[str, Any], what: str) -> None:
        if load_yaml(text) != data:
            msg = f"cannot add {what} without changing something else; add it by hand"
            raise LoadTextError(msg)
        self.text, self.data = text, data

    def _after(self, node: Node) -> int:
        """Return the start of the line after the last one a node takes."""
        end = _last(node).end_mark.index
        while end > 0 and self.text[end - 1] in "\r\n" and end > _last(node).start_mark.index:
            end -= 1  # a block of text ends on the line after it
        line = self.text.find("\n", end)
        return len(self.text) if line < 0 else line + 1

    def set(self, path: Path, value: object) -> None:
        """Replace one plain value.

        Raises:
            LoadTextError: There is no plain value there.
        """
        node = _node_at(self._root(), path)
        if not isinstance(node, ScalarNode):
            msg = f"{'.'.join(str(p) for p in path)} is not a plain value in the load file"
            raise LoadTextError(msg)
        data = _apart(self.data)
        inside: Any = data
        for part in path[:-1]:
            inside = inside[part]
        inside[path[-1]] = load_yaml(flow_text(value))
        start, end = node.start_mark.index, node.end_mark.index
        self._take(self.text[:start] + flow_text(value) + self.text[end:], data, "the new value")

    def add(self, path: Path, name: str, value: object) -> None:
        """Add one named entry to a mapping; see :meth:`add_all`."""
        self.add_all(path, {name: value}, [f"{name}: {flow_text(value)}"])

    def add_all(self, path: Path, entries: Mapping[str, object], lines: Sequence[str]) -> None:
        """Add named entries to a mapping, which is made when it is not there.

        Args:
            path: The mapping, such as ``("actions",)``.
            entries: What each new entry says, by name.
            lines: The same as text, without indentation; it may have comments and empty lines.

        Raises:
            LoadTextError: The mapping is written in a way that cannot take them.
        """
        data = _apart(self.data)
        inside: Any = data
        for part in path:
            inside = inside[part] if isinstance(part, int) else inside.setdefault(part, {})
            if inside is None:
                msg = f"{path[-1]} is empty in the load file"
                raise LoadTextError(msg)
        inside.update(entries)
        self._insert(path, list(lines), next(iter(entries)), data, item=False)

    def append(self, path: Path, value: object) -> None:
        """Add an entry to a list, which is made when it is not there.

        Raises:
            LoadTextError: The list is written in a way that cannot take it.
        """
        data = _apart(self.data)
        inside: Any = data
        for part in path[:-1]:
            inside = inside[part]
        inside.setdefault(path[-1], []).append(value)
        self._insert(path, [f"- {flow_text(value)}"], str(path[-1]), data, item=True)

    def _insert(
        self, path: Path, lines: list[str], what: str, data: dict[str, Any], *, item: bool
    ) -> None:
        root = self._root()
        node = _node_at(root, path)
        if node is None:
            holder = _node_at(root, path[:-1])
            if not isinstance(holder, MappingNode):
                msg = f"cannot find where to add {what}"
                raise LoadTextError(msg)
            nested = [f"{path[-1]}:", *(f"  {line}" if line else "" for line in lines)]
            if holder is root:
                gap = "" if not self.text or self.text.endswith("\n\n") else "\n"
                self._take(self.text + gap + "\n".join(nested) + "\n", data, what)
                return
            if holder.flow_style:
                one = [line.strip() for line in lines if not line.lstrip().startswith("#")]
                inner = "[" + one[0].removeprefix("- ") + "]" if item else "{" + one[0] + "}"
                self._into_flow(holder, f"{path[-1]}: {inner}", data, what)
                return
            self._as_block(holder, nested, data, what)
            return
        if not isinstance(node, MappingNode | SequenceNode):
            msg = f"{path[-1]} is not a list in the load file"
            raise LoadTextError(msg)
        if node.flow_style:
            if not node.value and len(path) == 1:
                body = "\n" + "\n".join(f"  {line}" if line else "" for line in lines)
                start, end = node.start_mark.index, node.end_mark.index
                self._take(self.text[:start].rstrip(" ") + body + self.text[end:], data, what)
                return
            one = [line.strip() for line in lines if not line.lstrip().startswith("#")]
            self._into_flow(node, one[0].removeprefix("- ") if item else one[0], data, what)
            return
        self._as_block(node, lines, data, what)

    def _into_flow(self, node: Node, entry: str, data: dict[str, Any], what: str) -> None:
        end = node.end_mark.index - 1  # before the closing bracket
        kept = self.text[:end].rstrip()
        comma = "" if kept.endswith(("{", "[", ",")) else ", "
        self._take(f"{kept}{comma}{entry}{self.text[end:]}", data, what)

    def _as_block(self, node: Node, lines: list[str], data: dict[str, Any], what: str) -> None:
        pad = " " * node.start_mark.column
        at = self._after(node)
        before = self.text[:at]
        if not before.endswith("\n"):
            before += "\n"
        block = "".join(f"{pad}{line}\n" if line else "\n" for line in lines)
        self._take(before + block + self.text[at:], data, what)
