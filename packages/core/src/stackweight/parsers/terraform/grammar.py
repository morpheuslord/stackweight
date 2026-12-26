"""Parse HCL expression source text into the syntax tree in ``syntax.py``.

python-hcl2 8.3 parses whole files but has no public entry point for a single expression, and
its parse tree classes are internal, so this module keeps its own Lark grammar for the
expression subset Stackweight evaluates. Quoted templates are cut out of the source before
Lark runs (each one becomes a ``TEMPLATE`` placeholder token) because their ``${...}`` parts
can contain further quotes; the template body is then parsed by ``_TemplateParser``.

A call's ``(`` is on the line of the function's name. On the next line it starts the next item of
an object, ``(var.k) = 1``.

A parenthesised bare name used as an object key, ``{(k) = 1}``, is read as the literal key
``"k"``; ``{(var.k) = 1}`` and other expressions work as in Terraform.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from typing import Final

from lark import Lark, ParseTree, Token, Transformer, v_args
from lark.exceptions import LarkError, VisitError

from stackweight.parsers.terraform.hclvalues import EvalError
from stackweight.parsers.terraform.precise import read_number
from stackweight.parsers.terraform.syntax import (
    Binary,
    Call,
    Conditional,
    ForExpr,
    GetAttr,
    Index,
    Literal,
    Name,
    Node,
    ObjectCons,
    Splat,
    SplatItem,
    Template,
    TupleCons,
    Unary,
)
from stackweight.parsers.terraform.template_parser import TemplateParser
from stackweight.parsers.terraform.textscan import UnbalancedBraces, matching_brace
from stackweight.parsers.terraform.transforming import bind_rules

_GRAMMAR = r"""
?start: expr

?expr: or_expr "?" expr ":" expr -> conditional
     | or_expr

?or_expr: or_expr "||" and_expr -> or_op
        | and_expr
?and_expr: and_expr "&&" eq_expr -> and_op
         | eq_expr
?eq_expr: eq_expr "==" cmp_expr -> eq
        | eq_expr "!=" cmp_expr -> ne
        | cmp_expr
?cmp_expr: cmp_expr "<" add_expr -> lt
         | cmp_expr ">" add_expr -> gt
         | cmp_expr "<=" add_expr -> le
         | cmp_expr ">=" add_expr -> ge
         | add_expr
?add_expr: add_expr "+" mul_expr -> add
         | add_expr "-" mul_expr -> sub
         | mul_expr
?mul_expr: mul_expr "*" unary_expr -> mul
         | mul_expr "/" unary_expr -> div
         | mul_expr "%" unary_expr -> mod
         | unary_expr
?unary_expr: "!" unary_expr -> not_op
           | "-" unary_expr -> neg_op
           | postfix

?postfix: primary
        | postfix "." NAME -> get_attr
        | postfix "." NUMBER -> legacy_index
        | postfix "[" expr "]" -> index
        | postfix "[" "*" "]" -> splat
        | postfix "." "*" -> names_splat

?primary: NUMBER -> number
        | TEMPLATE -> template
        | "true" -> true
        | "false" -> false
        | "null" -> null
        | NAME -> name
        | FUNCTION args? ")" -> call
        | "(" expr ")" -> parens
        | "[" (expr ("," expr)* ","?)? "]" -> tuple_cons
        | "{" (object_elem ","?)* "}" -> object_cons
        | "[" "for" for_intro ":" expr ("if" expr)? "]" -> for_tuple
        | "{" "for" for_intro ":" expr "=>" expr ELLIPSIS? ("if" expr)? "}" -> for_object

for_intro: NAME ("," NAME)? "in" expr
args: expr ("," expr)* ELLIPSIS? ","?
object_elem: expr ("=" | ":") expr

