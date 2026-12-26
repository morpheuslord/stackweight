"""Apply a variable's ``type`` constraint: conversions and ``optional()`` defaults.

The constraint is HCL type-expression source (``object({a = string, b = optional(number, 1)})``)
parsed with the expression grammar and walked here. Unknown values pass through unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.fn_collection import set_of
from stackweight.parsers.terraform.grammar import parse_expression
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    to_bool,
    to_number,
    to_string,
    type_name,
)
from stackweight.parsers.terraform.syntax import Call, Literal, Name, Node, ObjectCons, TupleCons

type DefaultEvaluator = Callable[[Node], HclValue]


class TypeConverter:
    """Converts values to a type constraint; ``optional()`` defaults go through ``evaluate``."""

    def __init__(self, evaluate: DefaultEvaluator) -> None:
        """Evaluate ``optional()`` default expressions with ``evaluate``."""
        self.evaluate = evaluate

    def convert(self, value: HclValue, type_expr: object) -> HclValue:
        """Convert ``value`` to the type in ``type_expr`` (HCL source); other inputs pass through.

        Raises:
            EvalError: when the value does not match the type.
        """
        if not isinstance(type_expr, str):
            return value
        return self._convert(value, parse_expression(type_expr))

    def _convert(self, value: HclValue, node: Node) -> HclValue:
        if value is None or isinstance(value, Unknown):
            return value
        match node:
            case Name(name="any"):
                return value
            case Name(name="list" | "map" | "set" as kind):  # short for ``list(any)``
                return self._convert(value, Call(kind, (Name("any"),)))
            case Name(name="string"):
                return to_string(value)
            case Name(name="number"):
                return to_number(value)
            case Name(name="bool"):
                return to_bool(value)
            case Call(name="list", args=(inner,)):
                return [self._convert(v, inner) for v in _sequence(value)]
            case Call(name="set", args=(inner,)):
                return set_of([self._convert(v, inner) for v in _sequence(value)])
            case Call(name="map", args=(inner,)):
                return {k: self._convert(v, inner) for k, v in _mapping(value).items()}
            case Call(name="tuple", args=(TupleCons(items=items),)):
                seq = _sequence(value)
                if len(seq) != len(items):
                    raise EvalError(f"expected a tuple of {len(items)} elements, got {len(seq)}")
                return [self._convert(v, t) for v, t in zip(seq, items, strict=True)]
            case Call(name="object", args=(ObjectCons(items=items),)):
                return self._object(_mapping(value), items)
        raise EvalError("unsupported type constraint")

    def _object(self, value: dict[str, HclValue], items: tuple[tuple[Node, Node], ...]) -> HclValue:
        out: dict[str, HclValue] = {}
        for key_node, type_node in items:
            if not isinstance(key_node, Literal) or not isinstance(key_node.value, str):
                raise EvalError("object type attribute names must be plain names")
            name = key_node.value
            inner, optional, default = type_node, False, None
            if isinstance(type_node, Call) and type_node.name == "optional" and type_node.args:
                inner, optional = type_node.args[0], True
                if len(type_node.args) == 2:
                    default = self.evaluate(type_node.args[1])
            if value.get(name) is not None:
                out[name] = self._convert(value[name], inner)
            elif optional:
                out[name] = self._convert(default, inner)
            elif name in value:
                out[name] = None
            else:
                raise EvalError(f"attribute {name} is required")
        return out


def _sequence(value: HclValue) -> list[HclValue]:
    if not isinstance(value, list):
        raise EvalError(f"expected a list, got {type_name(value)}")
    return value


def _mapping(value: HclValue) -> dict[str, HclValue]:
    if not isinstance(value, dict):
        raise EvalError(f"expected an object, got {type_name(value)}")
    return value
