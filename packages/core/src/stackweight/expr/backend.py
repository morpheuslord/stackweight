"""Adapter for the CEL evaluator library, ``cel-expr-python`` (the CEL C++ runtime).

This is the only module that imports the library, so a different implementation can be
swapped in here (ADR-0002).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from cel_expr_python import cel

from stackweight.expr.errors import ExpressionError

_STATUS_PREFIX: Final = re.compile(r"^(?:[A-Z_]+: )?(?:ERROR: <input>:\d+:\d+: )?")
_STATUS_SUFFIX: Final = re.compile(r"\s*\[[A-Z_]+\]$")
# The C++ runtime stops a single evaluation after 9,999 macro iterations in total.
_ITERATION_BUDGET: Final = "Iteration budget exceeded"


MAX_TEXT: Final = 10_000
"""Longest text :func:`_replace` returns, so nested calls cannot grow one without end."""
MAX_SEARCHED: Final = 500
"""Longest start of a text :func:`_capture` searches."""


def _replace(text: str, old: str, new: str) -> str:
    """``text`` with every ``old`` replaced by ``new``; an empty ``old`` changes nothing."""
    if not old:
        return text
    if len(text) + text.count(old) * len(new) > MAX_TEXT:
        msg = f"replace() result is longer than {MAX_TEXT} characters"
        raise ValueError(msg)
    return text.replace(old, new)


def _part(text: str, separator: str, index: int) -> str:
    """One piece of ``text`` cut at ``separator``, counted from 0, or from the end when negative."""
    pieces = text.split(separator) if separator else [text]
    if not -len(pieces) <= index < len(pieces):
        msg = f"{text!r} has no part {index}"
        raise ValueError(msg)
    return pieces[index]


def _capture(text: str, pattern: str) -> str:
    """The first group of the first match of ``pattern``, or an empty text without a match.

    Patterns come from catalog files, never from an uploaded stack; the text may, so only its
    first characters are searched.
    """
    found = re.search(pattern, text[:MAX_SEARCHED])
    return (found.group(1) or "") if found else ""


def _total(numbers: Sequence[object]) -> float:
    """The sum of a list of numbers; 0 for an empty list."""
    summed = 0.0
    for number in numbers:
        if isinstance(number, bool) or not isinstance(number, int | float):
            msg = f"total() adds numbers, got {number!r}"
            raise TypeError(msg)
        summed += number
    return summed


_LISTS: Final = cel.CelExtension(
    "stackweight_lists",
    [
        cel.FunctionDecl(
            "total",
            [
                cel.Overload(
                    "list_total",
                    cel.Type.DOUBLE,
                    [cel.Type.LIST],
                    True,
                    _total,
                )
            ],
        )
    ],
)
"""The sum of a list, for charges that add up what several blocks of a resource ask for."""
_LIST_CALL: Final = re.compile(r"\.total\(")

_STRINGS: Final = cel.CelExtension(
    "stackweight_strings",
    [
        cel.FunctionDecl(
            "replace",
            [
                cel.Overload(
                    "string_replace_string_string",
                    cel.Type.STRING,
                    [cel.Type.STRING, cel.Type.STRING, cel.Type.STRING],
                    True,
                    _replace,
                )
            ],
        ),
        cel.FunctionDecl(
            "part",
            [
                cel.Overload(
                    "string_part_string_int",
                    cel.Type.STRING,
                    [cel.Type.STRING, cel.Type.STRING, cel.Type.INT],
                    True,
                    _part,
                )
            ],
        ),
        cel.FunctionDecl(
            "capture",
            [
                cel.Overload(
                    "string_capture_string",
                    cel.Type.STRING,
                    [cel.Type.STRING, cel.Type.STRING],
                    True,
                    _capture,
                )
            ],
        ),
    ],
)
"""String functions CEL's standard library lacks, for the names price lists use."""
_STRING_CALL: Final = re.compile(r"\.(?:replace|part|capture)\(")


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
        extensions = [_STRINGS] if _STRING_CALL.search(text) else []
        if _LIST_CALL.search(text):
            extensions.append(_LISTS)
        env = cel.NewEnv(variables=dict.fromkeys(variables, cel.Type.DYN), extensions=extensions)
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
