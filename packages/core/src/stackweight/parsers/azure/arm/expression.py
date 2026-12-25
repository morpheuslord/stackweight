"""Parse ARM template expressions: the text between ``[`` and ``]`` in a string."""

from __future__ import annotations

import functools
import re
from typing import Final

from stackweight.parsers.azure.limits import MAX_EXPRESSION_DEPTH
from stackweight.parsers.azure.nodes import (
    Call,
    Failure,
    Index,
    Lambda,
    Literal,
    Local,
    Member,
    Name,
    Node,
)

__all__ = ["is_expression", "parse_expression", "parse_text"]

_TOKEN: Final = re.compile(
    r"\s*(?:(?P<string>'(?:[^']|'')*')|(?P<number>[-+]?\d+(?:\.\d+)?)"
    r"|(?P<name>[A-Za-z_][\w-]*)|(?P<mark>[()\[\],.]))",
    re.DOTALL,
)
_CONSTANTS: Final = {"true": True, "false": False, "null": None}


class _SyntaxProblem(Exception):
    """The text is not an expression."""


def is_expression(text: str) -> bool:
    """Whether a template string is an expression rather than text."""
    return text.startswith("[") and text.endswith("]") and not text.startswith("[[")


def parse_text(text: str) -> Node:
    """Return the node for a template string: an expression, or the text itself."""
    if text.startswith("["):
        if is_expression(text):
            return parse_expression(text[1:-1])
        if text.startswith("[["):
            return Literal(text[1:])
    return Literal(text)


@functools.lru_cache(maxsize=8192)
def parse_expression(text: str) -> Node:
    """Parse an expression without its brackets. A broken one becomes a ``Failure``."""
    try:
        parser = _Parser(text)
        node = parser.expression(0)
        if parser.kind != "end":
            raise _SyntaxProblem(f"unexpected {parser.text!r}")
        return node
    except _SyntaxProblem as exc:
        shown = text if len(text) <= 80 else f"{text[:77]}..."
        return Failure(f"the expression [{shown}] cannot be read: {exc}")


class _Parser:
    """A recursive descent parser with one token of look-ahead."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.at = 0
        self.kind = ""
        self.text = ""
        self.advance()

    def advance(self) -> None:
        match = _TOKEN.match(self.source, self.at)
        if match is None:
            rest = self.source[self.at :].strip()
            if rest:
                raise _SyntaxProblem(f"unexpected {rest[0]!r}")
            self.kind, self.text = "end", "the end"
            return
        self.at = match.end()
        self.kind = match.lastgroup or ""
        self.text = match[self.kind]

    def take(self, mark: str) -> None:
        if self.kind != "mark" or self.text != mark:
            raise _SyntaxProblem(f"expected {mark!r}, found {self.text!r}")
        self.advance()

    def is_mark(self, mark: str) -> bool:
        return self.kind == "mark" and self.text == mark

    def expression(self, depth: int) -> Node:
        if depth > MAX_EXPRESSION_DEPTH:
            raise _SyntaxProblem("it is nested too deeply")
        kind, text = self.kind, self.text
        node: Node
        if kind == "string":
            self.advance()
            node = Literal(text[1:-1].replace("''", "'"))
        elif kind == "number":
            self.advance()
            if len(text) > 40:
                raise _SyntaxProblem("a number is too long")
            node = Literal(float(text) if "." in text else int(text))
        elif kind == "name":
            node = self.named(depth)
        else:
            raise _SyntaxProblem(f"unexpected {text!r}")
        return self.suffixes(node, depth)

    def named(self, depth: int) -> Node:
        """Read ``name(...)``, ``namespace.name(...)`` or a constant."""
        name = self.text
        self.advance()
        while self.is_mark("."):
            self.advance()
            if self.kind != "name":
                raise _SyntaxProblem(f"unexpected {self.text!r}")
            name += f".{self.text}"
            self.advance()
        if not self.is_mark("("):
            if name.lower() in _CONSTANTS:
                return Literal(_CONSTANTS[name.lower()])
            return Name(name)
        self.advance()
        args: list[Node] = []
        while not self.is_mark(")"):
            if args:
                self.take(",")
            args.append(self.expression(depth + 1))
        self.advance()
        return _call(name, args)

    def suffixes(self, node: Node, depth: int) -> Node:
        while True:
            if self.is_mark("."):
                self.advance()
                if self.kind != "name":
                    raise _SyntaxProblem(f"unexpected {self.text!r}")
                node = Member(node, self.text)
                self.advance()
            elif self.is_mark("["):
                self.advance()
                key = self.expression(depth + 1)
                self.take("]")
                node = Index(node, key)
            else:
                return node


def _call(name: str, args: list[Node]) -> Node:
    folded = name.lower()
    if folded == "lambda" and args:
        names = [a.value for a in args[:-1] if isinstance(a, Literal)]
        if len(names) != len(args) - 1:
            raise _SyntaxProblem("a lambda needs plain names")
        return Lambda(tuple(str(n) for n in names), args[-1])
    if folded == "lambdavariables" and len(args) == 1 and isinstance(args[0], Literal):
        return Local(str(args[0].value))
    return Call(name, tuple(args))
