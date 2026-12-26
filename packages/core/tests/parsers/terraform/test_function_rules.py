"""Rules of single functions that the documentation says in passing."""

import pytest

from stackweight.parsers.terraform.scope import Scope


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ('element(["a", "b", "c"], -1)', "c"),
        ('element(["a", "b", "c"], -5)', "b"),
        ('coalesce("", 5)', "5"),
        ("coalesce(null, 5)", 5),
        ('regex("(a)|(b)", "b")', [None, "b"]),
        ('regex("(?P<x>a)?b", "b")', {"x": None}),
    ],
)
def test_values(ev, expr, value):
    assert ev.evaluate(expr, Scope()) == value
