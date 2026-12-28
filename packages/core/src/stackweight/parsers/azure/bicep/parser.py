"""Parse Bicep into statements.

A recursive descent parser for the grammar at
https://github.com/Azure/bicep/blob/main/docs/grammar.md. A statement that cannot be read is
reported with its line and left out, and reading goes on at the next one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from stackweight.parsers.azure.bicep.lexer import BicepSyntaxError, Token, tokenize
from stackweight.parsers.azure.limits import MAX_EXPRESSION_DEPTH
from stackweight.parsers.azure.nodes import (
    Array,
    Binary,
    Call,
    Conditional,
    For,
    Index,
    Interpolated,
    Lambda,
    Literal,
    Member,
    Name,
    Nested,
    Node,
    Object,
    Property,
    Spread,
    Unary,
)

__all__ = ["Decorator", "Resource", "Statement", "TypeInfo", "parse_bicep"]

_STATEMENTS: Final = frozenset(
    {"targetScope", "metadata", "param", "type", "var", "func", "resource", "module", "output"}
    | {"import", "extension", "provider", "using", "extends", "test", "assert"}
)
_LEVELS: Final = (
    ("??",),
    ("||",),
    ("&&",),
    ("==", "!=", "=~", "!~"),
    ("<", "<=", ">", ">="),
    ("+", "-"),
    ("*", "/", "%"),
)
"""Binary operators from the loosest to the tightest."""

_CONTINUES: Final = frozenset(
    {"?", "??", "||", "&&", "==", "!=", "=~", "!~", "<=", ">=", "*", "/", "%", "+"}
)
"""Operators that may start a line and still belong to the expression before it."""


@dataclass(frozen=True, slots=True)
class Decorator:
    """``@name(args)`` in front of a statement."""

    name: str
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class TypeInfo:
    """What matters of a type: its base name, whether it takes null, and its fixed values."""

    name: str
    nullable: bool = False
    values: tuple[object, ...] = ()


@dataclass(slots=True)
class Resource:
    """The body of a resource or module statement."""

    body: Node
    condition: Node | None = None
    loop: For | None = None
    children: list[Statement] = field(default_factory=list)


@dataclass(slots=True)
class Statement:
    """One statement.

    Attributes:
        kind: The keyword it starts with.
        name: What it declares, if anything.
        line: The line of the keyword.
        value: Its expression: a default, a value or a scope.
        type: The type of a parameter, variable, output or function result.
        text: The type string of a resource, or the path of a module, import or ``using``.
        existing: Whether a resource is ``existing``.
        resource: The body of a resource or module.
        params: The parameters of a function.
        names: Imported names and what they are called here.
        decorators: What is written in front of it.
    """

    kind: str
    name: str = ""
    line: int = 1
    value: Node | None = None
    type: TypeInfo | None = None
    text: str = ""
    existing: bool = False
    resource: Resource | None = None
    params: tuple[str, ...] = ()
    names: dict[str, str] = field(default_factory=dict)
    decorators: tuple[Decorator, ...] = ()


def parse_bicep(source: str, warn: Callable[[str, int], None]) -> list[Statement]:
    """Return the statements of a file, and call ``warn`` for each part that is not Bicep."""
    try:
        tokens = tokenize(source)
    except BicepSyntaxError as exc:
        warn(exc.message, exc.line)
        return []
    return _Parser(tokens).program(warn)


class _Parser:  # pylint: disable=too-many-public-methods  # one per rule of the grammar
    def __init__(self, tokens: tuple[Token, ...]) -> None:
        self.tokens = tokens
        self.at = 0
        self.depth = 0

    # Tokens

    @property
    def token(self) -> Token:
        return self.tokens[self.at]

    def error(self, message: str) -> BicepSyntaxError:
        return BicepSyntaxError(message, self.token.line)

    def is_mark(self, mark: str) -> bool:
        token = self.tokens[self.at]
        return token.kind == "mark" and token.text == mark

    def is_word(self, word: str) -> bool:
        token = self.tokens[self.at]
        return token.kind == "word" and token.text == word

    def accept(self, mark: str) -> bool:
        if self.is_mark(mark):
            self.at += 1
            return True
        return False

    def take(self, mark: str) -> None:
        if not self.accept(mark):
            raise self.error(f"expected {mark!r}, found {self.shown()}")

    def shown(self) -> str:
        token = self.token
        if token.kind in ("newline", "end"):
            return "the end of the line" if token.kind == "newline" else "the end"
        return "a string" if token.kind == "string" else repr(token.text)

    def word(self) -> str:
        if self.token.kind != "word":
            raise self.error(f"expected a name, found {self.shown()}")
        text = self.token.text
        self.at += 1
        return text

    def skip_newlines(self) -> None:
        while self.tokens[self.at].kind == "newline":
            self.at += 1

    def next_after_newlines(self, start: int) -> Token:
        while self.tokens[start].kind == "newline":
            start += 1
        return self.tokens[start]

    def plain_string(self) -> str:
        node = self.string()
        if isinstance(node, Literal) and isinstance(node.value, str):
            return node.value
        raise self.error("expected a string without expressions")

    # Statements

    def program(self, warn: Callable[[str, int], None]) -> list[Statement]:
        out: list[Statement] = []
        while True:
            self.skip_newlines()
            if self.token.kind == "end":
                return out
            start = self.at
            try:
                out.append(self.statement())
                if self.token.kind not in ("newline", "end"):
                    raise self.error(f"unexpected {self.shown()}")
            except BicepSyntaxError as exc:
                warn(exc.message, exc.line)
                self.depth = 0
                self.recover(start)

    def recover(self, start: int) -> None:
        """Go to the next line that starts with a statement or a decorator.

        It may be a line that was taken for a part of the broken statement, because a missing
        bracket shows only further down. Decorators that were read already are left behind:
        they belong to the broken statement.
        """
        reached = self.at
        self.at = min(start + 1, len(self.tokens) - 1)
        while self.token.kind != "end":
            token = self.token
            if self.tokens[self.at - 1].kind == "newline" and token.column == 0:
                named = self.tokens[self.at + 1].text == ":"  # a property called like a keyword
                if token.kind == "word" and token.text in _STATEMENTS and not named:
                    return
                if token.kind == "mark" and token.text == "@" and self.at >= reached:
                    return
            self.at += 1

    def statement(self) -> Statement:
        decorators = self.decorators()
        line = self.token.line
        keyword = self.word()
        name = "_target_scope" if keyword == "targetScope" else f"_{keyword}"
        handler = getattr(self, name, None) if keyword in _STATEMENTS else None
        if handler is None:
            raise BicepSyntaxError(f"{keyword!r} does not start a statement", line)
        out: Statement = handler()
        out.kind, out.line, out.decorators = keyword, line, decorators
        return out

    def decorators(self) -> tuple[Decorator, ...]:
        out: list[Decorator] = []
        while self.accept("@"):
            node = self.postfix()
            if not isinstance(node, Call):
                raise self.error("a decorator is a function call")
            out.append(Decorator(node.name, node.args))
            self.skip_newlines()
        return tuple(out)

    def value(self) -> Node:
        """Read ``= expression``."""
        self.take("=")
        self.skip_newlines()
        return self.expression()

    def _target_scope(self) -> Statement:
        return Statement("", value=self.value())

    def _metadata(self) -> Statement:
        return Statement("", name=self.word(), value=self.value())

    def _param(self) -> Statement:
        out = Statement("", name=self.word())
        if self.is_mark("="):  # a parameter file gives values without types
            out.value = self.value()
            return out
        if self.token.kind not in ("newline", "end"):
            out.type = self.type()
        if self.is_mark("="):
            out.value = self.value()
        return out

    def _var(self) -> Statement:
        out = Statement("", name=self.word())
        if not self.is_mark("="):
            out.type = self.type()
        out.value = self.value()
        return out

    def _output(self) -> Statement:
        name = self.word()
        return Statement("", name=name, type=self.type(), value=self.value())

    def _type(self) -> Statement:
        name = self.word()
        self.take("=")
        self.skip_newlines()
        return Statement("", name=name, type=self.type())

    def _func(self) -> Statement:
        name = self.word()
        self.take("(")
        params: list[str] = []
        self.skip_newlines()
        while not self.accept(")"):
            if params:
                self.take(",")
                self.skip_newlines()
                if self.accept(")"):
                    break
            params.append(self.word())
            self.type()
            self.skip_newlines()
        result = self.type()
        self.take("=>")
        self.skip_newlines()
        return Statement("", name=name, params=tuple(params), type=result, value=self.expression())

    def _resource(self) -> Statement:
        out = Statement("", name=self.word(), text=self.plain_string())
        if self.is_word("existing") or self.is_word("onlyIfNotExists"):
            out.existing = self.word() == "existing"
        self.take("=")
        out.resource = self.resource_value()
        return out

    def _module(self) -> Statement:
        out = Statement("", name=self.word(), text=self.plain_string())
        self.take("=")
        out.resource = self.resource_value()
        return out

    def _import(self) -> Statement:
        out = Statement("")
        if self.token.kind == "string":  # the older form of extension
            return self.extension_rest(out)
        if self.accept("*"):
            self.expect_word("as")
            out.name = self.word()
        else:
            self.take("{")
            self.separators()
            while not self.accept("}"):
                name = self.plain_string() if self.token.kind == "string" else self.word()
                out.names[name] = name
                if self.is_word("as"):
                    self.word()
                    del out.names[name]
                    out.names[self.word()] = name
                self.separators()
        self.expect_word("from")
        out.text = self.plain_string()
        return out

    def _extension(self) -> Statement:
        out = Statement("")
        if self.token.kind == "word":
            out.name = self.word()
        return self.extension_rest(out)

    def _provider(self) -> Statement:
        return self.extension_rest(Statement(""))

    def extension_rest(self, out: Statement) -> Statement:
        if self.token.kind == "string":
            self.string()
        if self.is_word("with"):
            self.word()
            self.expression()
        if self.is_word("as"):
            self.word()
            out.name = self.word()
        return out

    def _using(self) -> Statement:
        if self.is_word("none"):
            self.word()
            return Statement("")
        out = Statement("", text=self.plain_string())
        if self.is_word("with"):
            self.word()
            self.expression()
        return out

    def _extends(self) -> Statement:
        return Statement("", text=self.plain_string())

    def _test(self) -> Statement:
        name = self.word()
        self.plain_string()
        return Statement("", name=name, value=self.value())

    def _assert(self) -> Statement:
        return Statement("", name=self.word(), value=self.value())

    def expect_word(self, word: str) -> None:
        if not self.is_word(word):
            raise self.error(f"expected {word!r}, found {self.shown()}")
        self.at += 1

    def separators(self) -> None:
        while self.token.kind == "newline" or self.is_mark(","):
            self.at += 1

    # Resource bodies

    def resource_value(self) -> Resource:
        self.skip_newlines()
        if not self.is_mark("["):
            return self.conditional_body()
        self.take("[")
        self.skip_newlines()
        item, index, source = self.for_head()
        out = self.conditional_body()
        out.loop = For(item, index, source, Literal(None))
        self.skip_newlines()
        self.take("]")
        return out

    def conditional_body(self) -> Resource:
        self.skip_newlines()
        condition = None
        if self.is_word("if"):
            self.word()
            self.take("(")
            condition = self.inside(")")
            self.skip_newlines()
        children: list[Statement] = []
        body = self.object(children) if self.is_mark("{") else self.expression()
        return Resource(body, condition, None, children)

    def for_head(self) -> tuple[str, str | None, Node]:
        """Read ``for item in list:`` or ``for (item, index) in list:``."""
        self.expect_word("for")
        index = None
        if self.accept("("):
            item = self.word()
            self.take(",")
            index = self.word()
            self.take(")")
        else:
            item = self.word()
        self.expect_word("in")
        source = self.expression()
        self.take(":")
        self.skip_newlines()
        return item, index, source

    # Expressions

    def inside(self, close: str) -> Node:
        """Read an expression up to a closing mark, over any number of lines."""
        self.skip_newlines()
        node = self.expression()
        self.skip_newlines()
        self.take(close)
        return node

    def expression(self) -> Node:
        self.depth += 1
        if self.depth > MAX_EXPRESSION_DEPTH:
            raise self.error("an expression is nested too deeply")
        try:
            params = self.lambda_params()
            if params is not None:
                self.skip_newlines()
                return Lambda(params, self.expression())
            node = self.binary(0)
            if self.continues("?"):
                self.skip_newlines()
                then = self.expression()
                self.skip_newlines()
                self.take(":")
                self.skip_newlines()
                return Conditional(node, then, self.expression())
            return node
        finally:
            self.depth -= 1

    def continues(self, *marks: str) -> str | None:
        """Take one of ``marks``, on this line or, when it cannot start a value, a later one."""
        at = self.at
        while self.tokens[at].kind == "newline":
            at += 1
        token = self.tokens[at]
        if token.kind != "mark" or token.text not in marks:
            return None
        if at != self.at and token.text not in _CONTINUES:
            return None
        self.at = at + 1
        return token.text

    def binary(self, level: int) -> Node:
        if level == len(_LEVELS):
            return self.unary()
        node = self.binary(level + 1)
        count = 0
        while (op := self.continues(*_LEVELS[level])) is not None:
            count += 1
            if count > 400:
                raise self.error("an expression is too long")
            self.skip_newlines()
            node = Binary(op, node, self.binary(level + 1))
        return node

    def unary(self) -> Node:
        ops: list[str] = []
        while self.is_mark("!") or self.is_mark("-") or self.is_mark("+"):
            ops.append(self.token.text)
            self.at += 1
            if len(ops) > MAX_EXPRESSION_DEPTH:
                raise self.error("an expression is nested too deeply")
        node = self.postfix()
        for op in reversed(ops):
            if op == "-" and isinstance(node, Literal) and isinstance(node.value, int):
                node = Literal(-node.value)
            else:
                node = Unary(op, node)
        return node

    def postfix(self) -> Node:
        node = self.primary()
        while True:
            if self.accept(".?"):
                node = Member(node, self.word(), safe=True)
            elif self.accept("."):
                name = self.word()
                node = (
                    Call(name, self.arguments(), node)
                    if self.is_mark("(")
                    else (Member(node, name))
                )
            elif self.accept("::"):
                node = Nested(node, self.word())
            elif self.is_mark("["):
                self.at += 1
                safe = self.accept("?")
                from_end = self.accept("^")
                node = Index(node, self.inside("]"), safe, from_end)
            elif not self.accept("!"):  # x! only tells the compiler that x is not null
                return node

    def arguments(self) -> tuple[Node, ...]:
        self.take("(")
        out: list[Node] = []
        self.skip_newlines()
        while not self.accept(")"):
            if out:
                self.take(",")
                self.skip_newlines()
                if self.accept(")"):
                    break
            out.append(self.expression())
            self.skip_newlines()
        return tuple(out)

    def lambda_params(self) -> tuple[str, ...] | None:
        """Read ``x =>`` or ``(x, y) =>``; return ``None`` and move nothing for the rest."""
        token = self.token
        if token.kind == "word":
            following = self.tokens[self.at + 1]
            if following.kind == "mark" and following.text == "=>":
                self.at += 2
                return (token.text,)
            return None
        if not self.is_mark("("):
            return None
        at = self.at + 1
        names: list[str] = []
        while True:
            token = self.tokens[at]
            at += 1
            if token.kind == "word":
                names.append(token.text)
            elif token.kind == "mark" and token.text == ")":
                break
            elif token.kind != "newline" and (token.kind, token.text) != ("mark", ","):
                return None
        following = self.tokens[at]
        if following.kind != "mark" or following.text != "=>":
            return None
        self.at = at + 1
        return tuple(names)

    def primary(self) -> Node:
        token = self.token
        match token.kind:
            case "string":
                return self.string()
            case "number":
                self.at += 1
                if len(token.text) > 40:
                    raise self.error("a number is too long")
                return Literal(int(token.text))
            case "word":
                self.at += 1
                if self.is_mark("("):
                    return Call(token.text, self.arguments())
                if token.text in ("true", "false"):
                    return Literal(token.text == "true")
                return Literal(None) if token.text == "null" else Name(token.text)
        if self.accept("("):
            return self.inside(")")
        if self.is_mark("{"):
            return self.object(None)
        if self.is_mark("["):
            return self.array()
        raise self.error(f"expected a value, found {self.shown()}")

    def string(self) -> Node:
        token = self.token
        if token.kind != "string":
            raise self.error(f"expected a string, found {self.shown()}")
        self.at += 1
        if len(token.parts) == 1:
            return Literal(token.parts[0])
        parts: list[str | Node] = []
        for part in token.parts:
            if isinstance(part, str):
                if part:
                    parts.append(part)
                continue
            inner = _Parser(part)
            inner.depth = self.depth + 1
            inner.skip_newlines()
            parts.append(inner.expression())
            inner.skip_newlines()
            if inner.token.kind != "end":
                raise inner.error(f"unexpected {inner.shown()} inside a string")
        return Interpolated(tuple(parts))

    def object(self, children: list[Statement] | None) -> Node:
        """Read an object; with ``children``, also the resources declared inside it."""
        self.depth += 1
        if self.depth > MAX_EXPRESSION_DEPTH:
            raise self.error("an object is nested too deeply")
        self.take("{")
        items: list[Property | Spread] = []
        self.separators()
        while not self.accept("}"):
            if children is not None and (self.is_mark("@") or self.starts_resource()):
                children.append(self.statement())
            elif self.accept("..."):
                items.append(Spread(self.expression()))
            else:
                items.append(self.property())
            if not self.is_mark("}") and not self.is_mark(",") and self.token.kind != "newline":
                raise self.error(f"expected the next property, found {self.shown()}")
            self.separators()
        self.depth -= 1
        literals = [i for i in items if isinstance(i, Property) and _is_plain(i)]
        if len(literals) == len(items):
            return Literal({str(i.key): i.value.value for i in literals})  # type: ignore[union-attr]
        return Object(tuple(items))

    def starts_resource(self) -> bool:
        if not self.is_word("resource"):
            return False
        kinds = [token.kind for token in self.tokens[self.at + 1 : self.at + 3]]
        return kinds == ["word", "string"]  # shorter where the file ends

    def property(self) -> Property:
        key: str | Node
        if self.token.kind == "string":
            node = self.string()
            key = str(node.value) if isinstance(node, Literal) else node
        else:
            key = self.word()
        self.take(":")
        self.skip_newlines()
        return Property(key, self.expression())

    def array(self) -> Node:
        self.take("[")
        self.skip_newlines()
        if self.is_word("for") and self.next_after_newlines(self.at + 1).text != ",":
            return self.for_expression()
        items: list[Node | Spread] = []
        self.separators()
        while not self.accept("]"):
            items.append(Spread(self.expression()) if self.accept("...") else self.expression())
            if not self.is_mark("]") and not self.is_mark(",") and self.token.kind != "newline":
                raise self.error(f"expected the next item, found {self.shown()}")
            self.separators()
        if all(isinstance(i, Literal) for i in items):
            return Literal([i.value for i in items if isinstance(i, Literal)])
        return Array(tuple(items))

    def for_expression(self) -> Node:
        item, index, source = self.for_head()
        condition = None
        if self.is_word("if") and self.tokens[self.at + 1].text == "(":
            self.word()
            self.take("(")
            condition = self.inside(")")
            self.skip_newlines()
        body = self.expression()
        self.skip_newlines()
        self.take("]")
        return For(item, index, source, body, condition)

    # Types

    def type(self) -> TypeInfo:
        """Read a type. Only what an estimate needs is kept."""
        self.depth += 1
        if self.depth > MAX_EXPRESSION_DEPTH:
            raise self.error("a type is nested too deeply")
        self.accept("|")
        found = [self.single_type()]
        while True:
            at = self.at
            while self.tokens[at].kind == "newline":
                at += 1
            if self.tokens[at].kind != "mark" or self.tokens[at].text != "|":
                break
            self.at = at + 1
            self.skip_newlines()
            found.append(self.single_type())
        self.depth -= 1
        if len(found) == 1:
            return found[0]
        values = tuple(v for t in found for v in t.values)
        nullable = any(t.nullable or t.name == "null" for t in found)
        return TypeInfo(found[0].name, nullable, values if all(t.values for t in found) else ())

    def single_type(self) -> TypeInfo:
        info = self.primary_type()
        while True:
            if self.accept("?"):
                info = TypeInfo(info.name, True, info.values)
            elif self.accept("!"):
                info = TypeInfo(info.name, False, info.values)
            elif self.is_mark("["):
                self.balanced("[", "]")
                info = TypeInfo("array")
            elif self.accept("."):
                if not self.accept("*"):
                    self.word()
                info = TypeInfo("any")
            else:
                return info

    def primary_type(self) -> TypeInfo:
        token = self.token
        if token.kind == "string":
            node = self.string()
            return TypeInfo("string", values=(node.value,) if isinstance(node, Literal) else ())
        if token.kind == "number" or self.is_mark("-"):
            sign = -1 if self.accept("-") else 1
            if self.token.kind != "number":
                raise self.error(f"expected a number, found {self.shown()}")
            number = sign * int(self.token.text[:40])
            self.at += 1
            return TypeInfo("int", values=(number,))
        while self.accept("!"):
            pass
        if self.token.kind == "word":
            return self.named_type()
        if self.is_mark("{"):
            self.balanced("{", "}")
            return TypeInfo("object")
        if self.is_mark("["):
            self.balanced("[", "]")
            return TypeInfo("array")
        if self.accept("("):
            self.skip_newlines()
            info = self.type()
            self.skip_newlines()
            self.take(")")
            return info
        raise self.error(f"expected a type, found {self.shown()}")

    def named_type(self) -> TypeInfo:
        name = self.word()
        if name in ("true", "false"):
            return TypeInfo("bool", values=(name == "true",))
        if name == "null":
            return TypeInfo("null", nullable=True)
        if name == "resource" and self.token.kind == "string":
            self.string()
            return TypeInfo("resource")
        if name == "sys" and self.accept("."):
            name = self.word()
        if self.accept("<"):  # resourceInput<'Microsoft.Storage/storageAccounts@2023-01-01'>
            self.skip_newlines()
            self.string()
            self.skip_newlines()
            self.take(">")
            return TypeInfo("object" if name.startswith("resource") else "any")
        return TypeInfo(name)

    def balanced(self, open_: str, close: str) -> None:
        """Skip from an opening mark to the one that closes it."""
        self.take(open_)
        level = 1
        while level:
            if self.token.kind == "end":
                raise self.error(f"{open_!r} has no end")
            if self.token.kind == "mark":
                level += (self.token.text == open_) - (self.token.text == close)
            self.at += 1


def _is_plain(item: Property) -> bool:
    return isinstance(item.key, str) and isinstance(item.value, Literal)
