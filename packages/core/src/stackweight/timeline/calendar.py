"""When the plans of a group start and end during a simulation.

A plan says its times as the code does: five cron fields in a time zone, or one date. A
simulation counts seconds from its start. :class:`Agenda` lays the plans over it: what holds at
its first moment, because the last scheduled action before it still counts, and each
:class:`Turn` on the way. Days on which the clocks change have 23 or 25 hours: a time that does
not exist is taken as the moment the clocks jump past it, one that comes twice as the first.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from itertools import islice
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stackweight.errors import StackweightError
from stackweight.timeline.scaling import Plan, Unread

__all__ = [
    "MONDAY",
    "Agenda",
    "Clock",
    "Cron",
    "PlanError",
    "Turn",
    "agenda_of",
    "clock_of",
    "zone_of",
]

_MONTHS: Final = (
    *("jan", "feb", "mar", "apr", "may", "jun"),
    *("jul", "aug", "sep", "oct", "nov", "dec"),
)
_DAYS: Final = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_BACK_DAYS: Final = 400
"""How far back the last start of a plan is looked for: a bit more than a year."""
_MOST_TURNS: Final = 50_000
"""Most starts or ends of one plan: a month of one a minute."""


@dataclass(frozen=True, slots=True)
class Clock:
    """The date and time of a simulation's first second.

    Attributes:
        zero: The moment, with its time zone.
        dated: Whether someone gave the date. A plan for one date can't be placed without.
        zoned: Whether someone gave the time zone.
    """

    zero: datetime
    dated: bool = False
    zoned: bool = False

    @property
    def into_week(self) -> float:
        """Seconds from Monday 00:00, by the clock on the wall."""
        at = self.zero
        return at.weekday() * 86_400.0 + at.hour * 3600 + at.minute * 60 + at.second


MONDAY: Final = Clock(datetime(2026, 1, 5, tzinfo=UTC))
"""The start of a profile that doesn't say when it starts: a Monday, 00:00 UTC, in winter."""


class PlanError(StackweightError):
    """The times of a plan could not be read."""


def clock_of(starts: str | None, timezone: str | None) -> Clock:
    """Return the clock of a load profile.

    Args:
        starts: A date with or without a time, a time, or a day of the week with or without one.
            Monday at 00:00 when None.
        timezone: The zone its times are in; UTC when None.

    Raises:
        PlanError: When one of them can't be read.
    """
    zone = zone_of(timezone or "UTC")
    first = MONDAY.zero.replace(tzinfo=zone)
    zoned = timezone is not None
    words = (starts or "monday").strip().lower().split()
    if words and words[0][:3] in _DAYS and words[0].isalpha():
        first += timedelta(days=(_DAYS.index(words.pop(0)[:3]) - 1) % 7)
        words = words or ["00:00"]
    if len(words) == 1 and len(words[0]) in (4, 5) and ":" in words[0]:
        try:
            moment = time.fromisoformat(words[0].zfill(5))
        except ValueError:
            pass
        else:
            return Clock(first.replace(hour=moment.hour, minute=moment.minute), zoned=zoned)
    try:
        found = datetime.fromisoformat((starts or "").strip().replace("Z", "+00:00"))
    except ValueError:
        msg = f"{starts!r} is not a start such as 2026-11-27T06:00, friday 06:00 or 06:00"
        raise PlanError(msg) from None
    if found.tzinfo is not None:
        return Clock(found if timezone is None else found.astimezone(zone), True, True)
    return Clock(found.replace(tzinfo=zone), dated=True, zoned=zoned)


def zone_of(name: str) -> tzinfo:
    """Return a time zone by its IANA name.

    Raises:
        PlanError: When there is none of that name.
    """
    if name.upper() in ("", "UTC", "ETC/UTC", "GMT", "Z"):
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        msg = f"{name!r} is not a time zone such as Europe/Berlin"
        raise PlanError(msg) from None


def _number(text: str, names: Sequence[str], first: int) -> int:
    lowered = text.lower()[:3]
    if names and lowered in names:
        return names.index(lowered) + first
    if text.isascii() and text.isdigit() and len(text) < 4:
        return int(text)
    msg = f"{text!r} is not a figure of a cron line"
    raise PlanError(msg)


def _field(text: str, low: int, high: int, names: Sequence[str] = ()) -> frozenset[int]:
    """Read one field: figures, names, lists, ranges and steps."""
    out: set[int] = set()
    week = names is _DAYS
    for part in text.split(","):
        span, slash, every = part.partition("/")
        pace = _number(every, (), 0) if slash else 1
        if pace < 1:
            msg = f"{part!r} has a step of zero"
            raise PlanError(msg)
        if span in ("*", "?"):
            begin, end = low, 6 if week else high
        else:
            left, dash, right = span.partition("-")
            begin = _number(left, names, low)
            end = _number(right, names, low) if dash else (begin if not slash else high - week)
        wraps = week and 0 <= end < begin <= high  # over the end of the week, as fri-sun
        if not low <= begin <= high or end > high or (end < begin and not wraps):
            msg = f"{part!r} is outside {low} to {high}"
            raise PlanError(msg)
        end += 7 * wraps
        out.update(range(begin, end + 1, pace))
    return frozenset(n % 7 for n in out) if week else frozenset(out)


