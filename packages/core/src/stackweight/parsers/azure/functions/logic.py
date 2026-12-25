"""Comparison and logical functions."""

from __future__ import annotations

from typing import Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError, has_token
from stackweight.parsers.azure.evaluator import Evaluator, type_name
from stackweight.parsers.azure.functions.base import Registry, reject

FUNCTIONS: Final = Registry()


@FUNCTIONS.add("equals", 2, blanks="any")
def _equals(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    return _same(ev, args[0], args[1])


@FUNCTIONS.add("notEquals", 2, blanks="any")
def _not_equals(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    return _negate(_same(ev, args[0], args[1]))


@FUNCTIONS.add("equalsIgnoreCase", 2, blanks="any")
def _equals_fold(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    return _same(ev, *(a.lower() if isinstance(a, str) else a for a in args))


@FUNCTIONS.add("notEqualsIgnoreCase", 2, blanks="any")
def _not_equals_fold(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    return _negate(_equals_fold(ev, args))


def _negate(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, Blank):
        return Blank(f"not({value.key})", value.text, value.reasons, value.params, value.refs)
    return not value


def _same(ev: Evaluator, left: Any, right: Any) -> Any:  # noqa: ANN401
    """Compare two values; text with a blank is only decided when its known ends differ."""
    if _strict(left) == _strict(right):
        return True
    found = ev.blanks.find([left, right])
    if not found:
        return False
    if isinstance(left, str) and isinstance(right, str) and _ends_differ(ev, left, right):
        return False
    return ev.unknown("equals", [left, right], found)


def _strict(value: Any) -> Any:  # noqa: ANN401
    """Tell ``true`` from ``1``, which Python calls equal."""
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, list):
        return [_strict(v) for v in value]
    if isinstance(value, dict):
        return {k: _strict(v) for k, v in value.items()}
    return value


def _ends_differ(ev: Evaluator, left: str, right: str) -> bool:
    if has_token(left) and has_token(right):
        first, second = ev.blanks.prefix(left), ev.blanks.prefix(right)
        size = min(len(first), len(second))
        return first[:size] != second[:size]
    known, partial = (left, right) if has_token(right) else (right, left)
    start, end = ev.blanks.prefix(partial), ev.blanks.suffix(partial)
    return not (known.startswith(start) and known.endswith(end)) or len(known) < len(start + end)


def _ordered(name: str, args: list[Any]) -> int:
    left, right = args
    numbers = all(isinstance(a, int | float) and not isinstance(a, bool) for a in args)
    if not numbers and not (isinstance(left, str) and isinstance(right, str)):
        raise EvalError(f"{name} cannot compare {type_name(left)} with {type_name(right)}")
    return int(left > right) - int(left < right)


@FUNCTIONS.add("less", 2)
def _less(_ev: Evaluator, args: list[Any]) -> bool:
    return _ordered("less", args) < 0


@FUNCTIONS.add("lessOrEquals", 2)
def _less_or_equals(_ev: Evaluator, args: list[Any]) -> bool:
    return _ordered("lessOrEquals", args) <= 0


@FUNCTIONS.add("greater", 2)
def _greater(_ev: Evaluator, args: list[Any]) -> bool:
    return _ordered("greater", args) > 0


@FUNCTIONS.add("greaterOrEquals", 2)
def _greater_or_equals(_ev: Evaluator, args: list[Any]) -> bool:
    return _ordered("greaterOrEquals", args) >= 0


@FUNCTIONS.add("not", 1)
def _not(_ev: Evaluator, args: list[Any]) -> bool:
    if not isinstance(args[0], bool):
        reject("not", args[0], "true or false")
    return not args[0]


@FUNCTIONS.add("true", 0)
def _true(_ev: Evaluator, _args: list[Any]) -> bool:
    return True


@FUNCTIONS.add("false", 0)
def _false(_ev: Evaluator, _args: list[Any]) -> bool:
    return False


@FUNCTIONS.add("null", 0)
def _null(_ev: Evaluator, _args: list[Any]) -> None:
    return None


@FUNCTIONS.add("bool", 1)
def _bool(_ev: Evaluator, args: list[Any]) -> bool:
    match args[0]:
        case bool() as flag:
            return flag
        case int() as amount:
            return amount != 0
        case str() as text if text.strip().lower() in ("true", "1"):
            return True
        case str() as text if text.strip().lower() in ("false", "0"):
            return False
        case other:
            reject("bool", other, "true, false, 1 or 0")


@FUNCTIONS.add("fail", 1, blanks="any")
def _fail(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    raise EvalError(f"the template stops here: {ev.blanks.show(str(args[0]))}")
