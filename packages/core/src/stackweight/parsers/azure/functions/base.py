"""Helpers for writing built-in functions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NoReturn

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.evaluator import Builtin, Function, type_name

__all__ = ["Registry", "number", "reject", "string"]


class Registry(list[Builtin]):
    """The functions of one module, added with a decorator."""

    def add(
        self,
        name: str,
        low: int,
        high: int | None = -1,
        *,
        blanks: str = "none",
        text: bool = False,
    ) -> Callable[[Function], Function]:
        """Register ``name`` with ``low`` to ``high`` arguments (``low`` alone means exactly).

        See :class:`~stackweight.parsers.azure.evaluator.Builtin` for ``blanks`` and ``text``.
        """
        most = low if high == -1 else high

        def wrap(function: Function) -> Function:
            self.append(Builtin(name, function, low, most, blanks, text))
            return function

        return wrap


def reject(function: str, value: object, wanted: str) -> NoReturn:
    """Raise the error for an argument of the wrong type."""
    raise EvalError(f"{function} needs {wanted}, not {type_name(value)}")


def string(function: str, value: Any) -> str:  # noqa: ANN401
    """Return a string argument.

    Raises:
        EvalError: When it is anything else.
    """
    if not isinstance(value, str):
        reject(function, value, "a string")
    return value


def number(function: str, value: Any) -> int:  # noqa: ANN401
    """Return a whole number argument.

    Raises:
        EvalError: When it is anything else.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        reject(function, value, "a whole number")
    return value
