"""Parse Go templates into a tree.

Charts are written in the language of Go's ``text/template``
(https://pkg.go.dev/text/template): text with ``{{ actions }}``. Reading one runs nothing:
the result is plain data that :mod:`.evaluate` walks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final

from stackweight.parsers.kubernetes.helm.errors import TemplateError

__all__ = [
    "Action",
    "Call",
    "Chain",
    "Define",
    "Field",
    "Function",
    "If",
    "Jump",
    "Literal",
    "Node",
    "Pipeline",
    "Range",
    "Template",
    "Term",
    "Text",
    "Variable",
    "With",
    "parse_template",
]

_MAX_TEXT: Final = 2_000_000
_MAX_DEPTH: Final = 100
_OPEN: Final = re.compile(r"\{\{(-(?=[ \t\r\n]))?")
_COMMENT: Final = re.compile(r"[ \t\r\n]*/\*.*?\*/[ \t\r\n]*(?:(?<=[ \t\r\n])(-))?\}\}", re.DOTALL)
_TOKEN: Final = re.compile(
    r"""
    (?P<space>[ \t\r\n]+)
  | (?P<close>-?\}\})
  | (?P<string>"(?:[^"\\\n]|\\.)*")
  | (?P<raw>`[^`]*`)
  | (?P<char>'(?:[^'\\\n]|\\.)+')
  | (?P<number>[+-]?(?:0[xX][0-9a-fA-F_]+|[0-9][0-9_]*(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|\.[0-9]+))
  | (?P<field>\.[A-Za-z_][A-Za-z0-9_]*)
  | (?P<variable>\$[A-Za-z0-9_]*)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punctuation>:=|[=|(),.])
    """,
    re.VERBOSE,
)
_ESCAPES: Final = {
    "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
    "\\": "\\", "'": "'", '"': '"',
}  # fmt: skip
_ESCAPED: Final = re.compile(
    r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|([0-7]{3})|(.))", re.DOTALL
)


@dataclass(frozen=True, slots=True)
class Literal:
    """A constant."""

    value: object


@dataclass(frozen=True, slots=True)
class Field:
    """``.a.b`` read from the current value; no names stands for ``.`` itself."""

    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Variable:
    """``$x.a.b``."""

    name: str
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Function:
    """A function by its name."""

    name: str


@dataclass(frozen=True, slots=True)
class Chain:
    """``(pipeline).a.b``."""

    inner: Pipeline
    names: tuple[str, ...]


type Term = Literal | Field | Variable | Function | Chain | Pipeline


@dataclass(frozen=True, slots=True)
class Call:
    """One command of a pipeline: a term and its arguments."""

    terms: tuple[Term, ...]


@dataclass(frozen=True, slots=True)
class Pipeline:
    """``$x := a | b c``."""

    calls: tuple[Call, ...]
    line: int
    names: tuple[str, ...] = ()
    declares: bool = False


@dataclass(frozen=True, slots=True)
class Text:
    """Text that is written as it is."""

    text: str


@dataclass(frozen=True, slots=True)
class Action:
    """A pipeline whose value is written, unless it sets a variable."""

    pipeline: Pipeline


@dataclass(frozen=True, slots=True)
class If:
    """``if``."""

    pipeline: Pipeline
    body: tuple[Node, ...]
    other: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class With:
    """``with``."""

    pipeline: Pipeline
    body: tuple[Node, ...]
    other: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Range:
    """``range``."""

    pipeline: Pipeline
    body: tuple[Node, ...]
    other: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Template:
    """``template "name" pipeline``."""

    name: str
    pipeline: Pipeline | None
    line: int


@dataclass(frozen=True, slots=True)
class Jump:
    """``break`` or ``continue``."""

    word: str


type Node = Text | Action | If | With | Range | Template | Jump


@dataclass(frozen=True, slots=True)
class Define:
    """What one template file holds: its own body and the templates it names."""

    body: tuple[Node, ...]
    named: dict[str, tuple[Node, ...]] = field(default_factory=dict)


@dataclass(slots=True)
class _Token:
    kind: str
    text: str
    line: int
    spaced: bool


def _unquote(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        for group in (1, 2, 3):
            if match[group] is not None:
                code = int(match[group], 16)
                return chr(code) if code <= 0x10FFFF else "\ufffd"
        if match[4] is not None:
            return chr(int(match[4], 8))
        found = _ESCAPES.get(match[5])
        if found is None:
            message = f"\\{match[5]} is not an escape"
            raise TemplateError(message)
        return found

    return _ESCAPED.sub(one, text[1:-1]) if "\\" in text else text[1:-1]


def _number(text: str) -> int | float:
    plain = text.replace("_", "")
    if "x" in plain or "X" in plain:
        return int(plain, 16)
    if len(plain) > 40:
        message = "a number is too long"
        raise TemplateError(message)
    if any(c in plain for c in ".eE"):
        return float(plain)
    digits = plain.lstrip("+-")
    if len(digits) > 1 and digits.startswith("0") and digits.isdigit():
        return int(plain, 8) if not set(digits) & {"8", "9"} else int(plain)
    return int(plain)


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.position = 0
        self.line = 1
        self.counted = 0
        self.named: dict[str, tuple[Node, ...]] = {}
        self.tokens: list[_Token] = []
        self.index = 0
        self.trim = False
        self.depth = 0

    def fail(self, message: str) -> TemplateError:
        return TemplateError(message, line=self.line)

    def _line_at(self, position: int) -> int:
        self.line += self.text.count("\n", self.counted, position)
        self.counted = position
        return self.line

    # Text and actions

    def _text(self, end: int, *, trim: bool) -> str:
        found = self.text[self.position : end]
        if self.trim:
            found = found.lstrip(" \t\r\n")
        return found.rstrip(" \t\r\n") if trim else found

    def _action(self) -> bool:
        """Read the tokens of the action at the position; ``False`` for a comment."""
        text, position = self.text, self.position
        comment = _COMMENT.match(text, position)
        if comment is not None:
            self.trim = comment[1] is not None
            self.position = comment.end()
            return False
        self.tokens, self.index, spaced = [], 0, True
        while True:
            match = _TOKEN.match(text, position)
            if match is None:
                self._line_at(min(position, len(text)))
                what = repr(text[position]) if position < len(text) else "the end of the file"
                message = f"unexpected {what} in an action"
                raise self.fail(message)
            kind, word = str(match.lastgroup), match[0]
            position = match.end()
            if kind == "close":
                self.trim = word.startswith("-")
                self.tokens.append(_Token("end", "", self._line_at(position), spaced=True))
                self.position = position
                return True
            if kind == "space":
                spaced = True
                continue
            self.tokens.append(_Token(kind, word, self._line_at(match.start()), spaced))
            spaced = False

    def body(self, *, top: bool = False) -> tuple[tuple[Node, ...], _Token | None]:
        """Read nodes up to an ``end`` or ``else``, which is returned."""
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            message = "the blocks are nested too deeply"
            raise self.fail(message)
        out: list[Node] = []
        while True:
            opened = _OPEN.search(self.text, self.position)
            if opened is None:
                if not top:
                    self._line_at(len(self.text))
                    message = "a block has no end"
                    raise self.fail(message)
                rest = self._text(len(self.text), trim=False)
                self.depth -= 1
                return (*out, Text(rest)) if rest else tuple(out), None
            before = self._text(opened.start(), trim=opened[1] is not None)
            if before:
                out.append(Text(before))
            self._line_at(opened.start())
            self.position = opened.end()
            if not self._action():
                continue
            first = self.tokens[0]
            if first.kind == "name" and first.text in ("end", "else"):
                if top:
                    message = f"{first.text} closes nothing"
                    raise self.fail(message)
                self.index = 1
                self.depth -= 1
                return tuple(out), first
            node = self._node()
            if node is not None:
                out.append(node)

    def _node(self) -> Node | None:
        token = self.tokens[0]
        word = token.text if token.kind == "name" else ""
        if word in ("if", "with", "range"):
            self.index = 1
            return self._block(word)
        if word in ("break", "continue") and self.tokens[1].kind == "end":
            return Jump(word)
        if word == "define":
            self.index = 1
            name = self._name()
            self._done()
            self.named[name] = self._whole()
            return None
        if word == "block":
            self.index = 1
            name = self._name()
            pipeline = self.pipeline()
            self._done()
            self.named[name] = self._whole()
            return Template(name, pipeline, token.line)
        if word == "template":
            self.index = 1
            name = self._name()
            rest = None if self.tokens[self.index].kind == "end" else self.pipeline()
            self._done()
            return Template(name, rest, token.line)
        if token.kind == "end":
            message = "an action is empty"
            raise self.fail(message)
        pipeline = self.pipeline(assigns=True)
        self._done()
        return Action(pipeline)

    def _whole(self) -> tuple[Node, ...]:
        body, ended = self.body()
        if ended is not None and ended.text == "else":
            message = "else belongs to no block"
            raise self.fail(message)
        return body

    def _block(self, word: str) -> Node:
        pipeline = self.pipeline(assigns=True, loop=word == "range")
        self._done()
        body, ended = self.body()
        other: tuple[Node, ...] = ()
        if ended is not None and ended.text == "else":
            token = self.tokens[self.index]
            if token.kind == "name" and token.text in ("if", "with"):
                self.index += 1
                self.depth += 1
                if self.depth > _MAX_DEPTH:
                    message = "the blocks are nested too deeply"
                    raise self.fail(message)
                other = (self._block(token.text),)
                self.depth -= 1
            else:
                self._done()
                other = self._whole()
        if word == "if":
            return If(pipeline, body, other)
        return (With if word == "with" else Range)(pipeline, body, other)

    # Pipelines

    def _peek(self) -> _Token:
        return self.tokens[self.index]

    def _name(self) -> str:
        token = self._peek()
        if token.kind not in ("string", "raw"):
            message = "a template name has to be a text"
            raise self.fail(message)
        self.index += 1
        return _unquote(token.text) if token.kind == "string" else token.text[1:-1]

    def _done(self) -> None:
        if self._peek().kind != "end":
            message = f"unexpected {self._peek().text!r}"
            raise self.fail(message)

    def pipeline(self, *, assigns: bool = False, loop: bool = False) -> Pipeline:
        """Read a pipeline, with the variables it sets."""
        line, declares = self._peek().line, False
        names: tuple[str, ...] = ()
        if assigns and self._peek().kind == "variable":
            ahead = self.tokens[self.index + 1]
            if ahead.text in (":=", "="):
                names, declares = (self._peek().text,), ahead.text == ":="
                self.index += 2
            elif loop and ahead.text == ",":
                second, sign = self.tokens[self.index + 2], self.tokens[self.index + 3]
                if second.kind != "variable" or sign.text not in (":=", "="):
                    message = "range has an unreadable list of variables"
                    raise self.fail(message)
                names, declares = (self._peek().text, second.text), sign.text == ":="
                self.index += 4
        calls = [self._call()]
        while self._peek().text == "|" and self._peek().kind == "punctuation":
            self.index += 1
            calls.append(self._call())
        return Pipeline(tuple(calls), line, names, declares)

    def _call(self) -> Call:
        terms: list[Term] = []
        while True:
            token = self._peek()
            if token.kind == "end" or token.text in ("|", ")"):
                break
            terms.append(self._term())
        if not terms:
            message = "a command is missing"
            raise self.fail(message)
        return Call(tuple(terms))

    def _names(self) -> tuple[str, ...]:
        out: list[str] = []
        while self._peek().kind == "field" and not self._peek().spaced:
            out.append(self._peek().text[1:])
            self.index += 1
        return tuple(out)

    def _term(self) -> Term:
        token = self._peek()
        self.index += 1
        if token.kind == "string":
            return Literal(_unquote(token.text))
        if token.kind == "raw":
            return Literal(token.text[1:-1])
        if token.kind == "char":
            text = _unquote(token.text)
            return Literal(ord(text) if len(text) == 1 else text)
        if token.kind == "number":
            return Literal(_number(token.text))
        if token.kind == "field":
            return Field((token.text[1:], *self._names()))
        if token.kind == "variable":
            return Variable(token.text, self._names())
        if token.kind == "name":
            if token.text in ("true", "false"):
                return Literal(token.text == "true")
            return Literal(None) if token.text == "nil" else Function(token.text)
        if token.text == ".":
            return Field(())
        if token.text == "(":
            self.depth += 1
            if self.depth > _MAX_DEPTH:
                message = "the brackets are nested too deeply"
                raise self.fail(message)
            inner = self.pipeline()
            if self._peek().text != ")":
                message = "a bracket is not closed"
                raise self.fail(message)
            self.index += 1
            self.depth -= 1
            names = self._names()
            return Chain(inner, names) if names else inner
        message = f"unexpected {token.text!r}"
        raise self.fail(message)


@lru_cache(maxsize=2048)
def parse_template(text: str) -> Define:
    """Parse a template file.

    Raises:
        TemplateError: The text is not a template; the error has the line.
    """
    if len(text) > _MAX_TEXT:
        message = "the template is too large"
        raise TemplateError(message, line=1)
    parser = _Parser(text)
    try:
        body, _ = parser.body(top=True)
    except TemplateError as exc:
        raise (
            exc if exc.line is not None else TemplateError(exc.message, line=parser.line)
        ) from None
    except RecursionError:
        message = "the template is nested too deeply"
        raise TemplateError(message, line=parser.line) from None
    return Define(body, parser.named)
