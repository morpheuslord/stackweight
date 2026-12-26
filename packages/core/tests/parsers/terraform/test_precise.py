"""Terraform counts with 512-bit numbers. The expected values are those of Go's ``big.Float``."""

from fractions import Fraction

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.hclvalues import format_number, to_json_value
from stackweight.parsers.terraform.precise import Precise, exact, number, read_number
from stackweight.parsers.terraform.scope import Scope


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("ceil(100 * 1.1)", 110),
        ("ceil(50 * 1.2)", 61),  # 1.2 is a little over itself in Terraform too
        ("floor(0.29 * 100)", 29),
        ("floor(1.15 * 100)", 115),
        ("floor(25 * 0.04)", 0),  # just under 1
        ("0.1 + 0.2 == 0.3", True),
        ("0.1 + 0.2 > 0.3", False),
        ("sum([0.1, 0.2]) == 0.3", True),
        ("-(0.1 + 0.2) == -0.3", True),
        ("length(range(0, 1, 0.1))", 10),
        ("abs(-3.5)", 3.5),
        ("max(0.1, 0.3, 0.2)", 0.3),
        ("5.5 % 2", 1.5),
        ("19 % 0.1", 0),
        ("7 / 2 * 2", 7),
        ("pow(2, 0.5) > 1.41", True),
        ("log(8, 2)", 3),
        ("ceil(log(17, 2))", 5),
        ("tonumber('.5')", 0.5),
        ("9007199254740993 / 1", 9007199254740993),
        ('"${3.0}-${0.5}"', "3-0.5"),
        ("jsonencode({ a = 0.1 * 3 })", '{"a":0.3}'),
    ],
)
def test_results(ev, expr, value):
    assert to_json_value(ev.evaluate(expr.replace("'", '"'), Scope())) == value


@pytest.mark.parametrize(
    "expr",
    [
        "tonumber('1_000')",
        "tonumber(' 5')",
        "tonumber('1e999')",
        "1e999",
        "log(0, 2)",
        "log(2, 1)",
        "pow(10, 400)",
    ],
)
def test_not_numbers(ev, expr):
    assert isinstance(ev.evaluate(expr.replace("'", '"'), Scope()), Unknown)


def test_a_plain_float_stands_for_its_digits():
    assert exact(0.1) == exact(read_number("0.1"))
    assert exact(0.1) != Fraction(0.1)
    with pytest.raises(ValueError, match="too large"):
        exact(float("inf"))


def test_rounding_keeps_512_bits():
    third = number(Fraction(1, 3))
    assert isinstance(third, Precise)
    assert third.exact.numerator.bit_length() == 512
    assert number(Fraction(-1, 3)) == -third
    assert number(Fraction(2**600 + 1)) == 2**600
    assert format_number(third) == "0.3333333333333333"
    assert type(to_json_value(third)) is float


def test_infinite_numbers_do_not_count(ev):
    scope = Scope(names={"big": float("inf")})
    assert isinstance(ev.evaluate("big + 1", scope), Unknown)
    assert isinstance(ev.evaluate("big > 1.5", scope), Unknown)
    assert ev.evaluate("big == 1.5", scope) is False
