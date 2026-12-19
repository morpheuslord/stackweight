"""Edge cases for the function library beyond the documented examples."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.fn_format import format_string
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.hclvalues import EvalError
from stackweight.parsers.terraform.scope import Scope

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))


@pytest.mark.parametrize(
    "expr,expected",
    [
        ('format("%v|%v|%v|%v", "s", 1.5, true, null)', "s|1.5|true|null"),
        ('format("%v", [1, "a"])', '[1,"a"]'),
        ('format("%q", "a\\"b")', '"a\\"b"'),
        ('format("%05d|%+d|% d|%-3s|", 42, 5, 5, "x")', "00042|+5| 5|x  |"),
        ('format("%b %o %#x %X", 5, 8, 255, 255)', "101 10 0xff FF"),
        ('format("%e %g", 1500, 0.5)', "1.500000e+03 0.5"),
        ('format("%.1s", "abc")', "a"),
        ('formatlist("%s-%s", ["a", "b"], "x")', ["a-x", "b-x"]),
        ('formatlist("%s", "one")', ["one"]),
        ('join("-", ["a"], ["b", "c"])', "a-b-c"),
        ('split("", "ab")', ["a", "b"]),
        ('substr("abc", 1, -1)', "bc"),
        ('title("élan vital")', "Élan Vital"),
        ('regex("(a)(?:x)?", "a")', ["a"]),
        ("pow(2, 0.5) > 1.41", True),
        ('parseint("+7", 10)', 7),
        ("merge(null, {a = 1})", {"a": 1}),
        ("chunklist([1, 2], 0)", [[1, 2]]),
        ('distinct([{a = 1}, {a = 1}, "x"])', [{"a": 1}, "x"]),
        ("toset([true, false, true])", [True, False]),
        ("tolist([null, 1])", [None, 1]),
        ('jsondecode("[1, 2.5, {\\"a\\": null}]")', [1, 2.5, {"a": None}]),
        ('yamldecode("2: a\\ntrue: b\\n1.5: c")', {"2": "a", "true": "b", "1.5": "c"}),
        ('yamldecode("null: x")', {"null": "x"}),
        ("yamlencode([])", "[]\n"),
        (
            "yamlencode({a = {}, b = [[1]], c = null, d = 1.5})",
            '"a": {}\n"b":\n- - 1\n"c": null\n"d": 1.5\n',
        ),
        ('csvdecode("")', []),
        ('cidrhost("10.0.0.0/8", 0)', "10.0.0.0"),
        ('sort(["b", 1])', ["1", "b"]),
        ("range(0)", []),
        ("range(2, 2)", []),
    ],
)
def test_edge_values(expr, expected):
    assert EV.evaluate(expr, Scope()) == expected


@pytest.mark.parametrize(
    "expr",
    [
        'format("%d", 1.5)',
        'format("%s")',
        'format("x", 1)',
        "format()",
        "formatlist()",
        'formatlist("%s", ["a"], ["b", "c"])',
        'join("-")',
        'join("-", "a")',
        'join("-", [null])',
        'regex("(", "a")',
        'substr("abc", 5, 1)',
        'substr("abc", 0, -2)',
        'indent(1.5, "x")',
        'parseint("1", 99)',
        'parseint("", 10)',
        'parseint("-", 10)',
        "abs()",
        'chunklist(["a"], -1)',
        "coalescelist([], [])",
        "concat(1)",
        "element([1], -1)",
        "flatten(1)",
        "keys([])",
        "length(1)",
        "length(null)",
        "range(1, 2, 0)",
        "range(1, 2, -1)",
        "setintersection()",
        "setproduct([1])",
        "slice([1], 1.5, 2)",
        'tolist([[1], "a"])',
        'jsondecode("[1e999]")',
        'yamldecode("!!binary aGVsbG8=")',
        'yamldecode("? [1, 2]\\n: x")',
        'yamldecode("a: .inf")',
        'csvdecode("\\"a")',
        'cidrhost("nope", 1)',
        'cidrhost("10.0.0.0/8", 1.5)',
        'cidrsubnets("10.0.0.0/30", 4)',
        'cidrsubnets("10.0.0.0/24", 1, 1, 1)',
        "cidrsubnets()",
        "tomap([])",
        'base64decode("//79")',
    ],
)
def test_edge_errors(expr):
    assert isinstance(EV.evaluate(expr, Scope()), Unknown), expr


def test_format_string_directly():
    assert format_string("%[1]s %[1]s", ["a"]) == "a a"
    with pytest.raises(EvalError):
        format_string("%[3]s", ["a"])
