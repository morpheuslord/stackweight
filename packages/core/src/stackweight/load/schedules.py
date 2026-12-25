"""How often a schedule written as ``rate(5 minutes)`` or in cron form runs."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from stackweight.units import SECONDS_PER_MONTH

__all__ = ["runs_per_second"]

_RATE: Final = re.compile(r"rate\(\s*(\d+)\s+(minute|hour|day)s?\s*\)", re.I)
_CRON: Final = re.compile(r"(?:cron\((.*)\)|([^()]+))", re.I)
_SECONDS: Final = {"minute": 60, "hour": 3600, "day": 86400}
_DAYS: Final = {d: i for i, d in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}
_MONTHS: Final = {
    m: i + 1
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    )
}
_DAYS_PER_MONTH: Final = SECONDS_PER_MONTH / 86400
_LONGEST: Final = 200


def _number(text: str, names: Mapping[str, int]) -> int | None:
    found = names.get(text.lower())
    if found is not None:
        return found
    return int(text) if text.isdigit() and len(text) < 5 else None


def _count(field: str, low: int, high: int, names: Mapping[str, int]) -> int | None:
    """Return how many values of a cron field's range it selects; None when it cannot be read."""
    chosen: set[int] = set()
    for part in field.split(","):
        span, _, step_text = part.partition("/")
        step = int(step_text) if step_text.isdigit() and len(step_text) < 5 else 1
        if step_text and (not step_text.isdigit() or step == 0):
            return None
        if span in ("*", "?"):
            first, last = low, high
        else:
            start, dash, end = span.partition("-")
            a = _number(start, names)
            b = _number(end, names) if dash else (high if step_text else a)
            if a is None or b is None or not low <= a <= high + 1 or b < a:
                return None
            first, last = a, min(b, high)
        chosen.update(range(first, last + 1, step))
    return len(chosen)


def runs_per_second(schedule: str) -> float | None:
    """Return the average runs a second of a schedule, or None when it cannot be read.

    Args:
        schedule: ``rate(...)``, AWS's ``cron(...)`` with six fields, or cron with five.
    """
    text = schedule.strip()
    if len(text) > _LONGEST:
        return None
    rate = _RATE.fullmatch(text)
    if rate is not None:
        every = int(rate[1]) * _SECONDS[rate[2].lower()]
        return 1 / every if every else None
    cron = _CRON.fullmatch(text)
    if cron is None:
        return None
    given = cron[1] is not None
    fields = (cron[1] or cron[2] or "").split()
    if len(fields) != (6 if given else 5):
        return None
    minute, hour, day, month, weekday = fields[:5]
    minutes, hours = _count(minute, 0, 59, {}), _count(hour, 0, 23, {})
    months = _count(month, 1, 12, _MONTHS)
    weekdays = 7 if weekday in ("*", "?") else _count(weekday, 0 if not given else 1, 7, _DAYS)
    monthly = day.upper() in ("L", "LW") or day.upper().endswith("W")
    days = 1 if monthly else _count(day, 1, 31, {})
    if "#" in weekday or (weekday.upper().endswith("L") and weekday != "L"):
        weekdays, days = 7, 1  # one such day a month
    if None in (minutes, hours, months, weekdays, days):
        return None
    assert minutes is not None  # noqa: S101  # narrowed by the test above
    assert hours is not None and months is not None  # noqa: S101
    assert weekdays is not None and days is not None  # noqa: S101
    in_month = _DAYS_PER_MONTH if day in ("*", "?") and days == 31 else float(days)
    if weekdays < 7:
        in_month = _DAYS_PER_MONTH * weekdays / 7
    return minutes * hours * in_month * months / 12 / SECONDS_PER_MONTH
