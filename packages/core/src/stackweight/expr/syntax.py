"""A parser for the CEL syntax, used to analyse expressions before the evaluator sees them.

The evaluator library does not expose its syntax tree to Python, so the wrapper parses the
source itself. The tree gives the field paths an expression reads, the functions it calls, its
nesting depth and the input to the cost estimate. Parsing stops as soon as the nesting limit is
passed, so deeply nested input never reaches the evaluator or exhausts the Python stack.

The grammar follows the CEL language definition, without message construction, optional field
syntax and bytes literals, which Stackweight does not accept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, NoReturn

from stackweight.expr.errors import ExpressionError
from stackweight.expr.nodes import (
    Binary,
    Call,
    Comprehension,
    Conditional,
    Has,
    Ident,
    Index,
    ListExpr,
    Literal,
    MapExpr,
    Node,
    Select,
    Unary,
)

_RESERVED = re.compile(
    r"as|break|const|continue|else|for|function|if|import|let|loop|package|namespace|return"
    r"|var|void|while"
)
_OPERATOR = re.compile(r"==|!=|<=|>=|&&|\|\||[<>+\-*/%!?:.,()\[\]{}]")
_NUMBER = re.compile(
    r"0[xX][0-9a-fA-F]+[uU]?"
    r"|(?:[0-9]+\.[0-9]+|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    r"|[0-9]+[eE][+-]?[0-9]+"
    r"|[0-9]+[uU]?"
)
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_STRING_PREFIX = re.compile(r"(?:[rRbB]{1,2})?(?:\"\"\"|'''|\"|')")
_WHITESPACE = " \t\n\r\f\v"
_RELATIONS: Final = frozenset({"<", "<=", ">", ">=", "==", "!=", "in"})
_COMPREHENSIONS: Final = frozenset({"all", "exists", "exists_one", "filter", "map"})


@dataclass(frozen=True, slots=True)
class Token:
    """One lexical token: its kind, text and position in the source."""

    kind: str  # int, uint, double, string, bytes, bool, null, ident, op, eof
    text: str
    start: int
    end: int


def tokenize(source: str) -> list[Token]:
    """Split ``source`` into tokens.

    Raises:
        ExpressionError: On a character or literal that is not valid CEL.
    """
    tokens: list[Token] = []
    pos, size = 0, len(source)
    while pos < size:
        char = source[pos]
        if char in _WHITESPACE:
            pos += 1
            continue
        if source.startswith("//", pos):
            newline = source.find("\n", pos)
            pos = size if newline < 0 else newline + 1
            continue
        if (string := _STRING_PREFIX.match(source, pos)) is not None:
            end = _string_end(source, string)
            prefix = string.group().rstrip("\"'").lower()
            kind = "bytes" if "b" in prefix else "string"
            tokens.append(Token(kind, source[pos:end], pos, end))
            pos = end
            continue
        if (number := _NUMBER.match(source, pos)) is not None:
            text = number.group()
            if text[-1] in "uU":
                kind = "uint"
            elif text[:2] in ("0x", "0X"):
                kind = "int"
            else:
                kind = "double" if any(c in text for c in ".eE") else "int"
            tokens.append(Token(kind, text, pos, number.end()))
            pos = number.end()
            continue
        if (ident := _IDENT.match(source, pos)) is not None:
            text = ident.group()
            kind = {"true": "bool", "false": "bool", "null": "null", "in": "op"}.get(text, "ident")
            if _RESERVED.fullmatch(text):
                raise ExpressionError(source, f"syntax error: {text!r} is a reserved word")
            tokens.append(Token(kind, text, pos, ident.end()))
            pos = ident.end()
            continue
        if (op := _OPERATOR.match(source, pos)) is None:
            raise ExpressionError(source, f"syntax error: unexpected {char!r} at {pos}")
        tokens.append(Token("op", op.group(), pos, op.end()))
        pos = op.end()
    tokens.append(Token("eof", "", size, size))
    return tokens


def _string_end(source: str, opening: re.Match[str]) -> int:
    quote = opening.group().lstrip("rRbB")
    raw = "r" in opening.group()[: -len(quote)].lower()
    pos = opening.end()
    while pos < len(source):
        if source.startswith(quote, pos):
            return pos + len(quote)
        char = source[pos]
        if char == "\\" and not raw:
            pos += 2
            continue
        if char in "\r\n" and len(quote) == 1:
            break
        pos += 1
    raise ExpressionError(source, f"syntax error: unterminated string at {opening.start()}")


def parse(source: str, max_nesting: int) -> Node:
    """Parse ``source`` into a syntax tree.

    Args:
        source: The expression text.
        max_nesting: The deepest nesting accepted; parsing stops as soon as it is passed.

    Returns:
        The root node.

    Raises:
        ExpressionError: On a syntax error or nesting deeper than ``max_nesting``.
    """
    return _Parser(source, max_nesting).parse()


class _Parser:
    """Recursive-descent parser with a nesting guard."""

    def __init__(self, source: str, max_nesting: int) -> None:
        self._source = source
        self._tokens = tokenize(source)
        self._pos = 0
        self._max = max_nesting
        self._level = 0

    def parse(self) -> Node:
        node = self._expr()
        if self._peek().kind != "eof":
            self._fail(f"unexpected {self._peek().text!r}")
        return node

    # Helpers

    def _peek(self) -> Token:
        return self._tokens[self._pos]

    def _next(self) -> Token:
        token = self._tokens[self._pos]
        self._pos += 1
        return token

    def _accept(self, op: str) -> Token | None:
        token = self._peek()
        if token.kind == "op" and token.text == op:
            self._pos += 1
            return token
        return None

    def _expect(self, op: str) -> Token:
        token = self._accept(op)
        if token is None:
            found = self._peek().text or "end of input"
            self._fail(f"expected {op!r} but found {found!r}")
        return token

    def _fail(self, message: str) -> NoReturn:
        raise ExpressionError(self._source, f"syntax error: {message}")

    def _nest(self) -> None:
        self._level += 1
        if self._level > self._max:
            self._too_deep()

    def _too_deep(self) -> NoReturn:
        raise ExpressionError(
            self._source, f"expression nesting is deeper than the limit of {self._max}"
        )

    def _make[N: Node](self, node: N) -> N:
        if node.depth > self._max:
            self._too_deep()
        return node

    def _depth(self, *nodes: Node) -> int:
        return 1 + max((n.depth for n in nodes), default=0)

    # Grammar

    def _expr(self) -> Node:
        self._nest()
        cond = self._binary(0)
        if self._accept("?"):
            then = self._binary(0)
            self._expect(":")
            otherwise = self._expr()
            cond = self._make(
                Conditional(
                    start=cond.start,
                    end=otherwise.end,
                    depth=self._depth(cond, then, otherwise),
                    cond=cond,
                    then=then,
                    otherwise=otherwise,
                )
            )
        self._level -= 1
        return cond

    _LEVELS: Final = (
        frozenset({"||"}),
        frozenset({"&&"}),
        _RELATIONS,
        frozenset({"+", "-"}),
        frozenset({"*", "/", "%"}),
    )

    def _binary(self, level: int) -> Node:
        if level == len(self._LEVELS):
            return self._unary()
        left = self._binary(level + 1)
        while (token := self._peek()).kind == "op" and token.text in self._LEVELS[level]:
            self._pos += 1
            right = self._binary(level + 1)
            left = self._make(
                Binary(
                    start=left.start,
                    end=right.end,
                    depth=self._depth(left, right),
                    op=token.text,
                    left=left,
                    right=right,
                )
            )
        return left

    def _unary(self) -> Node:
        ops: list[Token] = []
        while (token := self._peek()).kind == "op" and token.text in ("!", "-"):
            ops.append(self._next())
            self._nest()
        node = self._member()
        for token in reversed(ops):
            node = self._make(
                Unary(
                    start=token.start,
                    end=node.end,
                    depth=self._depth(node),
                    op=token.text,
                    operand=node,
                )
            )
            self._level -= 1
        return node

    def _member(self) -> Node:
        node = self._primary()
        while True:
            if self._accept("."):
                name = self._next()
                if name.kind != "ident":
                    self._fail(f"expected a field name but found {name.text!r}")
                if self._accept("("):
                    args, close = self._args(")")
                    node = self._call(name.text, node, args, node.start, close.end)
                else:
                    node = self._make(
                        Select(
                            start=node.start,
                            end=name.end,
                            depth=self._depth(node),
                            operand=node,
                            field=name.text,
                        )
                    )
            elif self._accept("["):
                index = self._expr()
                close = self._expect("]")
                node = self._make(
                    Index(
                        start=node.start,
                        end=close.end,
                        depth=self._depth(node, index),
                        operand=node,
                        index=index,
                    )
                )
            else:
                return node

    def _primary(self) -> Node:
        token = self._next()
        if token.kind == "op" and token.text == "." and self._peek().kind == "ident":
            name = self._next()
            if self._peek().text == "(":
                self._fail("functions cannot be written with a leading dot")
            return Ident(start=token.start, end=name.end, name=name.text, absolute=True)
        if token.kind == "ident":
            if self._accept("("):
                args, close = self._args(")")
                return self._call(token.text, None, args, token.start, close.end)
            return Ident(start=token.start, end=token.end, name=token.text)
        if token.kind in ("int", "uint", "double", "string", "bool", "null"):
            return Literal(start=token.start, end=token.end, kind=token.kind)
        if token.kind == "bytes":
            raise ExpressionError(self._source, "bytes literals are not supported")
        if token.text == "(":
            node = self._expr()
            self._expect(")")
            return node
        if token.text == "[":
            items, close = self._args("]")
            return self._make(
                ListExpr(start=token.start, end=close.end, depth=self._depth(*items), items=items)
            )
        if token.text == "{":
            return self._map(token)
        self._fail(f"unexpected {token.text or 'end of input'!r}")

    def _args(self, closing: str) -> tuple[tuple[Node, ...], Token]:
        items: list[Node] = []
        while (close := self._accept(closing)) is None:
            items.append(self._expr())
            if self._accept(",") is None:
                close = self._expect(closing)
                break
        return tuple(items), close

    def _map(self, opening: Token) -> Node:
        entries: list[tuple[Node, Node]] = []
        while (close := self._accept("}")) is None:
            key = self._expr()
            self._expect(":")
            entries.append((key, self._expr()))
            if self._accept(",") is None:
                close = self._expect("}")
                break
        flat = [node for entry in entries for node in entry]
        return self._make(
            MapExpr(
                start=opening.start, end=close.end, depth=self._depth(*flat), entries=tuple(entries)
            )
        )

    def _call(
        self, name: str, target: Node | None, args: tuple[Node, ...], start: int, end: int
    ) -> Node:
        depth = self._depth(*args) if target is None else self._depth(target, *args)
        if target is None and name == "has":
            arg = args[0] if len(args) == 1 else None
            if not isinstance(arg, Select):
                self._fail("has() takes one field selection, such as has(attrs.iops)")
            return self._make(Has(start=start, end=end, depth=depth, arg=arg))
        if target is not None and name in _COMPREHENSIONS and len(args) > 1:
            var = args[0]
            if not isinstance(var, Ident) or var.absolute:
                self._fail(f"{name}() needs a variable name as its first argument")
            allowed = (2, 3) if name == "map" else (2,)
            if len(args) not in allowed:
                self._fail(f"{name}() takes {' or '.join(str(n) for n in allowed)} arguments")
            return self._make(
                Comprehension(
                    start=start,
                    end=end,
                    depth=depth,
                    macro=name,
                    range=target,
                    var=var.name,
                    args=args[1:],
                )
            )
        return self._make(
            Call(start=start, end=end, depth=depth, function=name, target=target, args=args)
        )
