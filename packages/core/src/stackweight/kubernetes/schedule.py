"""How often a CronJob runs, from its schedule.

The five fields are cron's
(https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#schedule-syntax):
minute, hour, day of month, month and day of week, with lists, ranges, steps and names, or a
macro such as ``@daily``. When both day fields are limited, a day that matches either counts.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from functools import lru_cache
from typing import Final

__all__ = ["runs_per_month"]

_MACROS: Final = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
_MONTHS: Final = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
_DAYS: Final = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_YEAR: Final = 2027
"""A year without a leap day, to count a usual one."""


def _number(text: str, names: tuple[str, ...], first: int) -> int | None:
    if text.isdigit() and len(text) <= 4:
        return int(text)
    lowered = text.lower()
    return names.index(lowered) + first if lowered in names else None


def _field(text: str, low: int, high: int, names: tuple[str, ...] = ()) -> frozenset[int] | None:
    out: set[int] = set()
    for part in text.split(","):
        span, slash, step_text = part.partition("/")
        step = int(step_text) if step_text.isdigit() and len(step_text) <= 4 else 1
        if (slash and not step_text.isdigit()) or step < 1:
            return None
        if span in ("*", "?"):
            start, end = low, high
        else:
            left, dash, right = span.partition("-")
            found = _number(left, names, low)
            last = _number(right, names, low) if dash else found
            if found is None or last is None:
                return None
            start, end = found, high if slash and not dash else last
        if not low <= start <= end <= high:
            return None
        out.update(range(start, end + 1, step))
    return frozenset(out)


@lru_cache(maxsize=4096)
def runs_per_month(schedule: str) -> float | None:
    """Return how often a schedule runs in an average month, or ``None`` when it is not valid."""
    text = schedule.strip()
    if text.startswith(("TZ=", "CRON_TZ=")):
        text = text.partition(" ")[2].strip()
    fields = _MACROS.get(text.lower(), text).split()
    if len(fields) != 5:
        return None
    minutes, hours = _field(fields[0], 0, 59), _field(fields[1], 0, 23)
    days, months = _field(fields[2], 1, 31), _field(fields[3], 1, 12, _MONTHS)
    weekdays = _field(fields[4], 0, 7, _DAYS)
    if minutes is None or hours is None or days is None or months is None or weekdays is None:
        return None
    week = {d % 7 for d in weekdays}
    any_day, any_weekday = fields[2][0] in "*?", fields[4][0] in "*?"
    count = 0
    for month in months:
        for number in range(1, monthrange(_YEAR, month)[1] + 1):
            weekday = (date(_YEAR, month, 1) + timedelta(days=number - 1)).isoweekday() % 7
            by_date, by_week = number in days, weekday in week
            match = by_date and by_week if any_day or any_weekday else by_date or by_week
            count += match
    return count * len(minutes) * len(hours) / 12.0
