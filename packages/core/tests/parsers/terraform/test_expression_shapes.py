"""Splats, calls and the first item of a line, as HCL's own parser reads them."""

import pytest

from stackweight.parsers.terraform.references import reference_keys
from stackweight.parsers.terraform.scope import Scope

SCOPE = Scope(
    names={
        "xs": [{"name": "a", "size": 1}, {"name": "b", "size": 2}],
        "vpcs": [{"nets": [{"id": "a"}, {"id": "b"}]}, {"nets": [{"id": "c"}]}],
    }
)


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("xs.*.name[0]", "a"),
        ("xs[*].name", ["a", "b"]),
        ("(xs[*].name)[1]", "b"),
        ("vpcs[*].nets[*].id", [["a", "b"], ["c"]]),
        ("vpcs[*].nets[0].id", ["a", "c"]),
        ("flatten(vpcs[*].nets[*].id)", ["a", "b", "c"]),
        ("(vpcs[*].nets)[1][0].id", "c"),
        ("max (1, 2)", 2),
        ("core::max(1, 2)", 2),
        ("[for x in (xs) : x.name if (x.size > 1)]", ["b"]),
        ('[for v in [1] : {\n  size = v\n  ("k") = 2\n}]', [{"size": 1, "k": 2}]),
    ],
)
def test_shapes(ev, expr, value):
    assert ev.evaluate(expr, SCOPE) == value


def test_a_function_of_a_provider_is_named(ev):
    out = ev.evaluate('provider::aws::arn_parse("x").region', SCOPE)
    assert out.reason_text() == "function not supported: provider::aws::arn_parse"
    assert reference_keys("provider::aws::arn_parse(var.x)") == {"var.x"}
