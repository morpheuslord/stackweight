"""Validated ``Decimal`` amounts for prices and tier bounds.

Money is never a ``float``. These annotated types accept ``Decimal``, ``int`` and numeric
strings, and reject floats, booleans, ``NaN`` and infinities, so a float cannot slip into a
price through JSON or a careless caller.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated

from pydantic import BeforeValidator


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, float):
        msg = "money must be a Decimal, int or numeric string, not a float"
        raise ValueError(msg)
    if isinstance(value, bool):
        msg = "money must be a number, not a bool"
        raise ValueError(msg)
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int | str):
        try:
            number = Decimal(value)
        except InvalidOperation as exc:
            msg = f"not a number: {value!r}"
            raise ValueError(msg) from exc
    else:
        msg = f"not a number: {value!r}"
        raise ValueError(msg)
    if not number.is_finite():
        msg = f"amount must be finite, got {number}"
        raise ValueError(msg)
    return number


def _non_negative(value: object) -> Decimal:
    number = _to_decimal(value)
    if number < 0:
        msg = f"amount must not be negative, got {number}"
        raise ValueError(msg)
    return number


Amount = Annotated[Decimal, BeforeValidator(_to_decimal)]
"""A finite ``Decimal``; may be negative (adjustments)."""

NonNegativeAmount = Annotated[Decimal, BeforeValidator(_non_negative)]
"""A finite, non-negative ``Decimal`` (unit prices, tier bounds)."""
