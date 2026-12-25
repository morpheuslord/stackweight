"""Numeric functions. ARM knows whole numbers of 64 bits; ``float`` gives the only others."""

from __future__ import annotations

from typing import Any, Final

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.evaluator import Evaluator
from stackweight.parsers.azure.functions.base import Registry, number, reject

FUNCTIONS: Final = Registry()
_LARGEST: Final = 2**63 - 1


def _fits(value: int) -> int:
    if not -_LARGEST - 1 <= value <= _LARGEST:
        raise EvalError("the result does not fit a 64-bit number")
    return value


@FUNCTIONS.add("add", 2)
def _add(_ev: Evaluator, args: list[Any]) -> int:
    return _fits(number("add", args[0]) + number("add", args[1]))


@FUNCTIONS.add("sub", 2)
def _sub(_ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if isinstance(args[1], float) and args[0] == 0:  # a negative number written with a dot
        return -args[1]
    return _fits(number("sub", args[0]) - number("sub", args[1]))


@FUNCTIONS.add("mul", 2)
def _mul(_ev: Evaluator, args: list[Any]) -> int:
    return _fits(number("mul", args[0]) * number("mul", args[1]))


@FUNCTIONS.add("div", 2)
def _div(_ev: Evaluator, args: list[Any]) -> int:
    top, bottom = number("div", args[0]), number("div", args[1])
    if bottom == 0:
        raise EvalError("div by zero")
    whole = abs(top) // abs(bottom)
    return whole if (top < 0) == (bottom < 0) else -whole


@FUNCTIONS.add("mod", 2)
def _mod(_ev: Evaluator, args: list[Any]) -> int:
    top, bottom = number("mod", args[0]), number("mod", args[1])
    if bottom == 0:
        raise EvalError("mod by zero")
    rest = abs(top) % abs(bottom)
    return -rest if top < 0 else rest


@FUNCTIONS.add("int", 1)
def _int(_ev: Evaluator, args: list[Any]) -> int:
    value = args[0]
    if isinstance(value, str):
        try:
            return _fits(int(value[:32].strip()))
        except ValueError:
            raise EvalError(f"int cannot read {value[:32]!r} as a number") from None
    if isinstance(value, float):
        return int(value)
    return number("int", value)


@FUNCTIONS.add("float", 1)
def _float(_ev: Evaluator, args: list[Any]) -> float:
    value = args[0]
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        reject("float", value, "a number")
    try:
        return float(value)
    except ValueError:
        raise EvalError("float cannot read the text as a number") from None


@FUNCTIONS.add("min", 1, None)
def _min(_ev: Evaluator, args: list[Any]) -> int:
    return min(_numbers("min", args))


@FUNCTIONS.add("max", 1, None)
def _max(_ev: Evaluator, args: list[Any]) -> int:
    return max(_numbers("max", args))


def _numbers(name: str, args: list[Any]) -> list[int]:
    values = args[0] if len(args) == 1 and isinstance(args[0], list) else args
    if not values:
        raise EvalError(f"{name} needs at least one number")
    return [number(name, v) for v in values]
