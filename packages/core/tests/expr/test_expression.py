import contextlib
import math
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.errors import StackweightError
from stackweight.expr import ExpressionError, ExprLimits, compile_expression
from stackweight.models.values import Unknown

CASES_FILE = Path(__file__).with_name("acceptance_cases.yaml")


def _expand(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$range"}:
            return list(range(value["$range"]))
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def load_cases() -> list[Any]:
    cases = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
    out = []
    for case in cases:
        source = case["source"]
        if isinstance(source, dict):
            times = source["times"]
            source = source["left"] * times + source["body"] + source["right"] * times
        case = {**case, "source": source, "activation": _expand(case.get("activation", {}))}
        out.append(pytest.param(case, id=case["name"]))
    return out


def assert_json_equal(actual: Any, expected: Any) -> None:
    """Numbers compare by value (CEL may return 7.0 for 7); bools, strings and shapes exactly."""
    if isinstance(expected, bool) or expected is None or isinstance(expected, str):
        assert actual == expected and type(actual) is type(expected), (actual, expected)
    elif isinstance(expected, int | float):
        assert isinstance(actual, int | float) and not isinstance(actual, bool), actual
        assert math.isclose(actual, expected), (actual, expected)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), (actual, expected)
        for a, e in zip(actual, expected, strict=True):
            assert_json_equal(a, e)
    else:
        assert isinstance(actual, dict) and actual.keys() == expected.keys(), (actual, expected)
        for key, e in expected.items():
            assert_json_equal(actual[key], e)


def assert_plain(value: Any) -> None:
    """Results are built from plain Python JSON types only."""
    if isinstance(value, list):
        assert type(value) is list
        for v in value:
            assert_plain(v)
    elif isinstance(value, dict):
        assert type(value) is dict
        for k, v in value.items():
            assert type(k) is str
            assert_plain(v)
    else:
        assert value is None or type(value) in (bool, int, float, str), type(value)


@pytest.mark.parametrize("case", load_cases())
def test_acceptance(case: dict[str, Any]) -> None:
    if case.get("error"):
        with pytest.raises(ExpressionError, match=case["error"]):
            compile_expression(case["source"]).evaluate(case["activation"])
    else:
        result = compile_expression(case["source"]).evaluate(case["activation"])
        assert_plain(result)
        assert_json_equal(result, case["result"])


def test_references_listed() -> None:
    assert compile_expression("attrs.size_gb * usage.hours").references == {
        "attrs.size_gb",
        "usage.hours",
    }


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("drivers.users", {"drivers.users"}),
        ("attrs", {"attrs"}),
        ("has(attrs.iops) ? attrs.iops : 3000", {"attrs.iops"}),
        ('attrs.tags["env"]', {"attrs.tags"}),
        ("attrs.subnets[usage.index]", {"attrs.subnets", "usage.index"}),
        ("attrs.disks.map(d, d.size_gb)", {"attrs.disks"}),
        ("attrs.disks.exists(attrs, attrs.encrypted)", {"attrs.disks"}),
        ("attrs.name.startsWith(region)", {"attrs.name", "region"}),
        ("size(attrs.subnets) + 1", {"attrs.subnets"}),
        (".attrs.x", {"attrs.x"}),
        ("[attrs.a, {'k': usage.b}]['0'.size()]", {"attrs.a", "usage.b"}),
        ("{'a': 1}.a", set()),
        ("[1, 2].map(x, x * attrs.factor)", {"attrs.factor"}),
        ("attrs.l.map(x, x > 1, x * 2.0)", {"attrs.l"}),
        ("(attrs.a).b", {"attrs.a.b"}),
        ("-attrs.n + (!attrs.flag ? 1 : 2)", {"attrs.n", "attrs.flag"}),
        ("1 + 2", set()),
    ],
)
def test_references_paths(source: str, expected: set[str]) -> None:
    assert compile_expression(source).references == expected


def test_unknown_input_short_circuits() -> None:
    out = compile_expression("attrs.size_gb * 2").evaluate({"attrs": {"size_gb": Unknown.of("u")}})
    assert out == Unknown.of("u")


def test_unknowns_merge() -> None:
    expr = compile_expression("attrs.a + usage.b")
    out = expr.evaluate({"attrs": {"a": Unknown.of("x")}, "usage": {"b": Unknown.of("y")}})
    assert out == Unknown(frozenset({"x", "y"}))


