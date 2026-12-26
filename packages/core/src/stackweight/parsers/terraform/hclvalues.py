"""Runtime values used while evaluating Terraform expressions, and conversions between them.

Values are plain Python data (``None``, ``bool``, ``int``, ``float``, ``str``, ``list``,
``dict``) that may contain :class:`~stackweight.models.values.Unknown` at any depth, plus
:class:`Assumed` for values the parser filled in itself (such as ``uuid()``).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from stackweight.errors import StackweightError
from stackweight.models.values import JSONValue, Unknown
from stackweight.parsers.terraform.precise import Precise, exact, read_number

type HclValue = (
    bool | int | float | str | list[HclValue] | dict[str, HclValue] | Unknown | Assumed | None
)


MAX_TEXT: Final = 16 * 1024 * 1024
"""Longest text an expression may build."""
MAX_VALUES: Final = 500_000
"""Most values a list or a map may hold, those in the lists and maps inside it included."""
CHARACTERS_PER_VALUE: Final = 64
"""How much text counts as one more value."""


class EvalError(StackweightError):
    """An expression failed in a way Terraform reports as an error.

    The evaluator turns it into an ``Unknown`` at the top level; ``try`` and ``can`` catch it.
    """


@dataclass(frozen=True, slots=True)
class Assumed:
    """A value Stackweight filled in itself, with the reason it is an assumption."""

    value: HclValue
    reason: str


class HclSet(list["HclValue"]):
    """A Terraform set: its elements in Terraform's order, each once.

    An element has no index. Where a loop asks for a key, it gets the element itself.
    """


class ComputedObject(dict[str, HclValue]):
    """A resource or data source instance whose missing attributes are computed later.

    Reading an attribute that is not set in configuration gives
    ``Unknown("known after apply: <address>.<name>")`` instead of an error.
    """

    def __init__(
        self,
        attrs: Mapping[str, HclValue],
        address: str,
        missing_reason: str | None = None,
        provenance: Mapping[str, object] | None = None,
    ) -> None:
        """Wrap ``attrs`` for the instance at ``address``.

        Args:
            attrs: attribute values set in configuration.
            address: the instance address, used in reasons.
            missing_reason: reason for unset attributes, where ``{name}`` is replaced by the
                attribute name; defaults to "known after apply".
            provenance: per attribute, what its value was computed from (a ``Provenance``),
                so reading the attribute elsewhere keeps its source.
        """
        super().__init__(attrs)
        self.address = address
        self.missing_reason = missing_reason
        self.provenance = dict(provenance or {})

    def missing(self, name: str) -> Unknown:
        """Return the unknown value for an attribute that is not set."""
        if self.missing_reason:
            reason = self.missing_reason.replace("{name}", name)
        else:
            reason = f"known after apply: {self.address}.{name}"
        return Unknown(frozenset({reason}), f"${{{self.address}.{name}}}")


def normalise_number(value: int | float) -> int | float:
    """Return ``value`` as an ``int`` when it is a whole number, as Terraform prints it."""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def to_number(value: HclValue) -> int | float:
    """Convert to a number the way Terraform does (strings are parsed).

    Raises:
        EvalError: when the value is not a number or a numeric string.
    """
    if isinstance(value, bool) or value is None:
        raise EvalError(f"cannot convert {type_name(value)} to number")
    if isinstance(value, int | float):
        return value
    if isinstance(value, str):
        try:
            return read_number(value)
        except ValueError:
            pass
    raise EvalError(f"cannot convert {type_name(value)} to number: {_short(value)}")


def to_bool(value: HclValue) -> bool:
    """Convert to a bool; accepts ``"true"`` and ``"false"`` strings.

    Raises:
        EvalError: for any other value.
    """
    if isinstance(value, bool):
        return value
    if value in ("true", "false"):
        return value == "true"
    raise EvalError(f"cannot convert {type_name(value)} to bool: {_short(value)}")


def to_string(value: HclValue) -> str:
    """Convert a primitive to its Terraform string form.

    Raises:
        EvalError: for null or collections.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return format_number(value)
    if value is None:
        raise EvalError("cannot use a null value in a string")
    raise EvalError(f"cannot convert {type_name(value)} to string")


def format_number(value: int | float) -> str:
    """Format a number as Terraform does: whole numbers without a decimal point."""
    value = normalise_number(value)
    if isinstance(value, int):
        return str(value)
    return repr(value)


def type_name(value: HclValue) -> str:
    """Return the Terraform type name of ``value``."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "set" if isinstance(value, HclSet) else "tuple"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def limited(value: HclValue) -> HclValue:
    """Return ``value``, or an unknown in its place when it holds too much to be worked with.

    Lists and maps are shared, not copied, so one that doubles with every local takes no room
    until something walks through all of it. Each is therefore looked at once here.
    """
    sizes: dict[int, int] = {}

    def size(item: HclValue) -> int:
        if isinstance(item, str):
            return 1 + len(item) // CHARACTERS_PER_VALUE
        if not isinstance(item, list | dict):
            return 1
        found = sizes.get(id(item))
        if found is None:
            children = item if isinstance(item, list) else item.values()
            found = sizes[id(item)] = 1 + sum(map(size, children))
        return found

    if isinstance(value, list | dict) and size(value) > MAX_VALUES:
        return Unknown.of(f"more than {MAX_VALUES} values in lists and maps")
    return value


def checked_text(size: int) -> None:
    """Refuse a text before it is built.

    Raises:
        EvalError: when it would have more than :data:`MAX_TEXT` characters.
    """
    if size > MAX_TEXT:
        raise EvalError(f"a text would be longer than {MAX_TEXT} characters")


def find_unknown(value: HclValue) -> Unknown | None:
    """Return the merge of every ``Unknown`` anywhere inside ``value``, or ``None``."""
    if isinstance(value, Unknown):
        return value
    found: Unknown | None = None
    children: list[HclValue] = []
    if isinstance(value, list):
        children = value
    elif isinstance(value, dict):
        children = list(value.values())
    for child in children:
        inner = find_unknown(child)
        if inner is not None:
            found = inner if found is None else found.merge(inner)
    return found


def to_json_value(value: HclValue) -> JSONValue:
    """Convert to plain JSON data and unwrap assumptions.

    An unknown becomes its text (``${aws_sqs_queue.jobs.arn}``) when it is a reference or a
    string built from references, and ``None`` otherwise.
    """
    if isinstance(value, Unknown):
        return value.text
    if isinstance(value, Assumed):
        return to_json_value(value.value)
    if isinstance(value, Precise):
        return float(value)
    if isinstance(value, list):
        return [to_json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: to_json_value(v) for k, v in value.items()}
    return value


def equal(left: HclValue, right: HclValue) -> bool:
    """Terraform equality: values of different types are never equal."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, int | float) and isinstance(right, int | float):
        if isinstance(left, int) and isinstance(right, int):
            return left == right
        if not (math.isfinite(left) and math.isfinite(right)):
            return left == right
        return exact(left) == exact(right)
    if type_name(left) != type_name(right) or isinstance(left, HclSet) != isinstance(right, HclSet):
        return False
    return left == right


def _short(value: HclValue) -> str:
    text = json.dumps(to_json_value(value), default=str)
    return text if len(text) <= 40 else text[:37] + "..."


def from_json_value(value: JSONValue) -> HclValue:
    """Copy plain JSON data into evaluator values."""
    if isinstance(value, list):
        return [from_json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: from_json_value(v) for k, v in value.items()}
    return value
