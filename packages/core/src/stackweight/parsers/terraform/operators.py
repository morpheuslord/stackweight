"""Arithmetic, comparison and logical operators with Terraform's conversion rules."""

from __future__ import annotations

import math

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    equal,
    find_unknown,
    normalise_number,
    to_bool,
    to_number,
)


def unary(op: str, value: HclValue) -> HclValue:
    """Apply ``!`` or ``-``."""
    if isinstance(value, Unknown):
        return value
    if op == "!":
        return not to_bool(value)
    return normalise_number(-to_number(value))


def binary(op: str, left: HclValue, right: HclValue) -> HclValue:
    """Apply an arithmetic, comparison or equality operator.

    Any unknown operand makes the result unknown. ``&&`` and ``||`` are handled by
    :func:`logical` because they may skip their right operand.

    Raises:
        EvalError: for operands of the wrong type, division by zero and numbers that are too
            large.
    """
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
            return a < b
        case ">":
            return a > b
        case "<=":
            return a <= b
        case ">=":
            return a >= b
    try:
        return _calculate(op, a, b)
    except (OverflowError, ValueError) as exc:
        raise EvalError("the numbers are too large to calculate with") from exc


def _calculate(op: str, a: int | float, b: int | float) -> int | float:
    match op:
        case "+":
            return normalise_number(a + b)
        case "-":
            return normalise_number(a - b)
        case "*":
            return normalise_number(a * b)
    if b == 0:
        raise EvalError("division by zero")
    if op == "/":
        return _divide(a, b)
    return _modulo(a, b)


def _divide(a: int | float, b: int | float) -> int | float:
    if isinstance(a, int) and isinstance(b, int) and a % b == 0:
        return a // b
    return normalise_number(a / b)


def _modulo(a: int | float, b: int | float) -> int | float:
    """Remainder with the sign of the dividend, as Terraform (Go) computes it."""
    if isinstance(a, int) and isinstance(b, int):
        quotient = abs(a) // abs(b)
        if (a < 0) != (b < 0):
            quotient = -quotient
        return a - b * quotient
    return normalise_number(math.fmod(a, b))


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
