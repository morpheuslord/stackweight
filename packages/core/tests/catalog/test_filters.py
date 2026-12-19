import pytest

from stackweight.catalog.filters import filter_problem, matches, render_filters, render_value
from stackweight.expr import ExpressionError
from stackweight.models.values import Unknown


def test_render_templates():
    act = {"attrs": {"instance_type": "t3.medium", "size": 100, "on": True}}
    assert render_value("${attrs.instance_type}", act) == "t3.medium"
    assert render_value("db.${ attrs.instance_type }-x", act) == "db.t3.medium-x"
    assert render_value("${attrs.size}", act) == "100"
    assert render_value("${int(attrs.size) + 1}", act) == "101"
    assert render_value("${attrs.on}", act) == "true"
    assert render_value("plain", act) == "plain"


def test_render_rejects_fractions_and_lists():
    with pytest.raises(ExpressionError, match="whole number"):
        render_value("${attrs.x}", {"attrs": {"x": 1.5}})
    with pytest.raises(ExpressionError):
        render_value("${attrs.x}", {"attrs": {"x": [1]}})


def test_render_filters_merges_unknowns():
    act = {"attrs": {"a": Unknown.of("one"), "b": Unknown.of("two"), "c": "ok"}}
    out = render_filters({"x": "${attrs.a}", "y": "${attrs.b}${attrs.a}", "z": "${attrs.c}"}, act)
    assert out == Unknown(frozenset({"one", "two"}))
    assert render_filters({"z": "${attrs.c}", "w": "*-Hours"}, act) == {"z": "ok", "w": "*-Hours"}


@pytest.mark.parametrize(
    ("pattern", "actual", "expected"),
    [
        ("NAT Gateway", "NAT Gateway", True),
        ("NAT Gateway", "NAT Gateway x", False),
        ("*-NatGateway-Hours", "EU-NatGateway-Hours", True),
        ("*-NatGateway-Hours", "EU-NatGateway-Bytes", False),
        ("E2 Instance Core*", "E2 Instance Core running in Belgium", True),
        ("*Core*", "E2 Instance Core running", True),
        ("*Core*", "E2 Instance Ram", False),
        ("*", "anything", True),
    ],
)
def test_matches(pattern, actual, expected):
    assert matches(pattern, actual) is expected


def test_filter_problem_accepts_valid_values():
    assert filter_problem("*${attrs.a * 2}-Hours") is None
    assert filter_problem("") == "filter value is empty"
