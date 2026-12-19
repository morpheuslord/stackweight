"""Adapter for the CEL evaluator library, ``cel-expr-python`` (the CEL C++ runtime).

This is the only module that imports the library, so a different implementation can be
swapped in here (ADR-0002).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

import cel_expr_python.cel as cel

from stackweight.expr.errors import ExpressionError

_STATUS_PREFIX: Final = re.compile(r"^(?:[A-Z_]+: )?(?:ERROR: <input>:\d+:\d+: )?")
_STATUS_SUFFIX: Final = re.compile(r"\s*\[[A-Z_]+\]$")
# The C++ runtime stops a single evaluation after 9,999 macro iterations in total.
_ITERATION_BUDGET: Final = "Iteration budget exceeded"


def _clean(message: str) -> str:
    """Keep the first line of a library message, without status codes and source echoes."""
    if _ITERATION_BUDGET in message:
        return "evaluation stopped after the evaluator's limit of 9,999 loop iterations"
    first = message.strip().splitlines()[0] if message.strip() else "evaluation failed"
    return _STATUS_SUFFIX.sub("", _STATUS_PREFIX.sub("", first))


class CelProgram:
    """A compiled CEL program.

    Args:
        source: The source as written, used in error messages.
        text: The source to compile, after the wrapper's rewrites.
        variables: The activation names the program reads, declared with dynamic type.

    Raises:
        ExpressionError: When the library's parser or type checker rejects the program.
    """

    __slots__ = ("_program", "_source")

    def __init__(self, source: str, text: str, variables: Iterable[str]) -> None:
        """Compile ``text`` with ``variables`` declared."""
        self._source = source
        env = cel.NewEnv(variables=dict.fromkeys(variables, cel.Type.DYN))
        try:
            self._program = env.compile(text)
        except RuntimeError as err:
            raise ExpressionError(source, _clean(str(err))) from None

    def run(self, data: Mapping[str, object]) -> object:
        """Evaluate against ``data`` and return the result as plain Python values.

        Raises:
            ExpressionError: When evaluation fails.
        """
        try:
            value = self._program.eval(data=data)
        except RuntimeError as err:
            raise ExpressionError(self._source, _clean(str(err))) from None
        if value.type() == cel.Type.ERROR:
            raise ExpressionError(self._source, _clean(str(value.value())))
        result: object = value.plain_value()
        return result
