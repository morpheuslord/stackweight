import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stackweight.errors import StackweightError
from stackweight.units import (
    HOURS_PER_MONTH,
    SECONDS_PER_MONTH,
    UnitError,
    format_bytes,
    parse_ms,
    parse_size,
    per_second,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", 0),
        ("512", 512),
        (512, 512),
        (2048.0, 2048),
        ("10 B", 10),
        ("1KB", 1000),
        ("1 kB", 1000),
        ("1 KiB", 1024),
        ("1 MB", 1_000_000),
        ("1 MiB", 1024**2),
        ("1 GB", 1_000_000_000),
        ("1 GiB", 1024**3),
        ("20 gb", 20_000_000_000),
        ("1 TB", 10**12),
        ("1 TiB", 1024**4),
        ("1 PB", 10**15),
        ("1 PiB", 1024**5),
        ("1.5 GiB", 1536 * 1024**2),
        ("0.5 KB", 500),
        (" 8   GiB ", 8 * 1024**3),
        ("1e3 B", 1000),
    ],
)
def test_size_literals(text: str | int | float, expected: int) -> None:
    assert parse_size(text) == expected


def test_size_fraction_rounds_to_nearest_byte() -> None:
    assert parse_size("1.1 KiB") == 1126  # 1126.4 bytes
    assert parse_size("0.5 B") == 1  # half rounds up


@pytest.mark.parametrize(
    "value", [{"minutes": 5}, ["5m"], None, True, 10**400, math.inf, math.nan, -1, "1e999 h"]
)
def test_what_is_no_amount_is_a_unit_error(value: object) -> None:
    """Requests and YAML files can hold anything; who reads them catches only this error."""
    with pytest.raises(UnitError):
        parse_ms(value)  # type: ignore[arg-type]
    with pytest.raises(UnitError):
        parse_size("1e999 GB" if value == "1e999 h" else value)  # type: ignore[arg-type]


def test_month_is_730_hours() -> None:
    assert HOURS_PER_MONTH == 730
    assert SECONDS_PER_MONTH == 730 * 3600


@pytest.mark.parametrize(
    ("value", "every", "expected"),
    [
        (5.0, "second", 5.0),
        (60.0, "minute", 1.0),
        (3600.0, "hour", 1.0),
        (86_400.0, "day", 1.0),
        (float(730 * 3600), "month", 1.0),
        (0.0, "day", 0.0),
    ],
)
def test_per_second_conversions(value: float, every: str, expected: float) -> None:
    assert per_second(value, every) == pytest.approx(expected)  # type: ignore[arg-type]


def test_per_second_rejects_unknown_period() -> None:
    with pytest.raises(UnitError):
        per_second(1.0, "week")  # type: ignore[arg-type]


@given(st.integers(min_value=0, max_value=2**62))
def test_parse_size_round_trip_on_integers(n: int) -> None:
    assert parse_size(n) == n
    assert parse_size(str(n)) == n
    assert parse_size(f"{n} B") == n
    assert parse_size(f"{n} KiB") == n * 1024
    assert parse_size(f"{n}KB") == n * 1000


@given(st.integers(min_value=0, max_value=2**50))
def test_format_bytes_parses_back_close(n: int) -> None:
    parsed = parse_size(format_bytes(n))
    assert math.isclose(parsed, n, rel_tol=0.01, abs_tol=1)


@pytest.mark.parametrize(
    "text",
    ["1 XB", "12 bits", "GiB", "", "   ", "1 2 GB", "-1 GB", "nan", "inf B", "1..2 GB", "0x10"],
)
def test_rejects_unknown_unit(text: str) -> None:
    with pytest.raises(UnitError):
        parse_size(text)


@pytest.mark.parametrize("value", [-1, -0.5, float("nan"), float("inf"), True])
def test_rejects_bad_numbers(value: float) -> None:
    with pytest.raises(UnitError):
        parse_size(value)


def test_unit_error_is_stackweight_error() -> None:
    assert issubclass(UnitError, StackweightError)
    assert issubclass(UnitError, ValueError)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (250, 250.0),
        (1.5, 1.5),
        ("250", 250.0),
        ("250ms", 250.0),
        ("250 ms", 250.0),
        ("1.5 s", 1500.0),
        ("2 sec", 2000.0),
        ("500 us", 0.5),
        ("500 µs", 0.5),
        ("1 min", 60_000.0),
        ("1 m", 60_000.0),
        ("1 h", 3_600_000.0),
        ("1 d", 86_400_000.0),
    ],
)
def test_parse_ms(text: str | float, expected: float) -> None:
    assert parse_ms(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", ["1 fortnight", "ms", "-5 ms", "nan", ""])
def test_parse_ms_rejects(text: str) -> None:
    with pytest.raises(UnitError):
        parse_ms(text)


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (0, "0 B"),
        (1, "1 B"),
        (1023, "1023 B"),
        (1024, "1 KiB"),
        (1536, "1.5 KiB"),
        (5 * 1024**3, "5 GiB"),
        (1024**4, "1 TiB"),
        (1024**5, "1 PiB"),
        (3 * 1024**6, "3072 PiB"),
        (1234567, "1.18 MiB"),
        (-2048, "-2 KiB"),
        (10.5, "10.5 B"),
    ],
)
def test_format_bytes(n: float, expected: str) -> None:
    assert format_bytes(n) == expected
