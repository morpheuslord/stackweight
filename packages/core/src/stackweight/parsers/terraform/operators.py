"""Arithmetic, comparison and logical operators with Terraform's conversion rules."""

from __future__ import annotations

import math
from collections.abc import Callable
from fractions import Fraction

from stackweight.models.values import Unknown, first_unknown
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    equal,
    find_unknown,
    to_bool,
    to_number,
)

from stackweight.parsers.terraform.precise import exact, number


def unary(op: str, value: HclValue) -> HclValue:
    """Apply ``!`` or ``-``."""
    if isinstance(value, Unknown):
        return value
    if op == "!":
        return not to_bool(value)
    given = to_number(value)
    return -given if isinstance(given, int) else _count(lambda x, y: x * y, given, -1)


def binary(op: str, left: HclValue, right: HclValue) -> HclValue:
    """Apply an arithmetic, comparison or equality operator.

    Any unknown operand makes the result unknown. ``&&`` and ``||`` are handled by
    :func:`logical` because they may skip their right operand.

    Raises:
        EvalError: for operands of the wrong type or division by zero.
    """
    if op in ("==", "!=") and (left is None) != (right is None):
        # A collection is not null, whatever is unknown inside it.
        found = first_unknown(left, right)
        return found if found is not None else op == "!="
    unknown = find_unknown([left, right])
    if unknown is not None:
        return unknown
    if op == "==":
        return equal(left, right)
    if op == "!=":
        return not equal(left, right)
    a, b = to_number(left), to_number(right)
    match op:
        case "<":
            return _order(a, b) < 0
        case ">":
            return _order(a, b) > 0
        case "<=":
            return _order(a, b) <= 0
        case ">=":
            return _order(a, b) >= 0
        case "+":
            return _count(lambda x, y: x + y, a, b)
        case "-":
            return _count(lambda x, y: x - y, a, b)
        case "*":
            return _count(lambda x, y: x * y, a, b)
    if b == 0:
        raise EvalError("division by zero")
    if op == "/":
        return _divide(a, b)
    return _modulo(a, b)


def _count(
    step: Callable[[Fraction, Fraction], Fraction], a: int | float, b: int | float
) -> int | float:
    try:
        return number(step(exact(a), exact(b)))
    except (ValueError, OverflowError) as exc:
        raise EvalError(f"cannot count with {a} and {b}: {exc}") from exc


def _order(a: int | float, b: int | float) -> int:
    """Return -1, 0 or 1: whether ``a`` is less than, equal to or more than ``b``."""
    if isinstance(a, int) and isinstance(b, int):
        return (a > b) - (a < b)
    try:
        x, y = exact(a), exact(b)
    except ValueError as exc:
        raise EvalError(f"cannot compare {a} and {b}: {exc}") from exc
    return (x > y) - (x < y)


def _divide(a: int | float, b: int | float) -> int | float:
    if isinstance(a, int) and isinstance(b, int) and a % b == 0:
        return a // b
    return _count(lambda x, y: x / y, a, b)


def _modulo(a: int | float, b: int | float) -> int | float:
    """Remainder with the sign of the dividend, as Terraform (Go) computes it."""
    if isinstance(a, int) and isinstance(b, int):
        quotient = abs(a) // abs(b)
        if (a < 0) != (b < 0):
            quotient = -quotient
        return a - b * quotient
    whole = math.trunc(exact(_divide(a, b)))
    return _count(lambda x, y: x - y, a, _count(lambda x, y: x * y, b, whole))


def logical_known(op: str, value: HclValue) -> bool | None:
    """Return the result ``op`` has whatever its other operand is, or ``None``.

    ``false && x`` is false and ``true || x`` is true even when ``x`` is unknown.
    """
    if isinstance(value, Unknown):
        return None
    flag = to_bool(value)
    if op == "&&" and not flag:
        return False
    if op == "||" and flag:
        return True
    return None


def logical(op: str, left: HclValue, right: HclValue) -> HclValue:
    """Combine two operands of ``&&`` or ``||`` after short-circuiting was ruled out."""
    shortcut = logical_known(op, right)
    if shortcut is not None:
        return shortcut
    unknown = find_unknown([left, right])
    if unknown is not None:
        return unknown
    if op == "&&":
        return to_bool(left) and to_bool(right)
    return to_bool(left) or to_bool(right)