def test_unknown_parent_counts() -> None:
    out = compile_expression("attrs.disk.size_gb").evaluate({"attrs": {"disk": Unknown.of("d")}})
    assert out == Unknown.of("d")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("size(attrs.disks)", 2),
        ("attrs.disks[0].kind", "a"),
        ("has(attrs.disks[1].type)", False),
        ("attrs.disks[1].size + 1.0", Unknown.of("disk 2 size")),
        ("has(attrs.disks[1].size)", Unknown.of("disk 2 size")),
        ("has(attrs.disks[1].size) && attrs.disks[1].size == 3.0", Unknown.of("disk 2 size")),
        ("size(attrs.disks[1])", Unknown.of("disk 2 size")),
        ("attrs.disks[1].size == 'x' ? 1 : 2", Unknown.of("disk 2 size")),
    ],
)
def test_unknown_field_inside_a_value_matters_only_when_read(source: str, expected: object) -> None:
    disks = [{"size": 1, "kind": "a"}, {"size": Unknown.of("disk 2 size")}]
    assert compile_expression(source).evaluate({"attrs": {"disks": disks}}) == expected


def test_unknown_item_of_a_list_makes_the_result_unknown() -> None:
    out = compile_expression("size(attrs.ids)").evaluate({"attrs": {"ids": [Unknown.of("id")]}})
    assert out == Unknown.of("id")


def test_unknown_outside_references_is_ignored() -> None:
    out = compile_expression("attrs.a * 2.0").evaluate({"attrs": {"a": 1.5, "b": Unknown.of("b")}})
    assert out == 3.0


def test_unknown_wins_over_missing_variable() -> None:
    out = compile_expression("attrs.a + usage.b").evaluate({"attrs": {"a": Unknown.of("a")}})
    assert out == Unknown.of("a")


def test_a_number_written_as_text_is_read_when_a_number_is_needed() -> None:
    shorter = compile_expression("attrs.period < 60 ? 1 : 2")
    assert shorter.evaluate({"attrs": {"period": "300"}}) == 2
    assert compile_expression("attrs.n * 2.0").evaluate({"attrs": {"n": "1.5"}}) == 3
    # A version stays the text it is, and a text that is no number stays an error.
    version = compile_expression("attrs.version == '1.30'")
    assert version.evaluate({"attrs": {"version": "1.30"}}) is True
    with pytest.raises(ExpressionError, match="overload"):
        shorter.evaluate({"attrs": {"period": "soon"}})


def test_no_io_functions() -> None:
    with pytest.raises(ExpressionError):
        compile_expression('open("/etc/passwd")')


@pytest.mark.parametrize(
    "source",
    [
        'timestamp("2026-01-01T00:00:00Z")',
        'duration("1s")',
        "type(1) == int",
        "math.greatest(1, 2)",
        "attrs.name.upperAscii()",
        "cel.bind(x, 1, x)",
        "attrs.l.map(x)",
        "size(attrs.a, attrs.b)",
        'attrs.s.contains("a", "b")',
        "attrs.s.size(1)",
        "matches(attrs.s)",
    ],
)
def test_functions_outside_allowlist_rejected(source: str) -> None:
    with pytest.raises(ExpressionError):
        compile_expression(source)


def test_expression_error_carries_source_and_message() -> None:
    with pytest.raises(ExpressionError) as info:
        compile_expression("attrs.count +")
    assert info.value.source == "attrs.count +"
    assert "syntax" in info.value.message
    assert str(info.value) == info.value.message
    assert isinstance(info.value, StackweightError)


def test_source_property() -> None:
    assert compile_expression("1 + 2").source == "1 + 2"


@pytest.mark.parametrize(
    ("source", "activation", "expected"),
    [
        ("attrs.count * 2 + 1", {"attrs": {"count": 3}}, 7.0),
        ("usage.bytes / 1073741824", {"usage": {"bytes": 1073741824 * 3}}, 3.0),
        ("size(attrs.l) * attrs.x", {"attrs": {"l": [1, 2], "x": 1.5}}, 3.0),
        ("size(attrs.l) < 2.5", {"attrs": {"l": [1, 2]}}, True),
        ("size(attrs.l) == 2.0", {"attrs": {"l": [1, 2]}}, True),
        ("attrs.count == 3", {"attrs": {"count": 3}}, True),
        ("1 in attrs.l", {"attrs": {"l": [1, 2]}}, True),
        ("[1, 2.5].map(x, x * 2.0)", {}, [2.0, 5.0]),
        ("[1, 2, 3].map(x, x * 2)", {}, [2, 4, 6]),
        ("[1, 2, 3][1] * attrs.x", {"attrs": {"x": 0.5}}, 1.0),
        ("(attrs.flag ? 1 : attrs.x) * 2.0", {"attrs": {"flag": True, "x": 0.5}}, 2.0),
        ("-2 * attrs.x", {"attrs": {"x": 1.5}}, -3.0),
        ("int(attrs.x) % 2", {"attrs": {"x": 5}}, 1),
        ("7 / 2", {}, 3),
        ("1u + 2u", {}, 3),
        ('"a" + "b"', {}, "ab"),
        ("attrs.l + [3]", {"attrs": {"l": [1]}}, [1, 3]),
    ],
)
def test_numeric_promotion(source: str, activation: dict[str, Any], expected: Any) -> None:
    result = compile_expression(source).evaluate(activation)
    assert_plain(result)
    assert_json_equal(result, expected)


