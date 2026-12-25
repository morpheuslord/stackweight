"""Values inside a template: what is empty, how they print, and how large they may grow."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any, Final

from stackweight.parsers.kubernetes.documents import plain_scalar
from stackweight.parsers.kubernetes.helm.errors import TemplateError

__all__ = [
    "MAX_ITEMS",
    "MAX_LENGTH",
    "Methods",
    "bounded",
    "is_empty",
    "same",
    "shown",
    "to_json",
    "to_yaml",
]

MAX_LENGTH: Final = 4_000_000
"""Most characters one value may have."""
MAX_ITEMS: Final = 200_000
"""Most items a list or mapping may have, and most parts a value is walked through."""
_MAX_INT: Final = 2**63
_MAX_DEPTH: Final = 80


class Methods:
    """An object with functions, such as ``.Files`` or ``.Capabilities.APIVersions``.

    Args:
        functions: The functions by name.
        fields: Plain fields by name.
        text: What it prints as.
        empty: Whether it counts as empty in an ``if``.
    """

    def __init__(
        self,
        functions: Mapping[str, Callable[..., object]],
        fields: Mapping[str, object] | None = None,
        text: str = "",
        *,
        empty: bool = False,
    ) -> None:
        """Keep what the object can do."""
        self.empty = empty
        self.functions = functions
        self.fields = fields or {}
        self.text = text


def bounded(value: object) -> object:
    """Return ``value``, or stop a template whose values grow without end."""
    if isinstance(value, str):
        if len(value) > MAX_LENGTH:
            message = "a text grows too long"
            raise TemplateError(message)
    elif isinstance(value, list | dict):
        if len(value) > MAX_ITEMS:
            message = "a list grows too long"
            raise TemplateError(message)
    elif isinstance(value, int) and not -_MAX_INT <= value < _MAX_INT:
        message = "a number grows too large"
        raise TemplateError(message)
    return value


def is_empty(value: object) -> bool:
    """Whether a value counts as empty: zero, false, nothing or without items."""
    if isinstance(value, Methods):
        return value.empty
    return not value


class _Budget:
    """Counts the parts of a value that are visited, so shared parts cannot blow up."""

    __slots__ = ("left",)

    def __init__(self) -> None:
        self.left = MAX_ITEMS

    def spend(self, depth: int) -> None:
        self.left -= 1
        if self.left < 0 or depth > _MAX_DEPTH:
            message = "a value is too large"
            raise TemplateError(message)


def same(left: object, right: object) -> bool:
    """Whether two values are deeply equal."""
    budget = _Budget()

    def walk(a: object, b: object, depth: int) -> bool:
        budget.spend(depth)
        if isinstance(a, dict) and isinstance(b, dict):
            return a.keys() == b.keys() and all(walk(v, b[k], depth + 1) for k, v in a.items())
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(
                walk(x, y, depth + 1) for x, y in zip(a, b, strict=True)
            )
        if isinstance(a, bool) or isinstance(b, bool):
            return a is b
        return (type(a) is type(b) and a == b) or (_is_number(a) and _is_number(b) and a == b)

    return walk(left, right, 0)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _float(value: float) -> str:
    """Write a float the way Go prints it with ``%v``."""
    if math.isnan(value) or math.isinf(value):
        return "NaN" if math.isnan(value) else ("+Inf" if value > 0 else "-Inf")
    if value == 0:
        return "0"
    _, digits, exponent = Decimal(repr(value)).normalize().as_tuple()
    if not isinstance(exponent, int):
        return repr(value)
    power = len(digits) + exponent - 1
    if -4 <= power < 21:
        return format(Decimal(repr(value)).normalize(), "f")
    text = "".join(map(str, digits))
    sign = "-" if value < 0 else ""
    fraction = f".{text[1:]}" if len(text) > 1 else ""
    return f"{sign}{text[0]}{fraction}e{'-' if power < 0 else '+'}{abs(power):02d}"


def shown(value: object) -> str:
    """Return a value as a template prints it."""
    if isinstance(value, str):
        return value
    budget = _Budget()

    def walk(item: object, depth: int) -> str:
        budget.spend(depth)
        if item is None:
            return "" if depth == 0 else "<nil>"
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, float):
            return _float(item)
        if isinstance(item, dict):
            pairs = " ".join(f"{k}:{walk(v, depth + 1)}" for k, v in sorted(item.items()))
            return f"map[{pairs}]"
        if isinstance(item, list):
            return "[" + " ".join(walk(v, depth + 1) for v in item) + "]"
        if isinstance(item, Methods):
            return item.text
        return str(item)

    return walk(value, 0)


# YAML and JSON


def _plain(value: object, budget: _Budget, depth: int = 0) -> Any:  # noqa: ANN401
    """Return a value as plain data that JSON can hold."""
    budget.spend(depth)
    if isinstance(value, dict):
        return {str(k): _plain(v, budget, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v, budget, depth + 1) for v in value]
    if isinstance(value, float):
        return int(value) if value.is_integer() and abs(value) < 1e21 else value
    if isinstance(value, Methods):
        return value.text
    return value


def to_json(value: object, *, indent: int | None = None) -> str:
    """Write a value as JSON."""
    plain = _plain(value, _Budget())
    separators = (",", ":") if indent is None else (",", ": ")
    return json.dumps(
        plain, indent=indent, sort_keys=True, ensure_ascii=False, separators=separators
    )


_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ufeff\u2028\u2029]")


_BARE: Final = re.compile(
    r"[A-Za-z0-9_./$(][A-Za-z0-9_./$()+=@%^~;<> \-]*(?::(?! )[A-Za-z0-9_./$()+=@%^~;<> \-]+)*"
)
"""Texts that need no quotes when they are not a number, a boolean or null."""


def _quoted(value: str) -> str:
    """Write a one-line text, in single quotes when it could be read as something else."""
    bare = (
        _BARE.fullmatch(value) is not None
        and not value.endswith((" ", ":"))
        and isinstance(plain_scalar(value), str)
    )
    return value if bare else "'" + value.replace("'", "''") + "'"


def _text(value: str, indent: int) -> str:
    if _CONTROL.search(value):
        return json.dumps(value)
    if "\n" not in value:
        return _quoted(value)
    body, kept = value.rstrip("\n"), len(value) - len(value.rstrip("\n"))
    if not body or "\t" in body.split("\n", 1)[0][:1]:
        return json.dumps(value)
    first = next(line for line in body.split("\n") if line.strip())
    mark = "2" if first.startswith(" ") or body.startswith("\n") else ""
    chomp = {0: "-", 1: ""}.get(kept, "+")
    pad = " " * (indent + 2)
    lines = "\n".join(pad + line if line else "" for line in body.split("\n"))
    return f"|{mark}{chomp}\n{lines}" + "\n" * max(0, kept - 1)


def _block(value: object, indent: int, out: list[str]) -> None:
    pad = " " * indent
    if isinstance(value, dict):
        for key, item in sorted(value.items()):
            head = f"{pad}{_quoted(key)}:"
            if isinstance(item, dict | list) and item:
                out.append(head)
                _block(item, indent if isinstance(item, list) else indent + 2, out)
            else:
                out.append(f"{head} {_scalar(item, indent)}")
        return
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict | list) and item:
                inner: list[str] = []
                _block(item, indent + 2, inner)
                inner[0] = f"{pad}- {inner[0][indent + 2 :]}"
                out.extend(inner)
            else:
                out.append(f"{pad}- {_scalar(item, indent)}")
        return
    out.append(pad + _scalar(value, indent))


def _scalar(value: object, indent: int) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _text(value, indent)
    if isinstance(value, dict | list):
        return "{}" if isinstance(value, dict) else "[]"
    return str(value)


def to_yaml(value: object) -> str:
    """Write a value as YAML in the style charts expect: sorted keys, blocks, no last newline."""
    out: list[str] = []
    plain = _plain(value, _Budget())
    if isinstance(plain, dict | list) and not plain:
        return _scalar(plain, 0)
    _block(plain, 0, out)
    return "\n".join(out)