ELLIPSIS: "..."
FUNCTION: /(?!(in|if)[ \t]*\()([a-zA-Z_][a-zA-Z0-9_-]*::)*[a-zA-Z_][a-zA-Z0-9_-]*[ \t]*\(/
NAME: /[a-zA-Z_][a-zA-Z0-9_-]*/
NUMBER: /[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?/
TEMPLATE: /\x01[0-9]+\x01/

%ignore /[ \t\r\n]+/
"""

_BINARY_OPS = {
    "or_op": "||",
    "and_op": "&&",
    "eq": "==",
    "ne": "!=",
    "lt": "<",
    "gt": ">",
    "le": "<=",
    "ge": ">=",
    "add": "+",
    "sub": "-",
    "mul": "*",
    "div": "/",
    "mod": "%",
}


class ExpressionSyntaxError(EvalError):
    """The expression source is not valid HCL."""


@lru_cache(maxsize=1)
def _lark() -> Lark:
    return Lark(_GRAMMAR, parser="lalr", maybe_placeholders=False)


@lru_cache(maxsize=4096)
def parse_expression(source: str) -> Node:
    """Parse HCL expression source into a syntax tree.

    Raises:
        ExpressionSyntaxError: when the source is not a valid expression.
    """
    try:
        cut, templates = _cut_templates(source)
        tree = _lark().parse(cut)
        return _to_nodes().transform_with(tree, templates)
    except (LarkError, UnbalancedBraces) as exc:
        if isinstance(exc, VisitError) and isinstance(exc.orig_exc, ExpressionSyntaxError):
            raise exc.orig_exc from None
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        raise ExpressionSyntaxError(f"syntax error in expression: {first}") from exc
    except RecursionError as exc:
        raise ExpressionSyntaxError("syntax error in expression: nested too deeply") from exc


def _cut_templates(source: str) -> tuple[str, list[Template]]:
    """Replace each quoted template with a placeholder token and parse it separately."""
    out: list[str] = []
    templates: list[Template] = []
    i = 0
    while i < len(source):
        if source[i] != '"':
            out.append(source[i])
            i += 1
            continue
        end = _string_end(source, i)
        templates.append(TemplateParser(source[i + 1 : end], parse_expression).parse())
        out.append(f"\x01{len(templates) - 1}\x01")
        i = end + 1
    return "".join(out), templates


def _string_end(source: str, start: int) -> int:
    i = start + 1
    while i < len(source):
        if source[i] == "\\":
            i += 2
        elif source[i] == '"':
            return i
        elif source.startswith(("$${", "%%{"), i):
            i += 3
        elif source.startswith(("${", "%{"), i):
            i = matching_brace(source, i + 1) + 1
        else:
            i += 1
    raise UnbalancedBraces(f"unterminated string at offset {start}")


def _binary(op: str) -> Callable[[Node, Node], Node]:
    return v_args(inline=True)(lambda left, right: Binary(op, left, right))


@v_args(inline=True)
class _ToNodes(Transformer[Token, Node]):  # pylint: disable=too-many-public-methods  # one per rule
    """Turn the Lark tree into ``syntax`` nodes. One per thread: it holds the templates."""

    def __init__(self) -> None:
        super().__init__()
        self.templates: list[Template] = []
        for rule, op in _BINARY_OPS.items():
            setattr(self, rule, _binary(op))

    def transform_with(self, tree: ParseTree, templates: list[Template]) -> Node:
        self.templates = templates
        return self.transform(tree)

    def number(self, tok: Token) -> Node:
        text = str(tok)
        try:
            return Literal(read_number(text))
        except ValueError as exc:
            raise ExpressionSyntaxError(f"{text}: {exc}") from exc

    def template(self, tok: Token) -> Node:
        return self.templates[int(str(tok).strip("\x01"))]

    def true(self) -> Node:
        return Literal(value=True)

    def false(self) -> Node:
        return Literal(value=False)

    def null(self) -> Node:
        return Literal(None)

    def name(self, tok: Token) -> Node:
        return Name(str(tok))

    def call(self, tok: Token, args: tuple[tuple[Node, ...], bool] | None = None) -> Node:
        items, expand = args if args is not None else ((), False)
        name = str(tok).rstrip("( \t").removeprefix("core::")
        return Call(name, items, expand)

    def args(self, *children: Node | Token) -> tuple[tuple[Node, ...], bool]:
        nodes = tuple(c for c in children if not isinstance(c, Token))
        return nodes, any(isinstance(c, Token) and c.type == "ELLIPSIS" for c in children)

    def get_attr(self, obj: Node, tok: Token) -> Node:
        return _extend(obj, lambda inner: GetAttr(inner, str(tok)))

    def legacy_index(self, obj: Node, tok: Token) -> Node:
        return _extend(obj, lambda inner: Index(inner, Literal(int(float(str(tok))))))

    def index(self, obj: Node, key: Node) -> Node:
        if isinstance(obj, Splat) and obj.takes == "names":
            return Index(obj, key)
        return _extend(obj, lambda inner: Index(inner, key))

    def splat(self, obj: Node) -> Node:
        return _extend(obj, lambda inner: Splat(inner, SplatItem()))

    def names_splat(self, obj: Node) -> Node:
        return Splat(obj, SplatItem(), "names")

    def parens(self, inner: Node) -> Node:
        return replace(inner, takes="none") if isinstance(inner, Splat) else inner

    def not_op(self, operand: Node) -> Node:
        return Unary("!", operand)

    def neg_op(self, operand: Node) -> Node:
        return Unary("-", operand)

    def conditional(self, cond: Node, then: Node, other: Node) -> Node:
        return Conditional(cond, then, other)

    def tuple_cons(self, *items: Node) -> Node:
        return TupleCons(items)

    def object_cons(self, *elems: tuple[Node, Node]) -> Node:
        return ObjectCons(elems)

    def object_elem(self, key: Node, value: Node) -> tuple[Node, Node]:
        if isinstance(key, Name):
            key = Literal(key.name)
        return key, value

    def for_intro(self, *children: Token | Node) -> tuple[str | None, str, Node]:
        names = [str(c) for c in children if isinstance(c, Token)]
        coll = next(c for c in reversed(children) if not isinstance(c, Token))
        if len(names) == 2:
            return names[0], names[1], coll
        return None, names[0], coll

    def for_tuple(self, intro: tuple[str | None, str, Node], value: Node, *cond: Node) -> Node:
        key_var, value_var, coll = intro
        return ForExpr(key_var, value_var, coll, value, cond=cond[0] if cond else None)

    def for_object(
        self, intro: tuple[str | None, str, Node], key: Node, value: Node, *rest: Node | Token
    ) -> Node:
        key_var, value_var, coll = intro
        group = any(isinstance(r, Token) for r in rest)
        conds = [r for r in rest if not isinstance(r, Token)]
        return ForExpr(
            key_var, value_var, coll, value, key=key, cond=conds[0] if conds else None, group=group
        )


class _PerThread(threading.local):
    """The transformer of one thread, built when the thread first parses an expression."""

    def __init__(self) -> None:
        self.nodes = bind_rules(_ToNodes())


_per_thread: Final = _PerThread()


def _to_nodes() -> _ToNodes:
    return _per_thread.nodes


def _extend(obj: Node, step: Callable[[Node], Node]) -> Node:
    """Apply a traversal step, pushing it inside a splat body when ``obj`` is a splat."""
    if isinstance(obj, Splat) and obj.takes != "none":
        return replace(obj, body=_extend(obj.body, step))
    return step(obj)
