"""Turning a load profile into one multiplier per simulated step.

A multiplier is the load as a multiple of the average the drivers give. The built-in day curve
is ``trough + (peak - trough) * ((1 + cos) / 2) ** k``, with ``k`` chosen so the day averages
exactly 1: a day with this peak and this trough then has the same number of requests as the
drivers say.
"""

from __future__ import annotations

import csv
import io
import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import pairwise
from typing import Final

from stackweight.errors import StackweightError
from stackweight.timeline.schema import (
    MAX_POINTS,
    LoadProfileDef,
    PointsUnit,
    ShapeDef,
)

__all__ = [
    "DAY_S",
    "Curve",
    "ProfileError",
    "curve_of",
    "parse_profile",
    "points_from_csv",
    "sharpness",
]

DAY_S: Final = 86_400.0
WEEK_S: Final = 7 * DAY_S
_DEFAULT_PEAK: Final = 2.0
_STEPS: Final = 1440
_LONG_STEPS: Final = 5040
_MAX_STEPS: Final = 20_000
_SAMPLES: Final = 4
"""Moments at which a step looks at its profile, at the least."""
_FINE_S: Final = 20.0
"""How far these are apart in a long step, at the most."""


class ProfileError(StackweightError):
    """A load profile could not be read."""


@dataclass(frozen=True, slots=True)
class Curve:
    """A load profile laid out in steps.

    Attributes:
        step_s: Length of a step.
        values: The multiplier of each step, averaged over the step.
        repeats: Whether it starts again when it ends.
        absolute: The figures are requests per second instead of multipliers.
        offset_s: Seconds from Monday 00:00 to its start, by the clock on the wall.
        inside: The multipliers within each step, in equal parts, where a step is long enough to
            be played in parts.
    """

    step_s: float
    values: list[float]
    repeats: bool
    absolute: bool = False
    offset_s: float = 0.0
    inside: tuple[tuple[float, ...], ...] = ()

    @property
    def duration_s(self) -> float:
        """The time it covers."""
        return self.step_s * len(self.values)

    @property
    def mean(self) -> float:
        """The average figure."""
        return math.fsum(self.values) / len(self.values) if self.values else 0.0

    @property
    def peak(self) -> float:
        """The largest figure."""
        return max(self.values, default=0.0)

    def over(self, total: float) -> Curve:
        """Return a curve of requests a second as one of multiples of this many."""
        inside = tuple(tuple(v / total for v in row) for row in self.inside)
        values = [v / total for v in self.values]
        return replace(self, values=values, inside=inside, absolute=False)

    def until(self, second: float) -> Curve:
        """Return its steps that begin before a second."""
        count = max(math.ceil(second / self.step_s), 1)
        return replace(self, values=self.values[:count], inside=self.inside[:count])

    def halved(self) -> Curve:
        """Return the curve with two steps, of an even number, in one."""
        first, second = self.values[::2], self.values[1::2]
        rows = self.inside or tuple((v,) for v in self.values)
        return replace(
            self,
            step_s=self.step_s * 2,
            values=[(a + b) / 2 for a, b in zip(first, second, strict=True)],
            inside=tuple(a + b for a, b in zip(rows[::2], rows[1::2], strict=True)),
        )


def _power_mean(k: float) -> float:
    """Return the average over a turn of ``((1 + cos x) / 2) ** k``."""
    return math.exp(math.lgamma(k + 0.5) - math.lgamma(k + 1)) / math.sqrt(math.pi)


def sharpness(peak: float, trough: float) -> float:
    """Return the ``k`` that makes the day curve average 1.

    Args:
        peak: The highest multiplier, above 1.
        trough: The lowest, below 1.
    """
    wanted = (1 - trough) / (peak - trough)
    low, high = 0.0, 1.0
    while _power_mean(high) > wanted:
        high *= 2
    for _ in range(80):
        middle = (low + high) / 2
        if _power_mean(middle) > wanted:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _joined(points: Sequence[tuple[float, float]]) -> Callable[[float], float]:
    """Return a function that joins ``points`` with straight lines and stays level outside."""
    times = [t for t, _ in points]

    def at(t: float) -> float:
        i = bisect_right(times, t)
        if i == 0:
            return points[0][1]
        if i == len(points):
            return points[-1][1]
        (t0, v0), (t1, v1) = points[i - 1], points[i]
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)

    return at


