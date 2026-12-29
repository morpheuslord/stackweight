"""The expression interface and its CEL implementation.

Cost models, hidden-cost rules, expansion rules and load definitions are written in CEL
(Common Expression Language). Callers depend on :class:`Expression` and get instances from
:func:`compile_expression`; the evaluator library behind it is chosen in ADR-0002.

Evaluation rules:

- Numbers in the activation reach CEL as doubles, as CEL does for JSON values. Integer
  literals and integer functions (``size``, ``int``) stay integers, and an integer that meets a
  double or an activation value is converted with ``double()``. ``attrs.size_gb * 2`` works
  whether ``size_gb`` is ``100`` or ``100.0``; ``7 / 2`` is still ``3``.
- Before evaluating, every referenced path is read from the activation. If any value read
  there, or an item of a list inside it, is :class:`~stackweight.models.values.Unknown`, the
  merge of those unknowns is returned without evaluating.
- ``has()`` of a value known only after apply is true when nothing else reads the value: the
  id of a new resource is set, whatever it will be.
- A field further inside a value can be unknown (a block whose ARN is known only after apply).
  When the expression names the field, the unknown is returned. Otherwise it is evaluated
  with the field left out and with a stand-in for it, and the result is used when the two
  agree: a count of the blocks does not depend on it, the number of fields in one does.
- Source length, nesting depth, estimated cost and list size are limited by
  :class:`~stackweight.expr.limits.ExprLimits`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Final, Protocol

from stackweight.expr.analysis import (
    CostModel,
    check_functions,
    presence_only,
    presence_only_fields,
    promote_numbers,
    references,
)
from stackweight.expr.backend import CelProgram
from stackweight.expr.errors import ExpressionError
from stackweight.expr.limits import DEFAULT_LIMITS, ExprLimits
from stackweight.expr.syntax import parse
from stackweight.expr.values import ActivationBuilder, Prepared, size_at, to_json
from stackweight.models.values import JSONValue, Unknown

_WORD: Final = re.compile(r"\b\w+\b(?!\s*\()")  # every name but those of functions
_STAND_IN: Final = "\x00unknown"
"""What an unknown field inside a value reads as in the second evaluation."""
_NUMBER: Final = re.compile(r"-?[0-9]{1,15}([.][0-9]{1,15})?")
_MAX_KEPT_ITEMS: Final = 32
_MAX_KEPT_RESULTS: Final = 256


class Expression(Protocol):
    """A compiled expression."""

    @property
    def source(self) -> str:
        """The source text."""
        ...

    @property
    def references(self) -> frozenset[str]:
        """The dotted field paths the expression reads, such as ``attrs.instance_type``."""
        ...

    def evaluate(self, activation: Mapping[str, Any]) -> JSONValue | Unknown:
        """Evaluate against ``activation``.

        Args:
            activation: Variables by name; values are JSON values or ``Unknown``.

        Returns:
            The result as plain Python JSON values, or the merge of the unknowns read.

        Raises:
            ExpressionError: When evaluation fails or passes a limit.
        """
        ...


class CelExpression:
    """An expression compiled for the CEL evaluator. Build with :func:`compile_expression`."""

    __slots__ = (
        "_activation",
        "_cost",
        "_limits",
        "_program",
        "_references",
        "_results",
        "_source",
        "_words",
    )

    def __init__(self, source: str, limits: ExprLimits) -> None:
        """Check, analyse and compile ``source``.

        Raises:
            ExpressionError: When the source is too long, too deeply nested, not valid CEL or
                calls a function outside the allowed set.
        """
        if len(source) > limits.max_source_chars:
            raise ExpressionError(
                source,
                f"expression has {len(source)} characters; the limit is {limits.max_source_chars}",
            )
        root = parse(source, limits.max_nesting)
        check_functions(source, root)
        self._source = source
        self._limits = limits
        self._results: dict[str, JSONValue] = {}
        self._words = frozenset(_WORD.findall(source))
        self._references = references(root)
        cost = CostModel(root)
        self._cost = cost if cost.iterates else None
        self._activation = ActivationBuilder(
            source, self._references, presence_only(root), presence_only_fields(root)
        )
        roots = {path.split(".", 1)[0] for path in self._references}
        self._program = CelProgram(source, promote_numbers(source, root), roots)

    @property
    def source(self) -> str:
        """The source text."""
        return self._source

    @property
    def references(self) -> frozenset[str]:
        """The dotted field paths the expression reads."""
        return self._references

    def evaluate(self, activation: Mapping[str, Any]) -> JSONValue | Unknown:
        """Evaluate against ``activation``; see :meth:`Expression.evaluate`."""
        prepared = self._activation.build(activation)
        if prepared.unknown is not None:
            return prepared.unknown
        if prepared.missing:
            names = ", ".join(sorted(set(prepared.missing)))
            raise ExpressionError(self._source, f"no value for variable(s): {names}")
        limits = self._limits
        if self._cost is not None:
            cost = self._cost.estimate(lambda path: size_at(activation, path), prepared.largest)
            if cost > limits.max_cost:
                raise ExpressionError(
                    self._source,
                    f"estimated cost {cost} is over the limit of {limits.max_cost}",
                )
        if prepared.largest > limits.max_list_size:
            raise ExpressionError(
                self._source,
                f"an input list or map has {prepared.largest} items; "
                f"the limit is {limits.max_list_size}",
            )
        if prepared.inner is None:
            try:
                return self._run(prepared)
            except ExpressionError as error:
                written_as_text = _numbers_in_text(prepared.data)
                if "o matching overload" not in str(error) or written_as_text is None:
                    raise
                return self._run(replace(prepared, data=written_as_text))
        if prepared.inner_keys & self._words:
            return prepared.inner
        try:
            without = self._run(prepared)
            stand_in = self._run(self._activation.build(activation, _STAND_IN))
        except ExpressionError:
            return prepared.inner
        return without if without == stand_in else prepared.inner

    def _run(self, prepared: Prepared) -> JSONValue:
        """Run the program, or return the result it gave for the same small inputs.

        A stack repeats itself: the instances of a group and the zones of a network ask each
        rule the same question. Only plain results are kept, as a list could be changed.
        """
        if prepared.largest > _MAX_KEPT_ITEMS:
            found = self._program.run(prepared.data)
            return to_json(self._source, found, self._limits.max_list_size)
        key = repr(prepared.data)
        if key in self._results:
            return self._results[key]
        found = self._program.run(prepared.data)
        result = to_json(self._source, found, self._limits.max_list_size)
        if not isinstance(result, list | dict):
            if len(self._results) >= _MAX_KEPT_RESULTS:
                self._results.clear()
            self._results[key] = result
        return result


def _numbers_in_text(data: dict[str, Any]) -> dict[str, Any] | None:
    """Return ``data`` with its texts that are numbers as numbers, or ``None`` without any.

    Code may write ``period = "300"``; the provider's tool reads it as a number. It is tried only
    when an expression could not work with the text, because a version such as ``1.30`` must stay
    one.
    """
    changed = False

    def read(value: Any) -> Any:  # noqa: ANN401
        nonlocal changed
        if isinstance(value, str) and _NUMBER.fullmatch(value):
            changed = True
            return float(value)
        if isinstance(value, dict):
            return {k: read(v) for k, v in value.items()}
        if isinstance(value, list):
            return [read(v) for v in value]
        return value

    out = read(data)
    return out if changed else None


def compile_expression(source: str, limits: ExprLimits = DEFAULT_LIMITS) -> Expression:
    """Compile a CEL expression.

    Args:
        source: The expression text.
        limits: Size and cost limits.

    Returns:
        The compiled expression.

    Raises:
        ExpressionError: When the source is rejected; see :class:`CelExpression`.
    """
    return CelExpression(source, limits)
