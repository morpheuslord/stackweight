"""Type conversion functions: tobool, tolist, tomap, tonumber, toset, tostring, type.

Converting a mixed list or map follows Terraform's unification for primitives: when strings,
numbers and bools are mixed, every element becomes a string. ``type`` returns the type name
as a string (``"string"``, ``"number"``, ``"bool"``, ``"tuple"``, ``"set"``, ``"object"``,
``"null"``); Terraform's own ``type`` prints a type expression and exists for the console only.
"""

from __future__ import annotations

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.fn_collection import as_list, as_map, set_of
from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    to_bool,
    to_number,
    to_string,
    type_name,
)

_PRIMITIVES = frozenset({"string", "number", "bool"})


def _unify(name: str, values: list[HclValue]) -> list[HclValue]:
    kinds = {type_name(v) for v in values if v is not None and not isinstance(v, Unknown)}
    if len(kinds) <= 1:
        return values
    if kinds <= _PRIMITIVES:
        return [v if v is None or isinstance(v, Unknown) else to_string(v) for v in values]
    raise EvalError(f"{name}: elements must all have the same type")


@fn("tobool")
def _tobool(*args: HclValue) -> HclValue:
    arity("tobool", args, 1)
    return None if args[0] is None else to_bool(args[0])


@fn("tonumber")
def _tonumber(*args: HclValue) -> HclValue:
    arity("tonumber", args, 1)
    return None if args[0] is None else to_number(args[0])


@fn("tostring")
def _tostring(*args: HclValue) -> HclValue:
    arity("tostring", args, 1)
    return None if args[0] is None else to_string(args[0])


@fn("tolist", accepts_inside=True)
def _tolist(*args: HclValue) -> HclValue:
    arity("tolist", args, 1)
    return list(_unify("tolist", as_list("tolist", args[0])))


@fn("toset")
def _toset(*args: HclValue) -> HclValue:
    arity("toset", args, 1)
    return set_of(_unify("toset", as_list("toset", args[0])))


@fn("tomap", accepts_inside=True)
def _tomap(*args: HclValue) -> HclValue:
    arity("tomap", args, 1)
    table = as_map("tomap", args[0])
    keys = list(table)
    return dict(zip(keys, _unify("tomap", [table[k] for k in keys]), strict=True))


@fn("type")
def _type(*args: HclValue) -> HclValue:
    arity("type", args, 1)
    return type_name(args[0])


FUNCTIONS: list[HclFunction] = [_tobool, _tonumber, _tostring, _tolist, _toset, _tomap, _type]
