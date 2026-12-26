"""Time and size units shared by the estimate and load engines.

A month is 730 hours everywhere, which matches how AWS, Azure and GCP present monthly
estimates. Sizes are bytes: ``KB``/``MB``/... are powers of 1000 and ``KiB``/``MiB``/... are
powers of 1024. Unit names are matched without regard to case, and bits are not supported.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Final, Literal, get_args

from stackweight.errors import StackweightError

HOURS_PER_MONTH: Final = 730
SECONDS_PER_MONTH: Final = HOURS_PER_MONTH * 3600
NUMBER_TEXT: Final = re.compile(r"[0-9]{1,15}([.][0-9]{1,15})?")
"""A number that code writes as text, as in ``disk_size = "100"``."""

type Every = Literal["second", "minute", "hour", "day", "month"]

_SECONDS_PER: Final[dict[str, int]] = {
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86_400,
    "month": SECONDS_PER_MONTH,
}

_SIZE_UNITS: Final[dict[str, int]] = {
    "": 1,
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "pb": 1000**5,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
    "pib": 1024**5,
}

_MS_UNITS: Final[dict[str, Decimal]] = {
    "": Decimal(1),
    "ms": Decimal(1),
    "us": Decimal("0.001"),
    "\u00b5s": Decimal("0.001"),  # micro sign
    "\u03bcs": Decimal("0.001"),  # Greek small letter mu
    "s": Decimal(1000),
    "sec": Decimal(1000),
    "m": Decimal(60_000),
    "min": Decimal(60_000),
    "h": Decimal(3_600_000),
    "hr": Decimal(3_600_000),
    "d": Decimal(86_400_000),
}

_IEC_PREFIXES: Final = ("", "Ki", "Mi", "Gi", "Ti", "Pi")

_LITERAL = re.compile(
    r"^(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(?P<unit>[^\s0-9.]*)$"
)


class UnitError(StackweightError, ValueError):
    """A size, duration or period could not be understood."""


def _split_literal(text: str, kind: str) -> tuple[Decimal, str]:
    match = _LITERAL.match(text.strip())
    if match is None:
        msg = f"not a {kind}: {text!r}"
        raise UnitError(msg)
    return Decimal(match["number"]), match["unit"].lower()


def _check_number(value: object, kind: str) -> None:
    """Refuse what is no usable number: a list or a mapping from a file or a request, too."""
    try:
        good = (
            isinstance(value, int | float | Decimal)
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and value >= 0
        )
    except OverflowError:  # a whole number with more than 308 digits
        good = False
    if not good:
        msg = f"{kind} must be a finite, non-negative number, got {repr(value)[:80]}"
        raise UnitError(msg)


def parse_size(text: str | int | float) -> int:
    """Parse a size literal such as ``"20 GiB"`` into bytes.

    Plain numbers, as strings or numbers, are bytes. Fractions are rounded to the nearest byte,
    with halves rounded up.

    Args:
        text: The literal, or a number of bytes.

    Returns:
        The size in bytes.

    Raises:
        UnitError: When the unit is not known or the number is negative or not finite.
    """
    if not isinstance(text, str):
        _check_number(text, "size")
        number = Decimal(text)
        unit = ""
    else:
        number, unit = _split_literal(text, "size")
    factor = _SIZE_UNITS.get(unit)
    if factor is None:
        msg = f"unknown size unit {unit!r} in {text!r}"
        raise UnitError(msg)
    _check_number(number * factor, "size")
    with localcontext() as ctx:
        ctx.prec = 60
        return int((number * factor).to_integral_value(rounding=ROUND_HALF_UP))


def parse_ms(text: str | int | float) -> float:
    """Parse a duration literal such as ``"250 ms"`` or ``"1.5 s"`` into milliseconds.

    Plain numbers are milliseconds. Units: ``us``/``µs``, ``ms``, ``s``/``sec``, ``m``/``min``,
    ``h``/``hr`` and ``d``.

    Args:
        text: The literal, or a number of milliseconds.

    Returns:
        The duration in milliseconds.

    Raises:
        UnitError: When the unit is not known or the number is negative or not finite.
    """
    if not isinstance(text, str):
        _check_number(text, "duration")
        return float(text)
    number, unit = _split_literal(text, "duration")
    factor = _MS_UNITS.get(unit)
    if factor is None:
        msg = f"unknown duration unit {unit!r} in {text!r}"
        raise UnitError(msg)
    _check_number(number * factor, "duration")
    return float(number * factor)


def per_second(value: float, every: Every) -> float:
    """Convert a rate of ``value`` per ``every`` into a rate per second.

    Args:
        value: The amount per period.
        every: The period; a month is 730 hours.

    Returns:
        The amount per second.

    Raises:
        UnitError: When ``every`` is not a known period.
    """
    seconds = _SECONDS_PER.get(every)
    if seconds is None:
        msg = f"unknown period {every!r}; expected one of {', '.join(get_args(Every.__value__))}"
        raise UnitError(msg)
    return value / seconds


def format_bytes(n: float) -> str:
    """Format a byte count with binary prefixes, such as ``"1.5 GiB"``.

    Values keep at most two decimal places, without trailing zeros. ``PiB`` is the largest
    prefix used.

    Args:
        n: The number of bytes.

    Returns:
        The formatted size.
    """
    sign = "-" if n < 0 else ""
    value = abs(float(n))
    index = 0
    while value >= 1024 and index < len(_IEC_PREFIXES) - 1:
        value /= 1024
        index += 1
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{sign}{text} {_IEC_PREFIXES[index]}B"
