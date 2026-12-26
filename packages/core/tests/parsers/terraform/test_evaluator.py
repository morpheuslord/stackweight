from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stackweight.models.values import Source, Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.hclvalues import ComputedObject
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.textscan import quote_template

EV = TerraformEvaluator(
    default_registry(Path("/nonexistent-root"), datetime(2026, 12, 1, tzinfo=UTC))
)


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("1 + 2 * 3", 7),
        ('"${var.env}-api"', "prod-api"),
        ('var.n > 2 ? "big" : "small"', "big"),
        ("[for s in var.list : upper(s)]", ["A", "B"]),
        ("{for k, v in var.map : k => v * 2}", {"a": 2}),
        ("var.objs[*].name", ["x", "y"]),
        ("var.objs.*.name", ["x", "y"]),
        ("local.cidrs[1]", "10.0.1.0/24"),
        ("(1 + 2) * 3", 9),
        ("10 / 4", 2.5),
        ("10 / 5", 2),
        ("7 % 3", 1),
        ("-7 % 3", -1),
        ("-var.n", -3),
        ("!var.flag", False),
        ("var.n >= 3 && var.n <= 3", True),
        ("var.n != 3 || false", False),
        ('"5" + 1', 6),
        ("1 == 1.0", True),
        ('1 == "1"', False),
        ("true == 1", False),
        ("null", None),
        ("1e3", 1000),
        ("1.5", 1.5),
        ('[1, "a", true]', [1, "a", True]),
        ('{a = 1, "b-c" = 2, (var.k) = 3}', {"a": 1, "b-c": 2, "dyn": 3}),
        ("{a: 1, b: 2}", {"a": 1, "b": 2}),
        ('[for i, s in var.list : "${i}${s}" if s != "b"]', ["0a"]),
        ("{for s in var.list : s => 1...}", {"a": [1], "b": [1]}),
        ("[for k, v in {b = 2, a = 1} : k]", ["a", "b"]),
        ('"${var.map}"', {"a": 1}),
        ('"n=${var.n} f=${var.flag} x=${1.5}"', "n=3 f=true x=1.5"),
        ('"a\\"b\\\\c\\n\\t\\u0041"', 'a"b\\c\n\tA'),
        ('"$${literal} %%{x}"', "${literal} %{x}"),
        ('"%{ if var.flag }yes%{ else }no%{ endif }"', "yes"),
        ('"%{ if !var.flag }yes%{ endif }"', ""),
        ('"%{ for s in var.list }${s},%{ endfor }"', "a,b,"),
        ('"%{ for i, s in var.list }${i}=${s} %{~ endfor ~}"', "0=a1=b"),
        ('"a ${~ "b" ~} c"', "abc"),
        ("var.objs[0].name", "x"),
        ("var.objs.0.name", "x"),
        ('var.map["a"]', 1),
        ("upper(var.env)", "PROD"),
        ("aws_subnet.a.cidr_block", "10.0.0.0/24"),
        ("path.module", "."),
        ("terraform.workspace", "default"),
        ('try(var.map["zz"], "fallback")', "fallback"),
        ("try(var.map.a, 0)", 1),
        ('can(var.map["zz"])', False),
        ("can(var.map.a)", True),
        ("[]", []),
        ("{}", {}),
        ('"${upper("in}side")}"', "IN}SIDE"),
        ("var.list[*]", ["a", "b"]),
        ("var.env[*]", ["prod"]),
        ("null[*]", []),
        ('"${null}"', None),
        ("min([3, 1, 2]...)", 1),
    ],
)
def test_evaluates(expr, expected, ev, scope):
    assert ev.evaluate(expr, scope) == expected


def test_unknown_propagates_through_arithmetic(ev, scope):
    out = ev.evaluate("var.missing + 1", scope)
    assert isinstance(out, Unknown) and "variable has no value: missing" in out.reasons


def test_unknown_condition_yields_unknown(ev, scope):
    assert isinstance(ev.evaluate("var.missing ? 1 : 2", scope), Unknown)


def test_known_condition_short_circuits_unknown_branch(ev, scope):
    assert ev.evaluate("true ? 1 : var.missing", scope) == 1
    assert ev.evaluate("false ? var.missing : 2", scope) == 2


@pytest.mark.parametrize(
    "expr,expected",
    [("false && var.missing", False), ("true || var.missing", True)],
)
def test_logic_short_circuits_known_operand(expr, expected, ev, scope):
    assert ev.evaluate(expr, scope) is expected


