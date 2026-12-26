"""Collection functions.

Sets are ``HclSet``, a list whose elements have no index. Terraform orders sets of strings
lexically and sets of numbers numerically, so set results here are sorted the same way; other
sets keep first-seen order.
Functions that only rearrange their arguments accept collections with unknowns inside: the
rest of the result, its length and its keys are known.
"""

from __future__ import annotations

import itertools
import json
import math
from fractions import Fraction

from stackweight.models.values import Unknown, first_unknown
from stackweight.parsers.terraform.fn_string import graphemes
from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import (
    ComputedObject,
    EvalError,
    HclSet,
    HclValue,
    equal,
    find_unknown,
    to_bool,
    to_json_value,
    to_number,
    to_string,
    type_name,
)
from stackweight.parsers.terraform.precise import exact, number

MAX_RANGE_ELEMENTS = 1024
MAX_PRODUCT_ELEMENTS = 100_000
_ONE_TEXT = (".id}", ".arn}", ".name}")


def as_list(name: str, value: HclValue) -> list[HclValue]:
    """Return ``value`` when it is a list.

    Raises:
        EvalError: otherwise.
    """
    if not isinstance(value, list):
        raise EvalError(f"{name}: expected a list, got {type_name(value)}")
    return value


def as_map(name: str, value: HclValue) -> dict[str, HclValue]:
    """Return ``value`` when it is a map or object.

    Raises:
        EvalError: otherwise.
    """
    if not isinstance(value, dict):
        raise EvalError(f"{name}: expected a map, got {type_name(value)}")
    return value


def _int(name: str, value: HclValue) -> int:
    number = to_number(value)
    if not isinstance(number, int):
        raise EvalError(f"{name}: {number} is not a whole number")
    return number


def set_of(items: list[HclValue]) -> HclSet:
    """Deduplicate ``items`` and order them as Terraform orders a set."""
    seen: dict[str, HclValue] = {}
    for item in items:
        seen.setdefault(json.dumps(to_json_value(item), sort_keys=True), item)
    values = list(seen.values())
    if all(isinstance(v, str) for v in values):
        return HclSet(sorted(values, key=str))
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
        return HclSet(sorted(values, key=to_number))
    return HclSet(values)


def _decided(name: str, value: HclValue, *, decides: bool) -> bool | Unknown:
    """Return ``decides`` when any element is that, whatever the unknown ones turn out to be."""
    items = as_list(name, value)
    if any(to_bool(v) is decides for v in items if not isinstance(v, Unknown)):
        return decides
    return first_unknown(*items) or (not decides)


@fn("alltrue", accepts_inside=True)
def _alltrue(*args: HclValue) -> HclValue:
    arity("alltrue", args, 1)
    return _decided("alltrue", args[0], decides=False)


@fn("anytrue", accepts_inside=True)
def _anytrue(*args: HclValue) -> HclValue:
    arity("anytrue", args, 1)
    return _decided("anytrue", args[0], decides=True)


@fn("chunklist", accepts_inside=True)
def _chunklist(*args: HclValue) -> HclValue:
    arity("chunklist", args, 2)
    items, size = as_list("chunklist", args[0]), _int("chunklist", args[1])
    if size < 0:
        raise EvalError("chunklist: size must not be negative")
    if size == 0:
        return [list(items)]
    return [items[i : i + size] for i in range(0, len(items), size)]


@fn("coalesce", accepts_unknown=True)
def _coalesce(*args: HclValue) -> HclValue:
    for value in args:
        if isinstance(value, Unknown):
            return value
        if value is not None and value != "":
            # One type for all of them: a number beside a text becomes a text.
            text = isinstance(value, bool | int | float) and any(isinstance(v, str) for v in args)
            return to_string(value) if text else value
    raise EvalError("coalesce: no non-null, non-empty-string arguments")


@fn("coalescelist", accepts_inside=True)
def _coalescelist(*args: HclValue) -> HclValue:
    for value in args:
        if as_list("coalescelist", value):
            return value
    raise EvalError("coalescelist: no non-empty lists")


@fn("compact")
def _compact(*args: HclValue) -> HclValue:
    arity("compact", args, 1)
    return [v for v in as_list("compact", args[0]) if v is not None and v != ""]


@fn("concat", accepts_inside=True)
def _concat(*args: HclValue) -> HclValue:
    return [item for value in args for item in as_list("concat", value)]


