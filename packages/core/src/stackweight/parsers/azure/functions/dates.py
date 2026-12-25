"""Date functions. ``utcNow`` reads the clock of the parse, so a parse can be repeated."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.evaluator import Evaluator
from stackweight.parsers.azure.functions.base import Registry, number, string

__all__ = ["COMPACT", "FUNCTIONS", "write_date"]

FUNCTIONS: Final = Registry()

COMPACT: Final = "yyyyMMddTHHmmssZ"
"""The format ``utcNow()`` uses when none is given."""

_ISO: Final = "yyyy-MM-ddTHH:mm:ssZ"
_COMPACT_DATE: Final = re.compile(r"^\d{8}T\d{6}Z$")
_DURATION: Final = re.compile(
    r"^(-?)P(?:(\d{1,6})Y)?(?:(\d{1,6})M)?(?:(\d{1,6})W)?(?:(\d{1,7})D)?"
    r"(?:T(?:(\d{1,8})H)?(?:(\d{1,9})M)?(?:(\d{1,10})S)?)?$"
)
_READ: Final = (
    "%Y%m%dT%H%M%SZ",
    "%Y%m%dT%H%M%S%z",
    "%m/%d/%Y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)
_STANDARD: Final = {
    "d": "MM/dd/yyyy",
    "D": "dddd, dd MMMM yyyy",
    "f": "dddd, dd MMMM yyyy HH:mm",
    "F": "dddd, dd MMMM yyyy HH:mm:ss",
    "g": "MM/dd/yyyy HH:mm",
    "G": "MM/dd/yyyy HH:mm:ss",
    "m": "MMMM dd",
    "M": "MMMM dd",
    "o": "yyyy-MM-ddTHH:mm:ss.fffffffZ",
    "O": "yyyy-MM-ddTHH:mm:ss.fffffffZ",
    "r": "ddd, dd MMM yyyy HH:mm:ss 'GMT'",
    "R": "ddd, dd MMM yyyy HH:mm:ss 'GMT'",
    "s": "yyyy-MM-ddTHH:mm:ss",
    "t": "HH:mm",
    "T": "HH:mm:ss",
    "u": "yyyy-MM-dd HH:mm:ssZ",
    "U": "dddd, dd MMMM yyyy HH:mm:ss",
    "y": "yyyy MMMM",
    "Y": "yyyy MMMM",
}
""".NET's standard date formats in the invariant culture."""
_PART: Final = re.compile(r"'[^']*'|\"[^\"]*\"|\\.|y+|M+|d+|H+|h+|m+|s+|f+|F+|t+|z+|K|.", re.DOTALL)
_DAYS: Final = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS: Final = (
    *("January", "February", "March", "April", "May", "June", "July"),
    *("August", "September", "October", "November", "December"),
)


def write_date(moment: datetime, style: str) -> str:
    """Write a UTC time in a .NET date format."""
    if len(style) == 1:
        if style not in _STANDARD:
            raise EvalError(f"date format {style!r} is not known")
        style = _STANDARD[style]
    return "".join(_part(moment, p) for p in _PART.findall(style.removeprefix("%")))


def _part(moment: datetime, part: str) -> str:
    size = len(part)
    match part[0]:
        case "'" | '"' if size > 1:
            return part[1:-1]
        case "\\" if size > 1:
            return part[1]
        case "y":
            return f"{moment.year % 100:02d}" if size == 2 else f"{moment.year:04d}"
        case "M" if size >= 3:
            name = _MONTHS[moment.month - 1]
            return name if size > 3 else name[:3]
        case "d" if size >= 3:
            name = _DAYS[moment.weekday()]
            return name if size > 3 else name[:3]
        case "f" | "F":
            return f"{moment.microsecond:06d}0"[: min(size, 7)]
        case "t":
            return ("AM" if moment.hour < 12 else "PM")[:size]
        case "z":
            return "+00:00" if size > 2 else "+00"
        case "K":
            return "Z"
    values = {
        "M": moment.month,
        "d": moment.day,
        "H": moment.hour,
        "h": moment.hour % 12 or 12,
        "m": moment.minute,
        "s": moment.second,
    }
    if part[0] in values:
        return str(values[part[0]]).zfill(min(size, 2))
    return part


def _read(name: str, value: Any) -> datetime:  # noqa: ANN401
    text = string(name, value).strip()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        for style in _READ:
            try:
                moment = datetime.strptime(text, style)
                break
            except ValueError:
                continue
        else:
            raise EvalError(f"{name} cannot read {text[:40]!r} as a date") from None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


@FUNCTIONS.add("dateTimeAdd", 2, 3)
def _date_time_add(_ev: Evaluator, args: list[Any]) -> str:
    match = _DURATION.match(string("dateTimeAdd", args[1]))
    if match is None or not any(match.groups()[1:]):
        raise EvalError("dateTimeAdd needs an ISO 8601 duration such as P30D")
    years, months, weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups()[1:])
    # Azure counts a year as 365 days and a month as 30.
    span = timedelta(
        days=years * 365 + months * 30 + weeks * 7 + days,
        hours=hours,
        minutes=minutes,
        seconds=seconds,
    )
    base = _read("dateTimeAdd", args[0])
    moment = base - span if match[1] else base + span
    if len(args) == 3:
        return write_date(moment, string("dateTimeAdd", args[2]))
    return write_date(moment, COMPACT if _COMPACT_DATE.match(args[0]) else _ISO)


@FUNCTIONS.add("dateTimeToEpoch", 1)
def _date_time_to_epoch(_ev: Evaluator, args: list[Any]) -> int:
    return int(_read("dateTimeToEpoch", args[0]).timestamp())


@FUNCTIONS.add("dateTimeFromEpoch", 1)
def _date_time_from_epoch(_ev: Evaluator, args: list[Any]) -> str:
    moment = datetime.fromtimestamp(number("dateTimeFromEpoch", args[0]), UTC)
    return write_date(moment, _ISO)