def test_integer_literal_results_stay_int() -> None:
    assert type(compile_expression("7 / 2").evaluate({})) is int
    assert type(compile_expression("size([1, 2])").evaluate({})) is int


@pytest.mark.parametrize(
    "value",
    [object(), b"bytes", {1: "int key"}, float("nan"), float("inf"), {"deep": {"x": {3}}}],
)
def test_rejects_non_json_activation(value: Any) -> None:
    with pytest.raises(ExpressionError):
        compile_expression("attrs.v").evaluate({"attrs": {"v": value}})


def test_rejects_deeply_nested_activation() -> None:
    value: Any = 1
    for _ in range(200):
        value = [value]
    with pytest.raises(ExpressionError, match="nested"):
        compile_expression("attrs.v").evaluate({"attrs": {"v": value}})


def test_tuples_are_lists() -> None:
    assert compile_expression("attrs.v").evaluate({"attrs": {"v": (1, "a")}}) == [1.0, "a"]


def test_missing_root_is_error() -> None:
    with pytest.raises(ExpressionError, match="usage"):
        compile_expression("has(usage.x)").evaluate({})


def test_select_on_non_map_reports_library_error() -> None:
    with pytest.raises(ExpressionError):
        compile_expression("attrs.disks.size_gb").evaluate({"attrs": {"disks": [1, 2]}})


def test_activation_is_pruned_to_references() -> None:
    big = {f"k{i}": "v" for i in range(5000)}
    assert compile_expression("attrs.x * 2.0").evaluate({"attrs": {"x": 1.0, **big}}) == 2.0


@pytest.mark.parametrize(
    ("source", "match"),
    [
        ("1.0 / 0.0", "finite"),
        ("[1.0 / 0.0]", "finite"),
        ("{1: 'a'}", "key"),
        ("b'abc'", "bytes"),
    ],
)
def test_rejects_non_json_results(source: str, match: str) -> None:
    with pytest.raises(ExpressionError, match=match):
        compile_expression(source).evaluate({})


def test_result_list_over_limit() -> None:
    items = list(range(6000))
    with pytest.raises(ExpressionError, match="list"):
        compile_expression("attrs.a + attrs.a").evaluate({"attrs": {"a": items}})


def test_custom_limits() -> None:
    limits = ExprLimits(max_source_chars=10, max_nesting=3, max_cost=50, max_list_size=5)
    with pytest.raises(ExpressionError, match="characters"):
        compile_expression("1 + 2 + 3 + 4", limits)
    with pytest.raises(ExpressionError, match="nesting"):
        compile_expression("((1))", ExprLimits(max_nesting=2))
    with pytest.raises(ExpressionError, match="nesting"):
        compile_expression("1+1+1+1", limits)
    expr = compile_expression("a.all(x, x > 0.0)", ExprLimits(max_cost=50, max_list_size=5))
    assert expr.evaluate({"a": [1, 2]}) is True
    with pytest.raises(ExpressionError, match="cost"):
        compile_expression("a.map(x, x)", ExprLimits(max_cost=50)).evaluate({"a": list(range(20))})
    with pytest.raises(ExpressionError, match="list"):
        expr.evaluate({"a": list(range(6))})


def test_cost_counts_nested_and_derived_ranges() -> None:
    limits = ExprLimits(max_cost=2_000)
    ok = compile_expression("a.filter(x, x > 1.0).map(y, y * 2.0)", limits)
    assert ok.evaluate({"a": [1, 2, 3]}) == [4.0, 6.0]
    nested = compile_expression("a.all(x, b.exists(y, y == x))", limits)
    assert nested.evaluate({"a": [1, 2], "b": [2, 1]}) is True
    with pytest.raises(ExpressionError, match="cost"):
        nested.evaluate({"a": list(range(50)), "b": list(range(50))})
    iter_var_range = compile_expression("a.all(x, x.exists(y, y > 0.0))", limits)
    assert iter_var_range.evaluate({"a": [[1], [2]]}) is True
    with pytest.raises(ExpressionError, match="cost"):
        iter_var_range.evaluate({"a": [list(range(60))] * 60})
    literal = compile_expression("[1, 2, 3].map(x, x).size() + (true ? a : b).size()", limits)
    assert literal.evaluate({"a": [1], "b": [1, 2]}) == 4
    concat = compile_expression("(a + b).map(x, x)", limits)
    assert concat.evaluate({"a": [1], "b": [2]}) == [1.0, 2.0]
    with pytest.raises(ExpressionError, match="cost"):
        concat.evaluate({"a": list(range(40)), "b": list(range(40))})
    maps = compile_expression("{'k': 1, 'j': 2}.all(k, k.size() == 1)", limits)
    assert maps.evaluate({}) is True


