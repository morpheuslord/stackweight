"""Moving values between Python and the evaluator: activation pruning and result checks."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.expr.errors import ExpressionError
from stackweight.models.values import JSONValue, Unknown

# Deepest nesting of lists and maps accepted in an activation or a result.
MAX_VALUE_DEPTH: Final = 64

_AFTER_APPLY: Final = "known after apply: "
_SET: Final = "\x00set"
"""What a value that is only asked for with ``has()`` reads as."""


@dataclass(slots=True)
class Prepared:
    """The activation as the evaluator receives it, and what was found while building it.

    Attributes:
        data: Only the referenced parts of the activation, numbers converted to floats.
        unknown: The merge of every ``Unknown`` met at a path the expression names or in a
            list, or None.
        inner: The merge of every ``Unknown`` met as a field further inside, or None.
        inner_keys: The names of those fields.
        missing: Activation names the expression reads that are absent.
        largest: The length of the largest list or map included.
    """

    data: dict[str, Any] = field(default_factory=dict)
    unknown: Unknown | None = None
    inner: Unknown | None = None
    inner_keys: set[str] = field(default_factory=set)
    missing: list[str] = field(default_factory=list)
    largest: int = 0


class ActivationBuilder:
    """Builds the evaluator's activation from the paths an expression reads.

    Only the values at those paths are copied, which keeps conversion cheap for wide inputs
    and means the evaluator cannot read anything the expression did not reference.

    Args:
        source: The expression source, for error messages.
        paths: The dotted paths the expression reads.
        asked: Those it only asks for with ``has()``. A value known after apply is set, so
            the answer does not wait for it.
        asked_fields: The same for the names of fields of list items.
    """

    __slots__ = ("_asked", "_asked_fields", "_paths", "_source")

    def __init__(
        self,
        source: str,
        paths: frozenset[str],
        asked: frozenset[str] = frozenset(),
        asked_fields: frozenset[str] = frozenset(),
    ) -> None:
        """Keep the shortest paths: ``attrs`` covers ``attrs.size_gb``."""
        self._source = source
        self._asked_fields = asked_fields
        self._asked = frozenset(tuple(path.split(".")) for path in asked)
        kept: list[tuple[str, ...]] = []
        for path in sorted(paths, key=lambda p: (p.count("."), p)):
            parts = tuple(path.split("."))
            if not any(parts[: len(k)] == k for k in kept):
                kept.append(parts)
        self._paths = tuple(kept)

    def build(self, activation: Mapping[str, Any], inner_text: str | None = None) -> Prepared:
        """Copy and convert the referenced values out of ``activation``.

        Args:
            activation: The variables.
            inner_text: Stands in for each unknown field inside a value; without it the field
                is left out.

        Raises:
            ExpressionError: When a referenced value is not a JSON value.
        """
        out = Prepared()
        for parts in self._paths:
            root = parts[0]
            if root not in activation:
                out.missing.append(root)
                continue
            dest: dict[str, Any] = out.data
            key, current = root, activation[root]
            for segment in parts[1:]:
                if isinstance(current, Unknown) or not isinstance(current, Mapping):
                    break
                dest = dest.setdefault(key, {})
                if segment not in current:
                    key = ""
                    break
                key, current = segment, current[segment]
            else:  # read to the end: the value asked for and not one on the way to it
                if key and _after_apply(current) and parts in self._asked:
                    dest[key] = _SET
                    continue
            if key:
                dest[key] = self._convert(current, out, 0, inner_text)
        return out

    def _convert(self, value: object, out: Prepared, depth: int, inner_text: str | None) -> object:
        if isinstance(value, Unknown):
            out.unknown = value if out.unknown is None else out.unknown.merge(value)
            return None
        if value is None or isinstance(value, bool | str):
            return value
        if isinstance(value, int | float):
            try:
                number = float(value)
            except OverflowError:
                number = math.inf
            if not math.isfinite(number):
                raise ExpressionError(self._source, f"input {value!r} is not a finite number")
            return number
        if depth >= MAX_VALUE_DEPTH:
            raise ExpressionError(
                self._source, f"input is nested deeper than {MAX_VALUE_DEPTH} levels"
            )
        if isinstance(value, Mapping):
            out.largest = max(out.largest, len(value))
            converted: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ExpressionError(self._source, f"input map key {key!r} is not a string")
                if key in self._asked_fields and _after_apply(item):
                    converted[key] = _SET
                    continue
                if isinstance(item, Unknown):
                    out.inner = item if out.inner is None else out.inner.merge(item)
                    out.inner_keys.add(key)
                    if inner_text is not None:
                        converted[key] = inner_text
                    continue
                converted[key] = self._convert(item, out, depth + 1, inner_text)
            return converted
        if isinstance(value, list | tuple):
            out.largest = max(out.largest, len(value))
            return [self._convert(item, out, depth + 1, inner_text) for item in value]
        raise ExpressionError(
            self._source, f"input of type {type(value).__name__} is not a JSON value"
        )


def _after_apply(value: object) -> bool:
    """Whether a value is set to something the cloud gives, such as a new resource's id."""
    return isinstance(value, Unknown) and all(r.startswith(_AFTER_APPLY) for r in value.reasons)


def size_at(activation: Mapping[str, Any], path: str) -> int | None:
    """Return the length of the list, map or string at ``path``, or None if there is none."""
    current: Any = activation
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return None
        current = current[segment]
    if isinstance(current, Mapping | list | tuple | str):
        return len(current)
    return None


def to_json(source: str, value: object, max_items: int, depth: int = 0) -> JSONValue:
    """Check that an evaluator result is a JSON value and return it as plain Python types.

    Raises:
        ExpressionError: For bytes, timestamps, durations, types, non-finite numbers, maps
            with non-string keys, deep nesting, or lists and maps over ``max_items``.
    """
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ExpressionError(source, f"result {value!r} is not a finite number")
        return value
    if depth >= MAX_VALUE_DEPTH:
        raise ExpressionError(source, f"result is nested deeper than {MAX_VALUE_DEPTH} levels")
    if isinstance(value, list | dict) and len(value) > max_items:
        raise ExpressionError(
            source, f"result list or map has {len(value)} items; the limit is {max_items}"
        )
    if isinstance(value, list):
        return [to_json(source, item, max_items, depth + 1) for item in value]
    if isinstance(value, dict):
        result: dict[str, JSONValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ExpressionError(source, f"result map key {key!r} is not a string")
            result[key] = to_json(source, item, max_items, depth + 1)
        return result
    raise ExpressionError(source, f"result of type {type(value).__name__} is not supported")
