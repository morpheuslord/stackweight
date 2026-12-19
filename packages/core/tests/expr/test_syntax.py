from typing import Any

import pytest

from stackweight.expr import ExpressionError, ExprLimits, compile_expression
from stackweight.expr.analysis import references
from stackweight.expr.backend import _clean
from stackweight.expr.nodes import Binary, Comprehension, Conditional, Has, Ident, Literal, Unary
from stackweight.expr.syntax import parse, tokenize
from stackweight.expr.values import size_at, to_json


@pytest.mark.parametrize(
    ("source", "kinds"),
    [
        ("0x1F", ["int"]),
        ("0x1Fu", ["uint"]),
        ("12u", ["uint"]),
        ("1.5", ["double"]),
        (".5", ["double"]),
        ("1e3", ["double"]),
        ("2.5E-3", ["double"]),
        ("'a\\'b'", ["string"]),
        ('r"\\d+"', ["string"]),
        ("'''multi\nline'''", ["string"]),
        ('"""x"y"""', ["string"]),
        ("b'x'", ["bytes"]),
        ("true false null", ["bool", "bool", "null"]),
        ("a in b", ["ident", "op", "ident"]),
        ("a // comment\n+ b // trailing", ["ident", "op", "ident"]),
        ("a <= b != c", ["ident", "op", "ident", "op", "ident"]),
    ],
)
def test_tokens(source: str, kinds: list[str]) -> None:
    tokens = tokenize(source)
    assert [t.kind for t in tokens[:-1]] == kinds
    assert tokens[-1].kind == "eof"


@pytest.mark.parametrize(
    ("source", "match"),
    [
        ("'abc", "unterminated"),
        ("'a\nb'", "unterminated"),
        ("a # b", "unexpected '#'"),
        ("let", "reserved"),
        ("a.while", "reserved"),
        ("a b", "unexpected 'b'"),
        ("(a", "expected"),
        ("a.1", "unexpected '.1'"),
        ("a.(b)", "field name"),
        (".f(1)", "leading dot"),
        ("has(a)", "has"),
        ("has(a.b, c)", "has"),
        ("a.map(1, x)", "variable name"),
        ("a.all(.x, x)", "variable name"),
        ("a.all(x, y, z)", "arguments"),
        ("a.map(x, y, z, w)", "arguments"),
        ("{1: }", "unexpected"),
        ("{'a' 1}", "expected ':'"),
        ("[1, 2", "expected ']'"),
        ("a ? b", "expected ':'"),
        ("", "end of input"),
        ("Foo{a: 1}", "unexpected '{'"),
        ("a?.b", "expected ':'"),
    ],
)
def test_syntax_errors(source: str, match: str) -> None:
    with pytest.raises(ExpressionError, match=match):
        compile_expression(source)


def test_tree_shape_and_precedence() -> None:
    root = parse("a || b && c == 1 + 2 * -d ? e : f", 32)
    assert isinstance(root, Conditional)
    cond = root.cond
    assert isinstance(cond, Binary) and cond.op == "||"
    right = cond.right
    assert isinstance(right, Binary) and right.op == "&&"
    eq = right.right
    assert isinstance(eq, Binary) and eq.op == "=="
    add = eq.right
    assert isinstance(add, Binary) and add.op == "+"
    mul = add.right
    assert isinstance(mul, Binary) and mul.op == "*"
    assert isinstance(mul.right, Unary) and isinstance(mul.right.operand, Ident)


def test_spans_and_depth() -> None:
    source = "  attrs.size_gb * 2  "
    root = parse(source, 32)
    assert source[root.start : root.end] == "attrs.size_gb * 2"
    assert root.depth == 3
    assert isinstance(root, Binary) and isinstance(root.right, Literal)


def test_macros_parse() -> None:
    root = parse("a.map(x, x > 1, x * 2)", 32)
    assert isinstance(root, Comprehension)
    assert root.macro == "map" and root.var == "x" and len(root.args) == 2
    assert isinstance(parse("has(a.b)", 32), Has)


def test_trailing_commas() -> None:
    assert compile_expression("[1, 2,].size() + {'a': 1,}.size()").evaluate({}) == 3
    assert compile_expression("[].size() + {}.size()").evaluate({}) == 0