@fn("contains", accepts_inside=True)
def _contains(*args: HclValue) -> HclValue:
    arity("contains", args, 2)
    items, wanted = as_list("contains", args[0]), args[1]
    unknown = find_unknown(wanted)
    if unknown is not None:
        return unknown
    known = [item for item in items if find_unknown(item) is None]
    if any(equal(item, wanted) for item in known):
        return True
    return find_unknown(items) or False


@fn("distinct")
def _distinct(*args: HclValue) -> HclValue:
    arity("distinct", args, 1)
    out: list[HclValue] = []
    for item in as_list("distinct", args[0]):
        if not any(equal(item, seen) for seen in out):
            out.append(item)
    return out


@fn("element", accepts_inside=True)
def _element(*args: HclValue) -> HclValue:
    arity("element", args, 2)
    items, index = as_list("element", args[0]), _int("element", args[1])
    if not items:
        raise EvalError("element: cannot use element on an empty list")
    return items[index % len(items)]


def _flatten(items: list[HclValue]) -> list[HclValue]:
    out: list[HclValue] = []
    for item in items:
        out.extend(_flatten(item) if isinstance(item, list) else [item])
    return out


def _may_be_list(value: HclValue) -> bool:
    """Whether an unknown may stand for a list; ids, ARNs and names are always one text."""
    return isinstance(value, Unknown) and not (value.text or "").endswith(_ONE_TEXT)


@fn("flatten", accepts_inside=True)
def _flatten_fn(*args: HclValue) -> HclValue:
    arity("flatten", args, 1)
    items = _flatten(as_list("flatten", args[0]))
    # How many elements an unknown list adds is not known, so neither is what comes after it.
    return first_unknown(*(v for v in items if _may_be_list(v))) or items


@fn("index")
def _index(*args: HclValue) -> HclValue:
    arity("index", args, 2)
    for position, item in enumerate(as_list("index", args[0])):
        if equal(item, args[1]):
            return position
    raise EvalError("index: item not found")


@fn("keys", accepts_inside=True)
def _keys(*args: HclValue) -> HclValue:
    arity("keys", args, 1)
    return list(sorted(as_map("keys", args[0])))


@fn("length", accepts_inside=True)
def _length(*args: HclValue) -> HclValue:
    arity("length", args, 1)
    value = args[0]
    if isinstance(value, list | dict):
        return len(value)
    if isinstance(value, str):
        return len(graphemes(value))
    raise EvalError(f"length: cannot take the length of {type_name(value)}")


@fn("lookup", accepts_inside=True)
def _lookup(*args: HclValue) -> HclValue:
    arity("lookup", args, 2, 3)
    table, key = as_map("lookup", args[0]), to_string(args[1])
    if key in table:
        return table[key]
    if isinstance(table, ComputedObject):
        return table.missing(key)
    if len(args) == 3:
        return args[2]
    raise EvalError(f"lookup: key not found: {key}")


@fn("matchkeys", accepts_inside=True)
def _matchkeys(*args: HclValue) -> HclValue:
    arity("matchkeys", args, 3)
    values, keys = as_list("matchkeys", args[0]), as_list("matchkeys", args[1])
    wanted = as_list("matchkeys", args[2])
    unknown = find_unknown(args[1]) or find_unknown(args[2])
    if unknown is not None:
        return unknown
    if len(values) != len(keys):
        raise EvalError("matchkeys: values and keys must have the same length")
    return [v for v, k in zip(values, keys, strict=True) if any(equal(k, w) for w in wanted)]


@fn("merge", accepts_inside=True)
def _merge(*args: HclValue) -> HclValue:
    out: dict[str, HclValue] = {}
    for value in args:
        if value is not None:
            out.update(as_map("merge", value))
    computed = [v for v in args if isinstance(v, ComputedObject)]
    if computed:  # the settings its provider fills in are still in the result
        return ComputedObject(out, computed[-1].address, computed[-1].missing_reason)
    return out


@fn("one", accepts_inside=True)
def _one(*args: HclValue) -> HclValue:
    arity("one", args, 1)
    items = as_list("one", args[0])
    if len(items) > 1:
        raise EvalError("one: must be a list with no more than one element")
    return items[0] if items else None