@pytest.mark.parametrize(
    "kwargs",
    [{"max_source_chars": 0}, {"max_nesting": -1}, {"max_cost": 0}, {"max_list_size": 0}],
)
def test_limits_must_be_positive(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="positive"):
        ExprLimits(**kwargs)


def test_nesting_limit_has_a_ceiling() -> None:
    with pytest.raises(ValueError, match="at most 64"):
        ExprLimits(max_nesting=65)
    deep = "(" * 63 + "1" + ")" * 63
    with pytest.raises(ExpressionError):  # the evaluator's own depth limit of 32 applies
        compile_expression(deep, ExprLimits(max_nesting=64))


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=120))
def test_arbitrary_text_only_raises_expression_error(source: str) -> None:
    try:
        expr = compile_expression(source)
    except ExpressionError:
        return
    with contextlib.suppress(ExpressionError):
        expr.evaluate({})


_operand = st.sampled_from(["attrs.a", "attrs.b", "1", "2.5", "size(attrs.l)", "(attrs.a)"])


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["+", "-", "*", "<", "=="]), _operand), max_size=8))
def test_generated_arithmetic_only_raises_expression_error(parts: list[tuple[str, str]]) -> None:
    source = "attrs.a" + "".join(f" {op} {operand}" for op, operand in parts)
    try:
        result = compile_expression(source).evaluate({"attrs": {"a": 3, "b": 0.5, "l": [1]}})
    except ExpressionError:
        return
    assert_plain(result)


@settings(max_examples=200, deadline=None)
@given(
    st.floats(-1e9, 1e9, allow_nan=False),
    st.floats(-1e9, 1e9, allow_nan=False),
)
def test_double_arithmetic_matches_python(a: float, b: float) -> None:
    result = compile_expression("attrs.a * attrs.b + 1.5").evaluate({"attrs": {"a": a, "b": b}})
    assert result == a * b + 1.5


@pytest.mark.perf
def test_ten_thousand_evaluations_under_200_ms() -> None:
    expr = compile_expression("attrs.size_gb * 0.08")
    activation = {"attrs": {"size_gb": 100, "type": "gp3", "iops": 3000, "tags": {"a": "b"}}}
    best = math.inf
    for _ in range(3):
        start = time.perf_counter()
        for _ in range(10_000):
            expr.evaluate(activation)
        best = min(best, time.perf_counter() - start)
    assert best < 0.2, f"10,000 evaluations took {best * 1000:.1f} ms"


def test_a_reference_to_a_new_resource_is_set() -> None:
    expr = compile_expression("!has(attrs.source) || attrs.days > 0")
    source = Unknown.of("known after apply: aws_db_instance.primary")
    assert expr.evaluate({"attrs": {"source": source, "days": 0}}) is False
    assert expr.evaluate({"attrs": {"days": 0}}) is True


def test_has_still_waits_for_what_may_be_unset() -> None:
    source = Unknown.of("no value for variable source")
    assert compile_expression("has(attrs.source)").evaluate({"attrs": {"source": source}}) == source
    after = Unknown.of("known after apply: a.b")
    assert compile_expression("has(attrs.a.b)").evaluate({"attrs": {"a": after}}) == after
    read = compile_expression("has(attrs.a) && attrs.a == 'x'")
    assert read.evaluate({"attrs": {"a": after}}) == after


def test_a_field_of_a_list_item_that_is_only_asked_for_may_be_known_after_apply() -> None:
    later = Unknown(reasons=("known after apply: google_compute_address.a.address",))
    attrs = {"network_interface": [{"access_config": [{"nat_ip": later}, {}]}]}
    without = "size(attrs.network_interface[0].access_config.filter(a, !has(a.nat_ip)))"
    assert compile_expression(without).evaluate({"attrs": attrs}) == 1
    reads = "attrs.network_interface[0].access_config.exists(a, has(a.nat_ip) && a.nat_ip == 'x')"
    assert isinstance(compile_expression(reads).evaluate({"attrs": attrs}), Unknown)
