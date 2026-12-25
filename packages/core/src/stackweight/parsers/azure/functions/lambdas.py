"""Functions that take a lambda."""

from __future__ import annotations

import functools
from collections.abc import Mapping
from typing import Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError
from stackweight.parsers.azure.evaluator import Closure, Evaluator
from stackweight.parsers.azure.functions.base import Registry, reject

FUNCTIONS: Final = Registry()


def _parts(name: str, args: list[Any], at: int = 1) -> tuple[list[Any], Closure]:
    if not isinstance(args[0], list):
        reject(name, args[0], "a list")
    if not isinstance(args[at], Closure):
        reject(name, args[at], "a lambda")
    return args[0], args[at]


@FUNCTIONS.add("map", 2, blanks="inside")
def _map(_ev: Evaluator, args: list[Any]) -> list[Any]:
    items, apply = _parts("map", args)
    return [apply(item, position) for position, item in enumerate(items)]


@FUNCTIONS.add("filter", 2, blanks="inside")
def _filter(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    items, keep = _parts("filter", args)
    out = []
    for position, item in enumerate(items):
        flag = keep(item, position)
        if isinstance(flag, Blank):
            return ev.unknown("filter", [items, flag], [flag])
        if flag is True:
            out.append(item)
    return out


@FUNCTIONS.add("reduce", 3, blanks="any")
def _reduce(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if isinstance(args[0], Blank):
        return ev.unknown("reduce", args[:2], [args[0]])
    items, step = _parts("reduce", args, 2)
    current = args[1]
    for position, item in enumerate(items):
        current = step(current, item, position)
    return current


class _Undecided(Exception):
    """A comparison in ``sort`` that depends on an unknown value."""

    def __init__(self, blank: Blank) -> None:
        super().__init__()
        self.blank = blank


@FUNCTIONS.add("sort", 2, blanks="inside")
def _sort(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    items, before = _parts("sort", args)

    def compare(left: Any, right: Any) -> int:  # noqa: ANN401
        flags = before(left, right), before(right, left)
        for flag in flags:
            if isinstance(flag, Blank):
                raise _Undecided(flag)
        return int(flags[1] is True) - int(flags[0] is True)

    try:
        return sorted(items, key=functools.cmp_to_key(compare))
    except _Undecided as exc:
        return ev.unknown("sort", [items, exc.blank], [exc.blank])


@FUNCTIONS.add("toObject", 2, 3, blanks="inside")
def _to_object(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    items, name = _parts("toObject", args)
    value = _parts("toObject", args, 2)[1] if len(args) == 3 else None
    return {ev.text(name(i)): i if value is None else value(i) for i in items}


@FUNCTIONS.add("groupBy", 2, 3, blanks="inside")
def _group_by(ev: Evaluator, args: list[Any]) -> dict[str, list[Any]]:
    items, name = _parts("groupBy", args)
    value = _parts("groupBy", args, 2)[1] if len(args) == 3 else None
    out: dict[str, list[Any]] = {}
    for item in items:
        out.setdefault(ev.text(name(item)), []).append(item if value is None else value(item))
    return out


@FUNCTIONS.add("mapValues", 2, blanks="inside")
def _map_values(_ev: Evaluator, args: list[Any]) -> dict[str, Any]:
    if not isinstance(args[0], Mapping):
        reject("mapValues", args[0], "an object")
    if not isinstance(args[1], Closure):
        raise EvalError("mapValues needs a lambda")
    return {k: args[1](v) for k, v in args[0].items()}
