"""Numeric functions."""

from __future__ import annotations

from stackweight.parsers.terraform.fnbase import HclFunction, fn
from stackweight.parsers.terraform.hclvalues import EvalError, HclValue, to_number


@fn("max")
def _max(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("max: needs at least one argument")
    return max(to_number(a) for a in args)


@fn("min")
def _min(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("min: needs at least one argument")
    return min(to_number(a) for a in args)


FUNCTIONS: list[HclFunction] = [_max, _min]
