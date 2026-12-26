"""Attribute access, indexing and iteration over evaluated values."""

from __future__ import annotations

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.hclvalues import (
    ComputedObject,
    EvalError,
    HclSet,
    HclValue,
    to_number,
    to_string,
    type_name,
)


def iteration_pairs(collection: HclValue) -> list[tuple[HclValue, HclValue]] | Unknown:
    """Return (key, value) pairs for a for-expression, ``for_each`` or ``dynamic`` block.

    Lists give their index as key, sets the element itself; maps iterate in lexical key order,
    as Terraform does.

    Raises:
        EvalError: when the value cannot be iterated.
    """
    if isinstance(collection, Unknown):
        return collection
    if isinstance(collection, HclSet):
        return [(item, item) for item in collection]
    if isinstance(collection, list):
        return list(enumerate(collection))
    if isinstance(collection, dict):
        return [(k, collection[k]) for k in sorted(collection)]
    raise EvalError(f"cannot iterate over {type_name(collection)}")


def get_attr(value: HclValue, attr: str) -> HclValue:
    """Read ``value.attr``.

    Raises:
        EvalError: when the attribute does not exist.
    """
    if isinstance(value, Unknown):
        return value
    if isinstance(value, ComputedObject) and attr not in value:
        return value.missing(attr)
    if isinstance(value, dict):
        if attr in value:
            return value[attr]
        raise EvalError(f"unsupported attribute: {attr}")
    raise EvalError(f"unsupported attribute: {attr} on a {type_name(value)} value")


def index_value(value: HclValue, key: HclValue) -> HclValue:
    """Read ``value[key]``.

    Raises:
        EvalError: for a missing key, an index out of range or a wrong type.
    """
    if isinstance(value, Unknown):
        return value
    if isinstance(key, Unknown):
        return key
    if isinstance(value, HclSet):
        raise EvalError("the elements of a set have no index")
    if isinstance(value, list):
        position = to_number(key)
        if not isinstance(position, int) or not 0 <= position < len(value):
            raise EvalError(f"index out of range: {key}")
        return value[position]
    if isinstance(value, dict):
        name = to_string(key)
        if isinstance(value, ComputedObject) and name not in value:
            return value.missing(name)
        if name not in value:
            raise EvalError(f"key not found: {name}")
        return value[name]
    raise EvalError(f"cannot index a {type_name(value)} value")


def missing_reason(root: str, attr: str) -> str:
    """Reason for a ``var``, ``local`` or ``module`` name that has no value."""
    if root == "var":
        return f"variable has no value: {attr}"
    if root == "local":
        return f"local value has no value: {attr}"
    return f"module output not available: module.{attr}"
