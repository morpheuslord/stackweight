"""String functions."""

from __future__ import annotations

from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import HclValue, to_string


@fn("upper")
def _upper(*args: HclValue) -> HclValue:
    arity("upper", args, 1)
    return to_string(args[0]).upper()


FUNCTIONS: list[HclFunction] = [_upper]