def test_comments_and_whitespace() -> None:
    expr = compile_expression("attrs.a // the size\n  * 2.0\t// doubled")
    assert expr.evaluate({"attrs": {"a": 2}}) == 4.0


def test_string_forms() -> None:
    assert compile_expression("'a\\'b' + \"c\" + r'\\d'").evaluate({}) == "a'bc\\d"
    assert compile_expression("'''x\ny'''").evaluate({}) == "x\ny"
    assert compile_expression('"\\u00e9"').evaluate({}) == "\u00e9"


def test_hex_and_uint() -> None:
    assert compile_expression("0x10 + 1").evaluate({}) == 17
    assert compile_expression("0x10u + 1u").evaluate({}) == 17


def test_absolute_ident() -> None:
    root = parse(".attrs.x", 32)
    assert references(root) == {"attrs.x"}
    assert compile_expression(".attrs.x").evaluate({"attrs": {"x": 1}}) == 1.0


def test_unary_chains() -> None:
    assert compile_expression("!!true").evaluate({}) is True
    assert compile_expression("--2").evaluate({}) == 2
    with pytest.raises(ExpressionError, match="nesting"):
        compile_expression("-" * 40 + "1")


def test_nesting_counts_tree_and_brackets() -> None:
    limits = ExprLimits(max_nesting=4)
    assert compile_expression("((1 + 2))", limits).evaluate({}) == 3
    for source in ("(((((1)))))", "[[[[[1]]]]]", "{'a': {'b': {'c': {'d': 1}}}}", "1+1+1+1+1"):
        with pytest.raises(ExpressionError, match="nesting"):
            compile_expression(source, limits)


def test_iteration_budget_message() -> None:
    expr = compile_expression("a.all(x, b.all(y, y >= 0.0))")
    with pytest.raises(ExpressionError, match="9,999 loop iterations"):
        expr.evaluate({"a": list(range(100)), "b": list(range(100))})


def test_conditional_range_bound() -> None:
    limits = ExprLimits(max_cost=200)
    expr = compile_expression("(flag ? a : b).map(x, x)", limits)
    assert expr.evaluate({"flag": True, "a": [1], "b": [1, 2]}) == [1.0]
    with pytest.raises(ExpressionError, match="cost"):
        expr.evaluate({"flag": True, "a": [1], "b": list(range(30))})


def test_huge_integer_input_rejected() -> None:
    with pytest.raises(ExpressionError, match="finite"):
        compile_expression("attrs.v").evaluate({"attrs": {"v": 10**400}})


def test_shared_path_prefixes() -> None:
    expr = compile_expression("attrs.a.x + attrs.a.y + size(attrs.b) + size(attrs.b.c)")
    assert expr.references == {"attrs.a.x", "attrs.a.y", "attrs.b", "attrs.b.c"}
    assert expr.evaluate({"attrs": {"a": {"x": 1, "y": 2}, "b": {"c": [1]}}}) == 5.0


@pytest.mark.parametrize(
    ("activation", "path", "expected"),
    [
        ({"a": {"b": [1, 2]}}, "a.b", 2),
        ({"a": {"b": "abc"}}, "a.b", 3),
        ({"a": {"b": 1}}, "a.b", None),
        ({"a": {}}, "a.b", None),
        ({"a": [1]}, "a.b", None),
    ],
)
def test_size_at(activation: dict[str, Any], path: str, expected: int | None) -> None:
    assert size_at(activation, path) == expected


def test_to_json_rejects_deep_and_unknown_types() -> None:
    deep: Any = 1
    for _ in range(100):
        deep = [deep]
    with pytest.raises(ExpressionError, match="nested"):
        to_json("x", deep, 10)
    with pytest.raises(ExpressionError, match="not supported"):
        to_json("x", object(), 10)


def test_clean_messages() -> None:
    assert _clean("") == "evaluation failed"
    raw = "INVALID_ARGUMENT: ERROR: <input>:1:5: undeclared reference to 'x'\n | x\n | ^ [X_Y]"
    assert _clean(raw) == "undeclared reference to 'x'"
    assert _clean("CANCELLED: limit [CANCELLED]") == "limit"