@fn("range")
def _range(*args: HclValue) -> HclValue:
    arity("range", args, 1, 3)
    numbers = [exact(to_number(a)) for a in args]
    start, stop = (Fraction(0), numbers[0]) if len(numbers) == 1 else (numbers[0], numbers[1])
    step = numbers[2] if len(numbers) == 3 else Fraction(1 if stop >= start else -1)
    if step == 0 or (step > 0 and stop < start) or (step < 0 and stop > start):
        raise EvalError("range: step must move from start towards the limit")
    out: list[HclValue] = []
    current = start
    while (current < stop) if step > 0 else (current > stop):
        if len(out) >= MAX_RANGE_ELEMENTS:
            raise EvalError(f"range: more than {MAX_RANGE_ELEMENTS} elements")
        out.append(number(current))
        current = exact(number(current + step))
    return out


@fn("reverse", accepts_inside=True)
def _reverse(*args: HclValue) -> HclValue:
    arity("reverse", args, 1)
    return list(reversed(as_list("reverse", args[0])))


@fn("setintersection")
def _setintersection(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("setintersection: needs at least one set")
    first, rest = as_list("setintersection", args[0]), [as_list("s", a) for a in args[1:]]
    return set_of([v for v in first if all(any(equal(v, o) for o in other) for other in rest)])


@fn("setproduct", accepts_inside=True)
def _setproduct(*args: HclValue) -> HclValue:
    if len(args) < 2:
        raise EvalError("setproduct: needs at least two sets")
    lists = [as_list("setproduct", a) for a in args]
    if math.prod(len(items) for items in lists) > MAX_PRODUCT_ELEMENTS:
        raise EvalError(f"setproduct: more than {MAX_PRODUCT_ELEMENTS} combinations")
    combos: list[HclValue] = [list(combo) for combo in itertools.product(*lists)]
    return HclSet(combos) if all(isinstance(items, HclSet) for items in lists) else combos


@fn("setsubtract")
def _setsubtract(*args: HclValue) -> HclValue:
    arity("setsubtract", args, 2)
    other = as_list("setsubtract", args[1])
    return set_of([v for v in as_list("s", args[0]) if not any(equal(v, o) for o in other)])


@fn("setunion")
def _setunion(*args: HclValue) -> HclValue:
    return set_of([v for a in args for v in as_list("setunion", a)])


@fn("slice", accepts_inside=True)
def _slice(*args: HclValue) -> HclValue:
    arity("slice", args, 3)
    items = as_list("slice", args[0])
    start, end = _int("slice", args[1]), _int("slice", args[2])
    if not 0 <= start <= end <= len(items):
        raise EvalError("slice: index out of range")
    return items[start:end]


@fn("sort")
def _sort(*args: HclValue) -> HclValue:
    arity("sort", args, 1)
    ordered: list[HclValue] = [*sorted(to_string(v) for v in as_list("sort", args[0]))]
    return ordered


@fn("sum")
def _sum(*args: HclValue) -> HclValue:
    arity("sum", args, 1)
    items = as_list("sum", args[0])
    if not items:
        raise EvalError("sum: cannot sum an empty list")
    total = to_number(items[0])
    for item in items[1:]:
        total = number(exact(total) + exact(to_number(item)))
    return total


@fn("transpose")
def _transpose(*args: HclValue) -> HclValue:
    arity("transpose", args, 1)
    out: dict[str, list[HclValue]] = {}
    for key in sorted(table := as_map("transpose", args[0])):
        for item in as_list("transpose", table[key]):
            out.setdefault(to_string(item), []).append(key)
    return {k: out[k] for k in sorted(out)}


@fn("values", accepts_inside=True)
def _values(*args: HclValue) -> HclValue:
    arity("values", args, 1)
    table = as_map("values", args[0])
    return [table[k] for k in sorted(table)]


@fn("zipmap", accepts_inside=True)
def _zipmap(*args: HclValue) -> HclValue:
    arity("zipmap", args, 2)
    keys, values = as_list("zipmap", args[0]), as_list("zipmap", args[1])
    unknown = first_unknown(*keys)
    if unknown is not None:
        return unknown
    if len(keys) != len(values):
        raise EvalError("zipmap: keys and values must have the same length")
    return {to_string(k): v for k, v in zip(keys, values, strict=True)}


FUNCTIONS: list[HclFunction] = [
    _alltrue,
    _anytrue,
    _chunklist,
    _coalesce,
    _coalescelist,
    _compact,
    _concat,
    _contains,
    _distinct,
    _element,
    _flatten_fn,
    _index,
    _keys,
    _length,
    _lookup,
    _matchkeys,
    _merge,
    _one,
    _range,
    _reverse,
    _setintersection,
    _setproduct,
    _setsubtract,
    _setunion,
    _slice,
    _sort,
    _sum,
    _transpose,
    _values,
    _zipmap,
]
