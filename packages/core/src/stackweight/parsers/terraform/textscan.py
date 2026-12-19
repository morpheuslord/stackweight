"""Small scanning helpers for HCL source text, shared by the loader and the grammar."""

from __future__ import annotations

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
        if text.startswith(("${", "%{"), i):
            i = matching_brace(text, i + 1) + 1
            continue
        i += 1
    msg = f"unterminated string at offset {start}"
    raise UnbalancedBraces(msg)


def quote_template(raw: str) -> str:
    """Turn a JSON-syntax template string into HCL quoted-template source.

    Literal text is escaped; ``${...}`` and ``%{...}`` sequences are copied unchanged because
    their contents are expressions, not string text.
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


_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}
