"""Split Bicep source into tokens.

Strings with expressions inside become one token that holds the text parts and the tokens of
each expression, so the parser never looks at characters. Newlines are tokens because they
separate statements, object properties and array items.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from stackweight.characters import character

__all__ = ["BicepSyntaxError", "Token", "tokenize"]

_MAX_NESTING: Final = 40
"""Deepest nesting of strings inside expressions inside strings."""

_SPACE: Final = re.compile(r"[ \t\f\v\u00a0\ufeff]+|//[^\r\n]*|#[a-z-]+[^\r\n]*")
_NEWLINE: Final = re.compile(r"(?:\r\n|\n|\r)")
_WORD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER: Final = re.compile(r"\d+")
_MARK: Final = re.compile(
    r"\.\.\.|\.\?|::|=>|==|=~|!=|!~|<=|>=|&&|\|\||\?\?|[{}()\[\]:,.?!=<>+\-*/%|@^]"
)
_MULTILINE: Final = re.compile(r"(\$*)'''")
_ESCAPES: Final = {"\\": "\\", "'": "'", "n": "\n", "r": "\r", "t": "\t", "$": "$"}


class BicepSyntaxError(Exception):
    """The source is not Bicep. ``line`` is where reading stopped."""

    def __init__(self, message: str, line: int) -> None:
        """Keep the line for the warning."""
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass(frozen=True, slots=True)
class Token:
    """One token.

    Attributes:
        kind: ``word``, ``number``, ``string``, ``mark``, ``newline`` or ``end``.
        text: The word, digits or mark.
        line: The line it starts on.
        column: Its column, 0 for a token at the start of a line.
        parts: The pieces of a string: text, or the tokens of an expression.
    """

    kind: str
    text: str
    line: int
    column: int
    parts: tuple[str | tuple[Token, ...], ...] = ()


def tokenize(source: str) -> tuple[Token, ...]:
    """Return the tokens of a file, ending with one of kind ``end``.

    Raises:
        BicepSyntaxError: On a character or string that Bicep does not allow.
    """
    lexer = _Lexer(source)
    tokens = lexer.run(0)
    return tokens


class _Lexer:
    def __init__(self, source: str) -> None:
        self.source = source
        self.at = 0
        self.line = 1
        self.start = 0

    def error(self, message: str) -> BicepSyntaxError:
        return BicepSyntaxError(message, self.line)

    def run(self, depth: int) -> tuple[Token, ...]:
        """Read tokens to the end of the source, or to the ``}`` that closes an expression."""
        if depth > _MAX_NESTING:
            raise self.error("strings are nested too deeply")
        out: list[Token] = []
        source, size = self.source, len(self.source)
        braces = 0
        while self.at < size:
            match = _SPACE.match(source, self.at)
            if match is not None:
                self.at = match.end()
                continue
            line, column = self.line, self.at - self.start
            match = _NEWLINE.match(source, self.at)
            if match is not None:
                self.new_line(match.end())
                if not out or out[-1].kind != "newline":
                    out.append(Token("newline", "", line, column))
                continue
            if source.startswith("/*", self.at):
                self.comment()
                continue
            match = _WORD.match(source, self.at)
            if match is not None:
                self.at = match.end()
                out.append(Token("word", match[0], line, column))
                continue
            if source[self.at] == "'" or _MULTILINE.match(source, self.at):
                out.append(Token("string", "", line, column, self.string(depth)))
                continue
            match = _NUMBER.match(source, self.at)
            if match is not None:
                self.at = match.end()
                out.append(Token("number", match[0], line, column))
                continue
            match = _MARK.match(source, self.at)
            if match is None:
                raise self.error(f"unexpected character {source[self.at]!r}")
            mark = match[0]
            if mark == "}" and depth and not braces:
                return (*out, Token("end", "", line, column))
            braces += (mark == "{") - (mark == "}")
            self.at = match.end()
            out.append(Token("mark", mark, line, column))
        if depth:
            raise self.error("an expression inside a string has no end")
        return (*out, Token("end", "", self.line, 0))

    def new_line(self, at: int) -> None:
        self.at = self.start = at
        self.line += 1

    def comment(self) -> None:
        end = self.source.find("*/", self.at + 2)
        if end < 0:
            raise self.error("a comment has no end")
        self.skip_to(end + 2)

    def skip_to(self, end: int) -> None:
        """Move to ``end``, counting the lines passed."""
        for match in _NEWLINE.finditer(self.source, self.at, end):
            self.line += 1
            self.start = match.end()
        self.at = end

    def string(self, depth: int) -> tuple[str | tuple[Token, ...], ...]:
        match = _MULTILINE.match(self.source, self.at)
        if match is not None:
            return self.multiline(len(match[1]), match.end(), depth)
        self.at += 1
        parts: list[str | tuple[Token, ...]] = []
        text: list[str] = []
        source, size = self.source, len(self.source)
        while True:
            if self.at >= size or source[self.at] in "\r\n":
                raise self.error("a string has no end")
            char = source[self.at]
            if char == "'":
                self.at += 1
                return (*parts, "".join(text))
            if char == "\\":
                text.append(self.escape())
            elif source.startswith("${", self.at):
                self.at += 2
                parts.extend(["".join(text), self.run(depth + 1)])
                text = []
                self.at += 1  # the closing brace
            else:
                text.append(char)
                self.at += 1

    def escape(self) -> str:
        char = self.source[self.at + 1 : self.at + 2]
        if char == "u":
            match = re.compile(r"\\u\{([0-9a-fA-F]{1,6})\}").match(self.source, self.at)
            if match is None or int(match[1], 16) > 0x10FFFF:
                raise self.error("an escape in a string is not valid")
            self.at = match.end()
            return character(int(match[1], 16))
        if char not in _ESCAPES:
            raise self.error("an escape in a string is not valid")
        self.at += 2
        return _ESCAPES[char]

    def multiline(
        self, dollars: int, start: int, depth: int
    ) -> tuple[str | tuple[Token, ...], ...]:
        """Read ``'''text'''``: nothing is escaped, and a first empty line is left out."""
        self.skip_to(start)
        match = _NEWLINE.match(self.source, self.at)
        if match is not None:
            self.new_line(match.end())
        marker = "$" * dollars + "{" if dollars else None
        parts: list[str | tuple[Token, ...]] = []
        while True:
            end = self.source.find("'''", self.at)
            if end < 0:
                raise self.error("a string has no end")
            opening = self.source.find(marker, self.at, end) if marker else -1
            if opening >= 0:
                text = self.source[self.at : opening]
                self.skip_to(opening + dollars + 1)
                parts.extend([text, self.run(depth + 1)])
                self.at += 1
                continue
            while self.source.startswith("'", end + 3):  # extra quotes belong to the text
                end += 1
            text = self.source[self.at : end]
            self.skip_to(end + 3)
            return (*parts, text)
