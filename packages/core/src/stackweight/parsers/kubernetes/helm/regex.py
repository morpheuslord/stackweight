r"""Regular expressions of templates, with limits on how long they may take.

Go's expressions always take linear time; Python's can take forever on a hostile pattern. So a
pattern whose repeats are nested only reads short texts, and the length another may read
falls with the number of its repeats. A repeat that has to stop at the text after it, such as
``\\s*=``, has one way to match and does not count.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Final

from stackweight.parsers.kubernetes.helm.errors import TemplateError

__all__ = ["compiled", "price", "replacement"]

_MAX_PATTERN: Final = 2_000
_STEPS: Final = 100_000_000.0
_NESTED_LENGTH: Final = 24
_CLASSES: Final = {
    "alnum": "0-9A-Za-z", "alpha": "A-Za-z", "digit": "0-9", "lower": "a-z", "upper": "A-Z",
    "space": r"\t\n\v\f\r ", "blank": r"\t ", "word": "0-9A-Za-z_", "xdigit": "0-9A-Fa-f",
    "punct": r"!-/:-@\[-`{-~", "cntrl": r"\x00-\x1f\x7f", "graph": "!-~", "print": " -~",
}  # fmt: skip
_CLASS: Final = re.compile(r"\[:([a-z]+):\]")
_GROUP: Final = re.compile(r"\$(?:\{(\w+)\}|(\w+)|(\$))")


def _stops(pattern: str, atom: str, index: int) -> bool:
    """Whether a repeat of ``atom`` has to end at the text that follows it."""
    following = pattern[index : index + 1]
    if following == "\\":
        following = pattern[index + 1 : index + 2]
        index += 1
        if following.isalnum():
            return False
    elif following in ("", ".", "[", "(", ")", "|", "^", "$", "?", "*", "+", "{"):
        return False
    if pattern[index + 1 : index + 2] in ("?", "*", "{"):
        return False  # what follows may be missing
    try:
        return re.fullmatch(atom, following) is None
    except re.error:
        return False


def _repeats(pattern: str) -> tuple[int, int]:
    """Return how many open-ended repeats a pattern has, and how many hold a choice inside."""
    count, nested, depth_with, escaped, in_class = 0, 0, [False], False, False
    index, atom = 0, ""
    while index < len(pattern):
        char, start = pattern[index], index
        index += 1
        if escaped:
            escaped = False
            atom = pattern[start - 1 : index]
            continue
        if char == "\\":
            escaped = True
        elif in_class:
            in_class = char != "]"
            atom += char
        elif char == "[":
            in_class = True
            atom = char
            if pattern[index : index + 1] == "^":
                index += 1
                atom += "^"
            if pattern[index : index + 1] == "]":
                index += 1
                atom += "]"
        elif char == "(":
            depth_with.append(False)
        elif char == ")" and len(depth_with) > 1:
            inside = depth_with.pop()
            following = pattern[index : index + 1]
            nested += inside and following in ("*", "+", "{")
            depth_with[-1] = depth_with[-1] or inside
            atom = ""
        elif char in "*+" or (char == "{" and pattern[index : index + 1].isdigit()):
            if char == "{" or not _stops(pattern, atom, index):
                count += 1
            depth_with[-1] = True
        elif char == "|" or (char == "?" and pattern[start - 1 : start] != "("):
            depth_with[-1] = True
        else:
            atom = char
    return count, nested


@lru_cache(maxsize=1024)
def _compile(pattern: str) -> tuple[re.Pattern[str], int, int, int]:
    if len(pattern) > _MAX_PATTERN:
        message = "a regular expression is too long"
        raise TemplateError(message)
    text = _CLASS.sub(lambda m: _CLASSES.get(m[1], m[0]), pattern).replace(r"\z", r"\Z")
    try:
        made = re.compile(text)
    except (re.error, OverflowError, RecursionError) as exc:
        message = f"{pattern!r} is not a regular expression: {exc}"
        raise TemplateError(message) from None
    count, nested = _repeats(pattern)
    longest = _NESTED_LENGTH // nested if nested else int(_STEPS ** (1.0 / (count + 1)))
    return made, longest, count, nested


def compiled(pattern: object, subject: str) -> re.Pattern[Any]:
    """Return the expression, when it can read ``subject`` in reasonable time."""
    if not isinstance(pattern, str):
        message = "a regular expression has to be a text"
        raise TemplateError(message)
    made, longest, _, _ = _compile(pattern)
    if len(subject) > longest:
        message = f"{pattern!r} could take too long on a text of {len(subject)} characters"
        raise TemplateError(message)
    return made


def price(pattern: object, subject: str) -> int:
    """Return how many steps of a template a match may cost at worst."""
    if not isinstance(pattern, str):
        return 1
    _, longest, count, nested = _compile(pattern)
    size = min(len(subject), longest)
    worst = 2.0**size if nested else float(size) ** (count + 1)
    return 1 + int(worst / 20.0)


def replacement(text: str) -> Callable[[re.Match[str]], str]:
    """Return what Go puts in place of a match for a text such as ``${1}-x``.

    ``$1x`` is the group called ``1x``; a group that the expression doesn't have is empty
    (https://pkg.go.dev/regexp#Regexp.Expand).
    """

    def fill(match: re.Match[str]) -> str:
        def group(name: re.Match[str]) -> str:
            if name[3]:
                return "$"
            wanted = name[1] or name[2]
            key: int | str = int(wanted) if wanted.isdecimal() else wanted
            known = key <= match.re.groups if isinstance(key, int) else key in match.re.groupindex
            return (match[key] or "") if known else ""

        return _GROUP.sub(group, text)

    return fill
