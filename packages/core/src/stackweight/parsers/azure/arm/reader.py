"""Read JSON as Azure reads templates: with comments, trailing commas and long strings.

Each object remembers the line it starts on, so a resource can point at its source. Nothing is
executed, and nesting is limited.
"""

from __future__ import annotations

import bisect
import math
import re
from typing import Any, Final

from stackweight.characters import storable
from stackweight.parsers.azure.limits import MAX_VALUE_DEPTH

__all__ = ["JsonError", "JsonObject", "line_of", "read_json"]

_SKIP: Final = re.compile(r"(?:[\s\ufeff]+|//[^\n]*|/\*.*?\*/)+", re.DOTALL)
_STRING: Final = re.compile(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', re.DOTALL)
_NUMBER: Final = re.compile(r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?")
_WORD: Final = re.compile(r"[A-Za-z_$][\w$-]*")
_ESCAPE: Final = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.DOTALL)
_ESCAPES: Final = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_WORDS: Final = {"true": True, "false": False, "null": None}


class JsonError(ValueError):
    """The text is not JSON. ``line`` is where reading stopped."""

    def __init__(self, message: str, line: int) -> None:
        """Keep the line for the warning."""
        super().__init__(f"{message} at line {line}")
        self.line = line


class JsonObject(dict[str, Any]):
    """An object with the line its opening brace is on."""

    __slots__ = ("line",)

    def __init__(self, line: int) -> None:
        """Start an empty object."""
        super().__init__()
        self.line = line


def line_of(value: object, default: int = 1) -> int:
    """Return the line an object starts on."""
    return value.line if isinstance(value, JsonObject) else default


def read_json(text: str) -> Any:  # noqa: ANN401
    """Read a document.

    Raises:
        JsonError: When it is not JSON or is nested too deeply.
    """
    return _Reader(text).document()


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.at = 0
        self.lines = [m.start() for m in re.finditer("\n", text)]

    def line(self) -> int:
        return bisect.bisect_left(self.lines, self.at) + 1

    def error(self, message: str) -> JsonError:
        return JsonError(message, self.line())

    def peek(self) -> str:
        match = _SKIP.match(self.text, self.at)
        if match is not None:
            self.at = match.end()
        return self.text[self.at : self.at + 1]

    def document(self) -> Any:  # noqa: ANN401
        value = self.value(0)
        if self.peek():
            raise self.error("unexpected text after the end")
        return value

    def value(self, depth: int) -> Any:  # noqa: ANN401
        if depth > MAX_VALUE_DEPTH:
            raise self.error("nested too deeply")
        mark = self.peek()
        if mark == "{":
            return self.object(depth)
        if mark == "[":
            return self.array(depth)
        if mark in ('"', "'"):
            return self.string()
        match = _NUMBER.match(self.text, self.at)
        if match is not None:
            self.at = match.end()
            if match[1] or match[2]:
                number = float(match[0])
                return number if math.isfinite(number) else match[0]
            if len(match[0]) > 40:
                raise self.error("a number is too long")
            return int(match[0])
        match = _WORD.match(self.text, self.at)
        if match is not None and match[0].lower() in _WORDS:
            self.at = match.end()
            return _WORDS[match[0].lower()]
        raise self.error("unexpected character" if mark else "unexpected end of the file")

    def string(self) -> str:
        match = _STRING.match(self.text, self.at)
        if match is None:
            raise self.error("a string has no end")
        self.at = match.end()
        body = match[1] if match[1] is not None else match[2]
        return storable(_ESCAPE.sub(_unescape, body)) if "\\" in body else body

    def key(self) -> str:
        if self.peek() in ('"', "'"):
            return self.string()
        match = _WORD.match(self.text, self.at)
        if match is None:
            raise self.error("expected a property name")
        self.at = match.end()
        return match[0]

    def object(self, depth: int) -> JsonObject:
        out = JsonObject(self.line())
        self.at += 1
        while True:
            mark = self.peek()
            if mark == "}":
                self.at += 1
                return out
            name = self.key()
            if self.peek() != ":":
                raise self.error("expected a colon")
            self.at += 1
            out[name] = self.value(depth + 1)
            self.after("}")

    def array(self, depth: int) -> list[Any]:
        out: list[Any] = []
        self.at += 1
        while True:
            if self.peek() == "]":
                self.at += 1
                return out
            out.append(self.value(depth + 1))
            self.after("]")

    def after(self, end: str) -> None:
        mark = self.peek()
        if mark == ",":
            self.at += 1
        elif mark != end:
            raise self.error(f"expected a comma or {end}")


def _unescape(match: re.Match[str]) -> str:
    code = match[1]
    if len(code) == 5:
        return chr(int(code[1:], 16))
    return _ESCAPES.get(code, code)
