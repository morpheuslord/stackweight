"""``yamldecode`` reads unquoted values by its own rules, not by YAML 1.1's."""

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.scope import Scope
from stackweight.yamlsafe import load_yaml


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("010", 10),
        ("0o10", 8),
        ("0x10", 16),
        ("1e3", 1000),
        ("2.50", 2.5),
        (".5", 0.5),
        ("-3", -3),
        ("22:30", "22:30"),
        ("1_000", "1_000"),
        ("0b11", "0b11"),
        ("2026-12-26", "2026-12-26"),
        ("yes", True),
        ("y", True),
        ("off", False),
        ("~", None),
        ("", None),
        ("'010'", "010"),
        ("m7g.large", "m7g.large"),
        ("=", "="),
    ],
)
def test_values(ev, text, value):
    out = ev.evaluate(f'yamldecode("a: {text}").a', Scope())
    assert out == value
    assert isinstance(out, bool) == isinstance(value, bool)


def test_merge_keys_and_infinity(ev):
    text = 'yamldecode("x: &d {s: 1}\\nz:\\n  <<: *d\\n  t: 2").z'
    assert ev.evaluate(text, Scope()) == {"s": 1, "t": 2}
    assert isinstance(ev.evaluate('yamldecode("a: .inf")', Scope()), Unknown)


def test_other_readers_keep_yaml_1_1():
    assert load_yaml("a: 010") == {"a": 8}
    assert load_yaml("a: 010", terraform_values=True) == {"a": 10}