def _day(shape: ShapeDef, hours: Sequence[float] | None, peak: float) -> Callable[[float], float]:
    if shape.model_fields_set & {"peak", "trough", "peak_hour"}:
        hours = None  # a day that is described wins over the hours of the definitions
    hours = shape.hours or hours
    if hours is not None:
        flat = list(hours)
        return lambda t: flat[int(t % DAY_S // 3600)]
    top = shape.peak or max(peak, 1.0001)
    k = sharpness(top, shape.trough)
    middle = shape.peak_hour * 3600

    def at(t: float) -> float:
        turn = (1 + math.cos(2 * math.pi * (t - middle) / DAY_S)) / 2
        return float(shape.trough + (top - shape.trough) * turn**k)

    return at


def _later(curve: Callable[[float], float], offset: float) -> Callable[[float], float]:
    """Return a curve of a day or a week for a profile that starts ``offset`` seconds into it."""
    if offset == 0:
        return curve

    def at(t: float) -> float:
        return curve(t + offset)

    return at


def _steady(_t: float) -> float:
    return 1.0


def _week(shape: ShapeDef, day: Callable[[float], float]) -> Callable[[float], float]:
    """Return a curve that repeats ``day`` with each weekday's own share."""
    days = shape.days or [1.0] * 7

    def at(t: float) -> float:
        return day(t) * days[int(t % WEEK_S // DAY_S)]

    return at


def _product(
    first: Callable[[float], float], second: Callable[[float], float]
) -> Callable[[float], float]:
    def at(t: float) -> float:
        return first(t) * second(t)

    return at


def _event(shape: ShapeDef) -> tuple[Callable[[float], float], float, float]:
    """Return the curve of a spike, a ramp or a launch, its length and its quickest change."""
    top = shape.to if shape.to is not None else shape.begin
    begin, at = shape.begin, shape.at
    up = at + max(shape.rise, 1e-9)
    quickest = max(shape.rise, 1.0)
    if shape.kind == "launch":
        head = _joined([(0, begin), (at, begin), (up, top)] if at > 0 else [(0, begin), (up, top)])

        def fading(t: float) -> float:
            if t <= up:
                return head(t)
            return float(begin + (top - begin) * 0.5 ** ((t - up) / shape.half_life))

        return fading, up + 6 * shape.half_life, quickest
    points = [(0.0, begin), (at, begin), (up, top)] if at > 0 else [(0.0, begin), (up, top)]
    if shape.kind == "ramp":
        return _joined(points), up + max(3600.0, shape.hold), quickest
    down = up + shape.hold
    points += [(down, top), (down + max(shape.fall, 1e-9), begin)]
    after = max(1800.0, shape.hold / 2)
    return _joined(points), down + shape.fall + after, min(quickest, max(shape.fall, 1.0))


def curve_of(
    shape: ShapeDef,
    *,
    hours: Sequence[float] | None = None,
    peak_factor: float | None = None,
    duration_s: float | None = None,
    step_s: float | None = None,
    offset_s: float = 0.0,
) -> Curve:
    """Lay ``shape`` out in steps.

    Args:
        shape: The profile.
        hours: The definition's 24 hourly multipliers, used by ``day``, ``week`` and
            ``on_day`` when the shape has none of its own.
        peak_factor: The peak of a day when neither the shape nor ``hours`` says.
        duration_s: Length to lay out, for an action that joins another profile.
        step_s: Step length, for the same.
        offset_s: Seconds from Monday 00:00 to the start, which days and weeks go by.
    """
    peak = peak_factor if peak_factor is not None and peak_factor > 1 else _DEFAULT_PEAK
    quickest = 3600.0
    repeats = shape.kind in ("steady", "day", "week") if shape.repeats is None else shape.repeats
    absolute = False
    at: Callable[[float], float]
    if shape.kind == "steady":
        at, natural = _steady, 3600.0
    elif shape.kind == "day":
        at, natural = _later(_day(shape, hours, peak), offset_s), DAY_S
    elif shape.kind == "week":
        at, natural = _later(_week(shape, _day(shape, hours, peak)), offset_s), WEEK_S
    elif shape.kind == "points":
        points = shape.points or []
        scale = 1 / 60 if shape.unit == "requests_per_minute" else 1.0
        absolute = shape.unit != "multiplier"
        start = points[0][0]
        at = _joined([(t - start, v * scale) for t, v in points])
        natural = points[-1][0] - start
        quickest = min(b[0] - a[0] for a, b in pairwise(points))
    else:
        at, natural, quickest = _event(shape)
        if shape.on_day:
            at = _product(at, _later(_day(shape, hours, peak), offset_s))
    length = duration_s or shape.duration or natural
    step = step_s or shape.step or _step(length, quickest)
    count = max(1, min(_MAX_STEPS, round(length / step)))
    step = length / count
    samples = max(_SAMPLES, math.ceil(step / _FINE_S - 1e-9))
    inside = tuple(
        tuple(at((i + (j + 0.5) / samples) * step) for j in range(samples)) for i in range(count)
    )
    values = [sum(row) / samples for row in inside]
    return Curve(step, values, repeats, absolute, offset_s, inside if step > _FINE_S else ())


def _step(length: float, quickest: float) -> float:
    """Pick a step: short enough for the quickest change, few enough to be fast."""
    usual = length / (_STEPS if length <= DAY_S else _LONG_STEPS)
    nice = min(usual, 60.0) if length <= DAY_S else usual
    return max(min(nice, max(quickest / 6, 1.0)), length / _MAX_STEPS)


_TIME_NAMES: Final = ("time", "timestamp", "date", "minute", "_time", "period")
_VALUE_NAMES: Final = ("requests", "requests_per_minute", "rpm", "value", "count", "sum", "hits")


def _moment(text: str, row: int) -> tuple[float, bool]:
    """Read a time; the second value says whether it was a date."""
    text = text.strip()
    try:
        return float(text), False
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp(), True
    except ValueError:
        msg = f"line {row}: {text!r} is not a time (use 2026-12-01T18:00:00Z or a number)"
        raise ProfileError(msg) from None


def _column(header: Sequence[str], names: Sequence[str], fallback: int) -> int:
    lowered = [h.strip().lower() for h in header]
    for name in names:
        if name in lowered:
            return lowered.index(name)
    return fallback


def points_from_csv(
    text: str, unit: PointsUnit = "requests_per_minute"
) -> list[tuple[float, float]]:
    """Read a profile from CSV: a time column and a figure column.

    Args:
        text: The file. A header line is optional; known names (``time``, ``timestamp``,
            ``requests`` ...) choose the columns, else the first two are used. Times are ISO
            dates, Unix seconds, or plain numbers: minutes when they start under 1,000,000
            and figures are per minute, else seconds.
        unit: What the figures are; only used to tell minutes from seconds.

    Returns:
        ``(seconds from the first row, figure)`` in time order.

    Raises:
        ProfileError: When a line cannot be read, naming the line.
    """
    try:
        rows = [
            (number, row)
            for number, row in enumerate(csv.reader(io.StringIO(text)), start=1)
            if any(cell.strip() for cell in row) and not row[0].lstrip().startswith("#")
        ]
    except csv.Error as exc:
        msg = f"it is not a CSV file: {exc}"
        raise ProfileError(msg) from None
    if not rows:
        msg = "the file has no rows"
        raise ProfileError(msg)
    time_at, value_at = 0, 1
    first = rows[0][1]
    try:
        float(first[-1])
    except ValueError:
        time_at = _column(first, _TIME_NAMES, 0)
        value_at = _column(first, _VALUE_NAMES, 1 if time_at == 0 else 0)
        rows = rows[1:]
    if len(rows) > MAX_POINTS:
        msg = f"the file has {len(rows)} rows; at most {MAX_POINTS} are read"
        raise ProfileError(msg)
    found: dict[float, float] = {}
    dated = False
    for number, row in rows:
        if len(row) <= max(time_at, value_at):
            msg = f"line {number}: needs a time and a figure"
            raise ProfileError(msg)
        moment, is_date = _moment(row[time_at], number)
        dated = dated or is_date
        try:
            value = float(row[value_at].strip() or 0)
        except ValueError:
            msg = f"line {number}: {row[value_at]!r} is not a number"
            raise ProfileError(msg) from None
        if value < 0 or not math.isfinite(value):
            msg = f"line {number}: a figure is zero or more"
            raise ProfileError(msg)
        found[moment] = found.get(moment, 0.0) + value
    if len(found) < 2:
        msg = "the file needs at least two different times"
        raise ProfileError(msg)
    times = sorted(found)
    minutes = not dated and unit == "requests_per_minute" and times[0] < 1_000_000
    scale = 60.0 if minutes else 1.0
    return [((t - times[0]) * scale, found[t]) for t in times]


def parse_profile(text: str) -> LoadProfileDef:
    """Read a profile written on one line, such as ``spike:to=5,rise=2m,hold=30m``.

    Raises:
        ProfileError: When it is not a known kind or a setting is wrong.
    """
    kind, _, rest = text.strip().partition(":")
    fields: dict[str, object] = {"kind": kind.strip()}
    for piece in filter(None, (p.strip() for p in rest.split(","))):
        name, equals, value = piece.partition("=")
        name = name.strip()
        if not equals or name in ("points", "hours", "days", "per_action", "events", "cold_cache"):
            msg = f"{piece!r} is not a setting such as to=5; use a definition file for lists"
            raise ProfileError(msg)
        fields["rise" if name == "over" else name] = _plain(value.strip())
    try:
        return LoadProfileDef.model_validate(fields)
    except ValueError as exc:
        errors = getattr(exc, "errors", None)
        first = errors(include_url=False)[0] if errors is not None else None
        if first is None:
            raise ProfileError(str(exc)) from None
        where = ".".join(str(p) for p in first["loc"])
        message = str(first["msg"]).removeprefix("Value error, ")
        raise ProfileError(f"{where}: {message}" if where else message) from None


def _plain(value: str) -> object:
    if value in ("true", "false"):
        return value == "true"
    try:
        return float(value)
    except ValueError:
        return value
