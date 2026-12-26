"""Parse the body of a quoted HCL template: literal text, ``${...}`` and ``%{...}``.

The parser for the expressions inside interpolations is passed in, so this module does not
import the grammar.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from stackweight.characters import character
from stackweight.parsers.terraform.syntax import Node, Template, TemplateFor, TemplateIf
from stackweight.parsers.terraform.textscan import UnbalancedBraces, matching_brace

type ExpressionParser = Callable[[str], Node]

_HEX = frozenset("0123456789abcdefABCDEF")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


@dataclass(frozen=True, slots=True)
class _Open:
    """``%{ if cond }`` or ``%{ for k, v in coll }`` while the template is being scanned."""

    keyword: str
    cond: Node
    key_var: str | None = None
    value_var: str = ""


@dataclass(frozen=True, slots=True)
class _Close:
    """``%{ else }``, ``%{ endif }`` or ``%{ endfor }``."""

    keyword: str


class TemplateParser:
    """Parse the inside of a quoted template into a ``Template`` node."""

    def __init__(self, raw: str, parse: ExpressionParser) -> None:
        """Prepare to parse ``raw``, the text between the quotes."""
        self.raw = raw
        self.parse_expression = parse
        self.items: list[str | Node | _Open | _Close] = []
        self.strip_next = False

    def parse(self) -> Template:
        """Return the template node.

        Raises:
            UnbalancedBraces: for unclosed sequences or mismatched directives.
        """
        self._scan()
        template, rest = self._build(0, ())
        if rest != len(self.items):
            raise UnbalancedBraces("template directive without a matching opening directive")
        return template

    def _scan(self) -> None:
        raw, i, text = self.raw, 0, []
        while i < len(raw):
            if raw.startswith(("$${", "%%{"), i):
                text.append(raw[i + 1 : i + 3])
                i += 3
            elif raw.startswith(("${", "%{"), i):
                self._literal("".join(text))
                text = []
                end = matching_brace(raw, i + 1)
                self._sequence(raw[i], raw[i + 2 : end])
                i = end + 1
            elif raw[i] == "\\" and i + 1 < len(raw):
                char, i = self._escape(i)
                text.append(char)
            else:
                text.append(raw[i])
                i += 1
                if raw[i - 1] == "\n":  # ``~`` strips within a line of a heredoc or a file
                    self._literal("".join(text))
                    text = []
        self._literal("".join(text))

    def _escape(self, i: int) -> tuple[str, int]:
        code = self.raw[i + 1]
        if code in _ESCAPES:
            return _ESCAPES[code], i + 2
        width = {"u": 4, "U": 8}.get(code, 0)
        digits = self.raw[i + 2 : i + 2 + width]
        if width and len(digits) == width and _HEX.issuperset(digits):
            return character(int(digits, 16)), i + 2 + width
        return self.raw[i : i + 2], i + 2

    def _literal(self, text: str) -> None:
        if self.strip_next:
            text = text.lstrip()
            self.strip_next = False
        if text:
            self.items.append(text)

    def _sequence(self, kind: str, inner: str) -> None:
        if inner.startswith("~"):
            inner = inner[1:]
            if self.items and isinstance(self.items[-1], str):
                self.items[-1] = self.items[-1].rstrip()
        if inner.endswith("~"):
            inner = inner[:-1]
            self.strip_next = True
        if kind == "$":
            self.items.append(self.parse_expression(inner))
            return
        self.items.append(_directive(inner.strip(), self.parse_expression))

    def _build(self, pos: int, stop: tuple[str, ...]) -> tuple[Template, int]:
        parts: list[str | Node] = []
        while pos < len(self.items):
            item = self.items[pos]
            if isinstance(item, _Close):
                if item.keyword in stop:
                    return Template(tuple(p for p in parts if p != "")), pos
                raise UnbalancedBraces(f"unexpected template directive: {item.keyword}")
            if isinstance(item, _Open):
                node, pos = self._open(item, pos)
                parts.append(node)
                continue
            parts.append(item)
            pos += 1
        if stop:
            raise UnbalancedBraces(f"template directive not closed: expected {stop[-1]}")
        return Template(tuple(p for p in parts if p != "")), pos

    def _open(self, item: _Open, pos: int) -> tuple[Node, int]:
        if item.keyword == "if":
            then, pos = self._build(pos + 1, ("else", "endif"))
            other = Template(())
            if self.items[pos] == _Close("else"):
                other, pos = self._build(pos + 1, ("endif",))
            return TemplateIf(item.cond, then, other), pos + 1
        body, pos = self._build(pos + 1, ("endfor",))
        return TemplateFor(item.key_var, item.value_var, item.cond, body), pos + 1


_FOR_DIRECTIVE = re.compile(
    r"for\s+([A-Za-z_][\w-]*)(?:\s*,\s*([A-Za-z_][\w-]*))?\s+in\s+(.+)$", re.S
)


def _directive(inner: str, parse_expression: ExpressionParser) -> _Open | _Close:
    if inner in ("else", "endif", "endfor"):
        return _Close(inner)
    if inner.startswith(("if ", "if\t", "if\n")):
        return _Open("if", parse_expression(inner[3:]))
    match = _FOR_DIRECTIVE.match(inner)
    if match:
        first, second, coll = match.groups()
        if second is None:
            return _Open("for", parse_expression(coll), None, first)
        return _Open("for", parse_expression(coll), first, second)
    raise UnbalancedBraces(f"unsupported template directive: {inner}")
