"""Values that cannot be known before deployment, and strings with such values inside.

A :class:`Blank` stands for one value. Azure templates link resources by names and ids that
are built from text (``concat('nic-', parameters('vmName'))``), so a blank inside a string
must keep its identity: two names built the same way from the same blank are the same name.
Inside a string a blank is therefore a token, a number between two private characters, and
ordinary string functions leave it whole. :class:`Blanks` hands out the tokens.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.parsers.azure.limits import MAX_NODES

__all__ = ["Blank", "Blanks", "EvalError", "LimitReached", "clean_text", "has_token", "key_of"]

_OPEN: Final = "\ue000"
_CLOSE: Final = "\ue001"
_TOKEN: Final = re.compile(f"{_OPEN}(\\d+){_CLOSE}")


class EvalError(Exception):
    """An expression Azure would reject: a wrong type, a missing property, a bad argument."""


class LimitReached(EvalError):
    """The template needs more work or memory than the limits allow."""


@dataclass(frozen=True, slots=True, eq=False)
class Blank:
    """A value only Azure or the person deploying knows.

    Attributes:
        key: What makes two blanks the same value.
        text: How the value is shown inside a name (``{subscription}``, ``vmName``).
        reasons: Why it is not known.
        params: Root parameters without a value that it depends on.
        refs: Ids of the resources whose deployment gives the value, with the property read.
        identity: Whether the value only tells one deployment from another (a subscription
            id, a unique string). Such a value never changes what a template costs, so a
            name holding one counts as known.
    """

    key: str
    text: str
    reasons: frozenset[str] = frozenset()
    params: frozenset[str] = frozenset()
    refs: frozenset[tuple[str, str]] = frozenset()
    identity: bool = False

    def __eq__(self, other: object) -> bool:
        """Two blanks are equal when they stand for the same value."""
        return isinstance(other, Blank) and other.key == self.key

    def __hash__(self) -> int:
        """Hash by identity of the value."""
        return hash(self.key)


def clean_text(text: str) -> str:
    """Remove the characters used for tokens from text read from a file."""
    if _OPEN in text or _CLOSE in text:
        return text.replace(_OPEN, "\ufffd").replace(_CLOSE, "\ufffd")
    return text


def has_token(text: str) -> bool:
    """Whether a string holds a blank."""
    return _OPEN in text


class Blanks:
    """The blanks met while reading one stack root, and the strings built from them."""

    def __init__(self) -> None:
        """Start with no blanks."""
        self._all: list[Blank] = []
        self._numbers: dict[str, int] = {}

    def token(self, blank: Blank) -> str:
        """Return the token that stands for ``blank`` inside a string."""
        number = self._numbers.get(blank.key)
        if number is None:
            number = self._numbers[blank.key] = len(self._all)
            self._all.append(blank)
        return f"{_OPEN}{number}{_CLOSE}"

    def within(self, text: str) -> list[Blank]:
        """Return the blanks inside a string, in order."""
        if _OPEN not in text:
            return []
        return [self._all[int(n)] for n in _TOKEN.findall(text)]

    def value(self, text: str) -> str | Blank:
        """Return the blank when the whole string is one token, else the string."""
        if text.startswith(_OPEN):
            match = _TOKEN.fullmatch(text)
            if match is not None:
                return self._all[int(match[1])]
        return text

    def pieces(self, text: str) -> list[str | Blank]:
        """Split a string into literal text and blanks."""
        out: list[str | Blank] = []
        for position, part in enumerate(_TOKEN.split(text)):
            if position % 2:
                out.append(self._all[int(part)])
            elif part:
                out.append(part)
        return out

    def show(self, text: str) -> str:
        """Return a string with each blank written as its text."""
        if _OPEN not in text:
            return text
        return _TOKEN.sub(lambda m: self._all[int(m[1])].text, text)

    def prefix(self, text: str) -> str:
        """Return the literal text before the first blank."""
        return text.split(_OPEN, 1)[0]

    def suffix(self, text: str) -> str:
        """Return the literal text after the last blank."""
        return text.rsplit(_CLOSE, 1)[-1]

    def find(self, value: object) -> list[Blank]:
        """Return every blank inside a value, however deep.

        Raises:
            LimitReached: When the value has too many parts.
        """
        found: dict[str, Blank] = {}
        for item in walk(value):
            if isinstance(item, Blank):
                found.setdefault(item.key, item)
            elif isinstance(item, str) and _OPEN in item:
                for blank in self.within(item):
                    found.setdefault(blank.key, blank)
        return list(found.values())

    def derived(self, name: str, args: Iterable[object], blanks: Iterable[Blank]) -> Blank:
        """Return the unknown result of applying ``name`` to arguments holding ``blanks``."""
        found = list(blanks)
        identity = all(b.identity for b in found)
        text = next((self.show(a) for a in args if isinstance(a, str)), None)
        return Blank(
            key=f"{name}({key_of(list(args))})",
            text=text or (found[0].text if found else name),
            reasons=frozenset(r for b in found for r in b.reasons),
            params=frozenset(p for b in found for p in b.params),
            refs=frozenset(r for b in found for r in b.refs),
            identity=identity,
        )


def walk(value: object) -> Iterator[object]:
    """Yield every value inside ``value``, itself included, up to :data:`MAX_NODES`.

    Raises:
        LimitReached: When there are more.
    """
    stack = [value]
    count = 0
    while stack:
        count += 1
        if count > MAX_NODES:
            raise LimitReached("a value has too many parts to read")
        item = stack.pop()
        yield item
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, list | tuple):
            stack.extend(item)


def key_of(value: object) -> str:
    """Return a short stable text that is the same for equal values.

    Raises:
        LimitReached: When the value has too many parts.
    """
    for _ in walk(value):  # bounds shared parts before they are written out
        pass
    text = json.dumps(value, sort_keys=True, default=_plain, separators=(",", ":"))
    if len(text) <= 64:
        return text
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _plain(value: Any) -> str:  # noqa: ANN401
    return value.key if isinstance(value, Blank) else type(value).__name__
