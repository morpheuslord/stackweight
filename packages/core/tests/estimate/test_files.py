"""Usage and pricing-adjustment files for the command line."""

from decimal import Decimal

import pytest

from stackweight.estimate.files import InputFileError, load_adjustments, load_usage


def test_usage_numbers_and_sizes() -> None:
    usage = load_usage(
        """
aws_s3_bucket.media:
  stored_bytes: 500 GiB
  get_requests_per_month: 2000000
aws_lb.api:
  active_connections: 12.5
"""
    )
    assert usage == {
        "aws_s3_bucket.media": {
            "stored_bytes": 500 * 1024**3,
            "get_requests_per_month": 2000000.0,
        },
        "aws_lb.api": {"active_connections": 12.5},
    }
    assert all(isinstance(v, float) for figures in usage.values() for v in figures.values())


def test_usage_json_is_accepted() -> None:
    assert load_usage('{"aws_s3_bucket.b": {"stored_bytes": 10}}') == {
        "aws_s3_bucket.b": {"stored_bytes": 10.0}
    }


def test_empty_usage_file_is_no_usage() -> None:
    assert load_usage("") == {}
    assert load_usage("# nothing yet\n") == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- a\n- b\n", "must map resource addresses"),
        ("x: 3\n", "x: must map usage keys"),
        ("x:\n  Bad-Key: 1\n", "x: usage key 'Bad-Key'"),
        ("x:\n  requests_per_month: -1\n", "must not be negative"),
        ("x:\n  requests_per_month: true\n", "must be a number"),
        ("x:\n  requests_per_month: 5 GiB\n", "only for keys about bytes"),
        ("x:\n  stored_bytes: 5 parsecs\n", "x.stored_bytes: unknown size unit"),
        ("x:\n  requests_per_month: .nan\n", "must be finite"),
        ("x: [\n", "not valid YAML"),
        ("1: {k: 1}\n", "must map resource addresses"),
    ],
)
def test_bad_usage_files(text: str, message: str) -> None:
    with pytest.raises(InputFileError, match=message):
        load_usage(text)


def test_adjustments_file() -> None:
    adj = load_adjustments(
        """
discount_pct: {aws: 5}
range_low: 0.5
display: {code: EUR, usd_rate: "0.92", rate_date: 2026-12-01}
"""
    )
    assert adj.discount_pct == {"aws": Decimal(5)}
    assert adj.range_low == 0.5
    assert adj.display is not None
    assert adj.display.code == "EUR"


def test_adjustment_decimals_written_as_yaml_floats_stay_exact() -> None:
    adj = load_adjustments("discount_pct: {aws: 7.1}\n")
    assert adj.discount_pct == {"aws": Decimal("7.1")}


def test_empty_adjustments_are_defaults() -> None:
    assert load_adjustments("").range_high == 1.5


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("surprise: 1\n", "surprise"),
        ("- 1\n", "must be a mapping"),
        ("range_low: 2\nrange_high: 1\n", "range_low must not be greater"),
        ("a: [\n", "not valid YAML"),
    ],
)
def test_bad_adjustments(text: str, message: str) -> None:
    with pytest.raises(InputFileError, match=message):
        load_adjustments(text)