@dataclass(frozen=True, slots=True)
class Cron:
    """A line of five cron fields: minute, hour, day of the month, month, day of the week."""

    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    either: bool
    """Both kinds of days are limited, so a day of either kind counts."""

    @staticmethod
    def parse(text: str) -> Cron:
        """Read a line.

        Raises:
            PlanError: When it is not one.
        """
        fields = text.split()
        if len(fields) != 5:
            msg = f"{text!r} has {len(fields)} fields; a cron line has five"
            raise PlanError(msg)
        minute, hour, day, month, weekday = fields
        return Cron(
            tuple(sorted(_field(minute, 0, 59))),
            tuple(sorted(_field(hour, 0, 23))),
            _field(day, 1, 31),
            _field(month, 1, 12, _MONTHS),
            _field(weekday, 0, 7, _DAYS),
            day[0] not in "*?" and weekday[0] not in "*?",
        )

    def on(self, day: date) -> bool:
        """Whether it starts on ``day``."""
        if day.month not in self.months:
            return False
        by_date, by_week = day.day in self.days, day.isoweekday() % 7 in self.weekdays
        return by_date or by_week if self.either else by_date and by_week

    def _moments(self, day: date, zone: tzinfo) -> Iterator[datetime]:
        for hour in self.hours:
            for minute in self.minutes:
                local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
                yield local.astimezone(UTC)

    def between(self, begin: datetime, end: datetime, zone: tzinfo) -> Iterator[datetime]:
        """Yield its moments after ``begin`` up to ``end``, in order."""
        day, last = begin.astimezone(zone).date(), end.astimezone(zone).date()
        while day <= last:
            if self.on(day):
                yield from (m for m in self._moments(day, zone) if begin < m <= end)
            day += timedelta(days=1)

    def before(self, moment: datetime, zone: tzinfo) -> datetime | None:
        """Return its last moment up to ``moment``, or None when there was none for a year."""
        day = moment.astimezone(zone).date()
        for _ in range(_BACK_DAYS):
            if self.on(day):
                found = [m for m in self._moments(day, zone) if m <= moment]
                if found:
                    return max(found)
            day -= timedelta(days=1)
        return None


@dataclass(frozen=True, slots=True, order=True)
class Turn:
    """A plan starts or ends.

    Attributes:
        at: When, in seconds of the simulation.
        plan: The plan's position among those of the group.
        starts: Whether it starts.
    """

    at: float
    plan: int = field(compare=False)
    starts: bool = field(compare=True)


@dataclass(frozen=True, slots=True)
class Agenda:
    """The plans of one group over a simulation.

    Attributes:
        plans: The plans that can be followed.
        before: What happened before the first moment and still counts, in time order.
        turns: What happens after it, in time order; ends come before starts.
        unread: The plans that can't be followed, each with the reason.
        into_hour: Seconds from the last full hour to the simulation's second 0.
    """

    plans: tuple[Plan, ...] = ()
    before: tuple[Turn, ...] = ()
    turns: tuple[Turn, ...] = ()
    unread: tuple[Unread, ...] = ()
    into_hour: float = 0.0


def _dated(text: str, zone: tzinfo) -> datetime:
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        msg = f"{text!r} is not a date and time"
        raise PlanError(msg) from None
    return (found if found.tzinfo is not None else found.replace(tzinfo=zone)).astimezone(UTC)


def _spans(
    plan: Plan, begin: datetime, end: datetime
) -> Iterator[tuple[datetime, datetime | None]]:
    """Yield each stretch a plan holds: the last one that began by ``begin`` and those after."""
    zone = zone_of(plan.timezone)
    last_day = _dated(plan.until, zone) if plan.until and len(plan.until.split()) < 5 else None
    until = Cron.parse(plan.until) if plan.until and last_day is None else None

    def ends(start: datetime) -> datetime | None:
        if plan.lasts is not None:
            return start + timedelta(seconds=plan.lasts)
        if until is None:
            return last_day
        limit = start + timedelta(days=_BACK_DAYS)
        return next(until.between(start, limit, zone), limit)

    if plan.once:
        start = _dated(plan.once, zone)
        if start <= end:
            yield start, ends(start)
        return
    cron = Cron.parse(plan.cron)
    last = cron.before(begin, zone)
    if last is not None:
        yield last, ends(last)
    for start in islice(cron.between(begin, end, zone), _MOST_TURNS):
        yield start, ends(start)


def agenda_of(plans: Sequence[Plan], clock: Clock, begin: float, end: float) -> Agenda:
    """Lay ``plans`` over a simulation.

    Args:
        plans: The plans of a group.
        clock: The moment of the simulation's second 0.
        begin: Its first second, below 0 when it is warmed up.
        end: Its last second.
    """
    zero = clock.zero
    first, last = zero + timedelta(seconds=begin), zero + timedelta(seconds=end)
    kept: list[Plan] = []
    before: list[Turn] = []
    turns: list[Turn] = []
    unread: list[Unread] = []
    for plan in plans:
        found: list[Turn] = []
        number = len(kept)
        try:
            if plan.once and not clock.dated:
                msg = f"it is for {plan.once} and the load profile has no date (starts)"
                raise PlanError(msg)
            for start, stop in _spans(plan, first, last):
                found.append(Turn((start - zero).total_seconds(), number, starts=True))
                if stop is not None:
                    found.append(Turn((stop - zero).total_seconds(), number, starts=False))
        except (PlanError, OverflowError) as exc:
            unread.append(Unread(plan.label or plan.cron or plan.once, str(exc), plan.source))
            continue
        kept.append(plan)
        before += [t for t in found if t.at <= begin]
        turns += [t for t in found if begin < t.at <= end]
    return Agenda(tuple(kept), tuple(sorted(before)), tuple(sorted(turns)), tuple(unread),
                  clock.into_week % 3600)  # fmt: skip