@pytest.mark.parametrize(
    "expr",
    [
        "true && var.missing",
        "var.missing || false",
        "!var.missing",
        "-var.missing",
        "var.missing == 1",
        "var.missing[0]",
        "var.list[var.missing]",
        "var.missing.attr",
        "[for s in var.missing : s]",
        "{for s in var.missing : s => s}",
        "[for s in var.list : var.missing if s == var.missing]",
        "var.missing[*].a",
        '"x-${var.missing}"',
        '"%{ if var.missing }a%{ endif }"',
        '"%{ for s in var.missing }a%{ endfor }"',
        "upper(var.missing)",
        "count.index",
        "each.key",
        "nosuch.thing",
        "can(var.missing)",
        "try(var.missing, 1)",
    ],
)
def test_unknown_or_error_cases_are_unknown(expr, ev, scope):
    assert isinstance(ev.evaluate(expr, scope), Unknown)


@pytest.mark.parametrize(
    "expr,reason",
    [
        ('"a" + 1', "cannot convert"),
        ("var.list[5]", "index out of range"),
        ('var.map["zz"]', "key not found"),
        ("var.map.zz", "unsupported attribute"),
        ("nosuchfunction(1)", "function not supported: nosuchfunction"),
        ("1 +", "syntax error"),
        ('"x${null}"', "null"),
        ("1 / 0", "division by zero"),
        ("1e999 % 2", "too large"),
        ("1e999 + 0 % 1e-999", "division by zero"),
        ("1" + "0" * 400 + " / 3", "too large"),
        ("max(var.list...)", "cannot convert"),
        ("upper(var.env...)", "expansion"),
        ('"x" ? 1 : 2', "cannot convert"),
        ("[for s in 5 : s]", "cannot iterate"),
        ('{for s in var.list : "k" => s}', "duplicate key"),
        ("var.n.x", "unsupported attribute"),
        ('"%{ if true }x"', "syntax error"),
        ('"%{ bogus }"', "syntax error"),
        ("try()", "at least one argument"),
        ("can(1, 2)", "exactly one argument"),
        ("var.list[-1]", "index out of range"),
        ('var.list["x"]', "cannot convert"),
    ],
)
def test_errors_become_unknown_with_reason(expr, reason, ev, scope):
    out = ev.evaluate(expr, scope)
    assert isinstance(out, Unknown)
    assert any(reason in r for r in out.reasons), out.reasons


def test_nested_unknown_kept_inside_collections(ev, scope):
    out = ev.evaluate("[var.env, var.missing]", scope)
    assert out[0] == "prod" and isinstance(out[1], Unknown)


def test_computed_attribute_known_after_apply(ev, scope):
    scope.resources["aws_vpc"] = {"main": ComputedObject({"cidr": "x"}, "aws_vpc.main")}
    out = ev.evaluate("aws_vpc.main.id", scope)
    assert out == Unknown.of("known after apply: aws_vpc.main.id")
    assert ev.evaluate("aws_vpc.main.cidr", scope) == "x"
    assert ev.evaluate('aws_vpc.main["id"]', scope) == out


def test_evaluate_structured_body(ev, scope):
    body = {"a": "var.n", "b": ['"x"', 2], "${var.k}": "true"}
    assert ev.evaluate(body, scope) == {"a": 3, "b": ["x", 2], "dyn": True}


def test_details_track_sources_and_variables(ev, scope):
    d = ev.evaluate_detailed('"${var.env}-${local.base}"', scope)
    assert d.value == "prod-10"
    assert d.variables == frozenset({"env"})
    assert Source.VARIABLE in d.sources


def test_child_scope_binds_names(ev, scope):
    child = scope.child(item={"port": 80}, count={"index": 2})
    assert ev.evaluate("item.port + count.index", child) == 82
    assert ev.evaluate("var.env", child) == "prod"


def test_references_extracted():
    assert EV.references("aws_subnet.a.id") == {"aws_subnet.a"}


def test_references_kinds():
    expr = (
        '"${var.a}-${local.b}" == module.m.out ? data.aws_ami.x.id : '
        "[for s in var.l : s.id if aws_vpc.v[0].id != each.key]"
    )
    assert EV.references(expr) == {
        "var.a",
        "local.b",
        "module.m",
        "data.aws_ami.x",
        "var.l",
        "aws_vpc.v",
    }


def test_references_ignore_bound_names_and_structured():
    assert EV.references({"x": ["count.index", "path.module", "self.id"]}) == set()
    assert EV.references("{for k, v in var.m : k => v}") == {"var.m"}
    assert EV.references("not valid (") == set()
    assert EV.references(5) == set()
    assert EV.references({"${var.k}": 1}) == {"var.k"}


def test_parse_cache_is_reused(ev, scope):
    assert ev.evaluate("1 + 1", scope) == ev.evaluate("1 + 1", scope) == 2


@given(st.integers(), st.integers())
def test_addition_matches_python(a, b):
    assert EV.evaluate(f"{a} + {b}", Scope()) == a + b


@given(st.integers(), st.integers())
def test_comparison_matches_python(a, b):
    assert EV.evaluate(f"{a} < {b}", Scope()) is (a < b)


@given(st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=20))
def test_string_round_trip(s):
    if "${" in s or "%{" in s:
        return
    assert EV.evaluate(quote_template(s), Scope()) == s
