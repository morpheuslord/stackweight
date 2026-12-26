"""Numeric functions: abs, ceil, floor, log, max, min, parseint, pow, signum."""

from __future__ import annotations

import math
import string
from fractions import Fraction

from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import EvalError, HclValue, to_number
from stackweight.parsers.terraform.precise import exact, number

_DIGITS = string.digits + string.ascii_lowercase + string.ascii_uppercase


@fn("abs")
def _abs(*args: HclValue) -> HclValue:
    arity("abs", args, 1)
    return number(abs(exact(to_number(args[0]))))


@fn("ceil")
def _ceil(*args: HclValue) -> HclValue:
    arity("ceil", args, 1)
    return math.ceil(exact(to_number(args[0])))


@fn("floor")
def _floor(*args: HclValue) -> HclValue:
    arity("floor", args, 1)
    return math.floor(exact(to_number(args[0])))


@fn("max")
def _max(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("max: needs at least one argument")
    return max((to_number(a) for a in args), key=exact)


@fn("min")
def _min(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("min: needs at least one argument")
    return min((to_number(a) for a in args), key=exact)


@fn("parseint")
def _parseint(*args: HclValue) -> HclValue:
    """Parse with Go's digit rules: bases above 36 treat upper case as separate digits."""
    arity("parseint", args, 2)
    text, base = args[0], to_number(args[1])
    if not isinstance(text, str) or not isinstance(base, int) or not 2 <= base <= 62:
        raise EvalError("parseint: needs a string and a base from 2 to 62")
    sign, digits = (-1, text[1:]) if text.startswith("-") else (1, text.removeprefix("+"))
    if base <= 36:
        digits = digits.lower()
    if not digits:
        raise EvalError(f"parseint: cannot parse {text!r} in base {base}")
    value = 0
    for char in digits:
        position = _DIGITS.find(char)
        if position < 0 or position >= base:
            raise EvalError(f"parseint: cannot parse {text!r} in base {base}")
        value = value * base + position
    return sign * value


@fn("pow")
def _pow(*args: HclValue) -> HclValue:
    arity("pow", args, 2)
    return _of_float(math.pow(to_number(args[0]), to_number(args[1])))


@fn("log")
def _log(*args: HclValue) -> HclValue:
    """The logarithm of a number to a base, with the small errors of Terraform's own."""
    arity("log", args, 2)
    base = math.log(to_number(args[1]))
    if base == 0:
        raise EvalError("log: the base must not be 1")
    return _of_float(math.log(to_number(args[0])) / base)


def _of_float(value: float) -> int | float:
    if not math.isfinite(value):
        raise EvalError("the result is too large")
    return number(Fraction(value))


@fn("signum")
def _signum(*args: HclValue) -> HclValue:
    arity("signum", args, 1)
    number = to_number(args[0])
    return (number > 0) - (number < 0)


FUNCTIONS: list[HclFunction] = [_abs, _ceil, _floor, _log, _max, _min, _parseint, _pow, _signum]
