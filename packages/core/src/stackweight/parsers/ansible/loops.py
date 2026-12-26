"""The items of a task's loop: ``loop`` and the ``with_*`` lookups that need nothing but values."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.models.values import Unknown
from stackweight.parsers.ansible.filters import FilterBlocked, cartesian, flat, subelements
from stackweight.parsers.ansible.module_build import MAX_INSTANCES
from stackweight.parsers.ansible.templating import Rendered

__all__ = ["loop_items"]

_NUMBER: Final = r"0?x?[0-9a-f]+"
_SEQUENCE: Final = re.compile(
    rf"(?:({_NUMBER})-)?({_NUMBER})(?:/({_NUMBER}))?(?::(.+))?", re.IGNORECASE
)
_FORMAT: Final = re.compile(r"[^%]*%0?\d{0,3}[dxXo][^%]*")


def loop_items(kind: str, value: Rendered) -> list[Rendered] | Unknown:
    """Return what a loop goes over.

    Args:
        kind: ``loop``, or the lookup after ``with_``.
        value: The value of the loop, rendered.

    Returns:
        The items, or why they are not known.
    """
    read = _KINDS.get(kind)
    if read is None:
        return Unknown.of(f"lookup not evaluated: {kind}")
    if isinstance(value, Unknown):
        return value
    try:
        items = read(value)
    except (FilterBlocked, KeyError, TypeError, ValueError):
        return Unknown.of(f"with_{kind} not understood")
    if isinstance(items, list) and len(items) > MAX_INSTANCES:
        return Unknown.of(f"loop longer than the limit of {MAX_INSTANCES}")
    return items


def _listed(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    return list(value) if isinstance(value, list) else Unknown.of("loop is not a list")


def _several(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    return _listed([value] if isinstance(value, str) else value)


def _items(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    items = _several(value)
    return items if isinstance(items, Unknown) else flat(items, 1, skip_nulls=False)


def _flattened(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    items = _several(value)
    return items if isinstance(items, Unknown) else flat(items)


def _indexed(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    items = _items(value)
    return items if isinstance(items, Unknown) else [[i, v] for i, v in enumerate(items)]


def _dict(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    if not isinstance(value, dict):
        return Unknown.of("with_dict needs a mapping")
    return [{"key": k, "value": v} for k, v in value.items()]


def _together(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    if not isinstance(value, list) or not all(isinstance(v, list) for v in value):
        return Unknown.of("with_together needs a list of lists")
    longest = max((len(v) for v in value), default=0)
    return [[v[i] if i < len(v) else None for v in value] for i in range(longest)]


def _nested(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    given = _listed(value)
    if isinstance(given, Unknown):
        return given
    unknown = next((v for v in given if isinstance(v, Unknown)), None)
    if unknown is not None:
        return unknown
    return [flat(row) for row in cartesian(*(v if isinstance(v, list) else [v] for v in given))]


def _subelements(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    source, path, *flags = value
    if isinstance(source, Unknown):
        return source
    skip = bool(flags) and isinstance(flags[0], Mapping) and bool(flags[0].get("skip_missing"))
    return list(subelements(source, path, skip))


def _sequence(value: Any) -> list[Any] | Unknown:  # noqa: ANN401
    """Numbers as text: ``start=1 end=4 format=web%02d``, ``count=4`` or ``1-8/2``."""
    text = str(value[0] if isinstance(value, list) and len(value) == 1 else value).strip()
    short = _SEQUENCE.fullmatch(text)
    if short is not None:
        names = ("start", "end", "stride", "format")
        given = {k: v for k, v in zip(names, short.groups(), strict=True) if v is not None}
    else:
        given = dict(part.split("=", 1) for part in text.split())
    start, stride = int(given.get("start", "1"), 0), int(given.get("stride", "1"), 0)
    if "count" in given:
        end = start + int(given["count"], 0) * stride - (1 if stride > 0 else -1)
    else:
        end = int(given["end"], 0)
    shape = given.get("format", "%d")
    if stride == 0 or given.keys() - {"start", "end", "stride", "count", "format"}:
        msg = f"sequence {text!r}"
        raise ValueError(msg)
    if not _FORMAT.fullmatch(shape):
        msg = f"format {shape!r}"
        raise ValueError(msg)
    numbers = range(start, end + (1 if stride > 0 else -1), stride)[: MAX_INSTANCES + 1]
    return [shape % n for n in numbers]


_KINDS: Final[dict[str, Callable[[Any], list[Any] | Unknown]]] = {
    "loop": _listed,
    "list": _several,
    "items": _items,
    "indexed_items": _indexed,
    "dict": _dict,
    "together": _together,
    "nested": _nested,
    "cartesian": _nested,
    "subelements": _subelements,
    "sequence": _sequence,
    "flattened": _flattened,
}
