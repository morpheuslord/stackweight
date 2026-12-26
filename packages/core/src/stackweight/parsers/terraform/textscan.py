"""Small scanning helpers for HCL source text, shared by the loader and the grammar."""

from __future__ import annotations

import re
from typing import Final

from stackweight.errors import StackweightError


class UnbalancedBraces(StackweightError):
    """A ``${`` or ``%{`` sequence has no matching closing brace."""


def matching_brace(text: str, open_index: int) -> int:
    """Return the index of the ``}`` that closes the ``{`` at ``open_index``.

    Quoted strings inside the braces are skipped, including their own interpolations, so
    ``${lookup(m, "}")}`` is handled.

    Raises:
        UnbalancedBraces: when no closing brace exists.
    """
    depth = 0
    i = open_index
    while i < len(text):
        ch = text[i]
        if ch == '"':
            i = _skip_string(text, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    msg = f"unbalanced braces at offset {open_index}"
    raise UnbalancedBraces(msg)


def _skip_string(text: str, start: int) -> int:
    """Return the index just past the quoted string that starts at ``start``."""
    i = start + 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return i + 1
        if text.startswith(("$${", "%%{"), i):
            i += 3
            continue
        if text.startswith(("${", "%{"), i):
            i = matching_brace(text, i + 1) + 1
            continue
        i += 1
    msg = f"unterminated string at offset {start}"
    raise UnbalancedBraces(msg)


def quote_template(raw: str) -> str:
    """Turn the text of a template into HCL quoted-template source.

    Literal text is escaped; ``${...}`` and ``%{...}`` sequences are copied unchanged because
    their contents are expressions, not string text. A line end stays a line end. A quoted
    string of a ``.tf`` file can only write it as an escape, and the two differ: ``~}`` strips
    the escape and what follows it, but strips no further than the end of a line.
    """
    out: list[str] = ['"']
    i = 0
    while i < len(raw):
        if raw.startswith(("$${", "%%{"), i):
            out.append(raw[i : i + 3])
            i += 3
            continue
        if raw.startswith(("${", "%{"), i):
            try:
                end = matching_brace(raw, i + 1)
            except UnbalancedBraces:
                end = -1
            if end > 0:
                out.append(raw[i : end + 1])
                i = end + 1
                continue
        out.append(_ESCAPES.get(raw[i], raw[i]))
        i += 1
    out.append('"')
    return "".join(out)


_ESCAPES = {"\\": "\\\\", '"': '\\"', "\r": "\\r", "\t": "\\t"}

_HEREDOC: Final = re.compile(
    r'"<<(?P<flush>-?)(?P<end>[^\W\d][\w-]*)\n(?P<text>(?:.*?\n)??)[ \t]*(?P=end)"', re.DOTALL
)
"""A heredoc as python-hcl2 returns it: quoted, with line ends no other quoted string has."""


def quoted_heredocs(source: str) -> str:
    """Return expression source with its heredocs written as quoted templates."""
    if '"<<' not in source:
        return source

    def quoted(match: re.Match[str]) -> str:
        text = match["text"]
        return quote_template(_flushed(text) if match["flush"] else text)

    return _HEREDOC.sub(quoted, source)


def _flushed(text: str) -> str:
    """Take the smallest indent off every line, as ``<<-`` does.

    Blank lines do not count, nor do line ends inside ``${...}`` and ``%{...}``.
    """
    starts: list[int] = []
    i, at_start = 0, True
    while i < len(text):
        if at_start:
            starts.append(i)
            at_start = False
        if text.startswith(("$${", "%%{"), i):
            i += 3
        elif text.startswith(("${", "%{"), i):
            i = matching_brace(text, i + 1) + 1
        else:
            at_start = text[i] == "\n"
            i += 1
    indents = {s: _indent_at(text, s) for s in starts}
    width = min((n for s, n in indents.items() if text[s + n : s + n + 1] != "\n"), default=0)
    out: list[str] = []
    position = 0
    for start, indent in indents.items():
        out.append(text[position:start])
        position = start + min(width, indent)
    out.append(text[position:])
    return "".join(out)


def _indent_at(text: str, start: int) -> int:
    end = start
    while end < len(text) and text[end] in " \t\r":
        end += 1
    return end - start
