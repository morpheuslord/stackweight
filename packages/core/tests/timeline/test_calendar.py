"""Plans by the clock: cron lines, time zones, days on which the clocks change."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stackweight.timeline.calendar import MONDAY, Clock, Cron, PlanError, agenda_of, clock_of
from stackweight.timeline.scaling import Plan

DAY = 86_400.0


@pytest.mark.parametrize(
    ("line", "days"),
    [
        ("0 8 * * 1-5", [0, 1, 2, 3, 4]),
        ("0 8 * * MON-FRI", [0, 1, 2, 3, 4]),
        ("0 8 * * fri-sun", [4, 5, 6]),
        ("0 8 * * 0", [6]),
        ("0 8 * * 7", [6]),
        ("0 8 * * */2", [1, 3, 5, 6]),  # 0, 2, 4 and 6 are Sunday, Tuesday, Thursday, Saturday
        ("0 8 6 * *", [1]),
        ("0 8 6 * 5", [1, 4]),  # either the 6th or a Friday
        ("0 8 ? jan *", [0, 1, 2, 3, 4, 5, 6]),
        ("0 8 * feb,mar *", []),
    ],
)
def test_the_days_of_a_line(line: str, days: list[int]) -> None:
    cron, monday = Cron.parse(line), date(2026, 1, 5)
    assert [n for n in range(7) if cron.on(monday + timedelta(days=n))] == days


def test_minutes_and_hours_take_lists_ranges_and_steps() -> None:
    cron = Cron.parse("10-30/10,45 6,18 * * *")
    assert (cron.minutes, cron.hours) == ((10, 20, 30, 45), (6, 18))
    assert Cron.parse("5/20 * * * *").minutes == (5, 25, 45)


@pytest.mark.parametrize(
    "line", ["", "* * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8",
             "*/0 * * * *", "5-3 * * * *", "a * * * *", "0 8 * * 1-9", "-1 * * * *"],
)  # fmt: skip
def test_what_is_no_cron_line_is_refused(line: str) -> None:
    with pytest.raises(PlanError):
        Cron.parse(line)


def _starts(plan: Plan, clock: Clock, days: float) -> list[float]:
    found = agenda_of([plan], clock, 0.0, days * DAY)
    return [t.at / 3600 for t in found.turns if t.starts]


def test_a_time_zone_keeps_its_wall_clock_when_the_clocks_change() -> None:
    # Germany goes from UTC+1 to UTC+2 on 29 March 2026.
    clock = Clock(datetime(2026, 3, 28, tzinfo=UTC), dated=True)
    plan = Plan(cron="0 8 * * *", timezone="Europe/Berlin", min=5)
    assert _starts(plan, clock, 2) == [7, 24 + 6]


def test_a_time_that_does_not_exist_comes_when_the_clocks_have_jumped() -> None:
    clock = Clock(datetime(2026, 3, 29, tzinfo=UTC), dated=True)
    plan = Plan(cron="30 2 * * *", timezone="Europe/Berlin", min=5)
    assert _starts(plan, clock, 1) == [1.5], "02:30 is 03:30 that day, 01:30 UTC"


def test_a_time_that_comes_twice_counts_once() -> None:
    clock = Clock(datetime(2026, 10, 25, tzinfo=ZoneInfo("Europe/Berlin")), dated=True)
    plan = Plan(cron="30 2 * * *", timezone="Europe/Berlin", min=5)
    assert _starts(plan, clock, 1.0) == [2.5]


def test_what_was_set_before_the_start_still_holds() -> None:
    evening = Plan(cron="0 20 * * *", min=2, max=4)
    morning = Plan(cron="0 7 * * 1-5", min=10, max=20)
    found = agenda_of([morning, evening], MONDAY, 0.0, DAY)
    assert [(t.at / 3600, t.plan) for t in found.before] == [(-65, 0), (-4, 1)]
    assert [(t.at / 3600, t.plan) for t in found.turns] == [(7, 0), (20, 1)]


def test_a_plan_with_an_end_holds_over_midnight() -> None:
    night = Plan(cron="0 22 * * *", until="0 6 * * *", min=5)
    found = agenda_of([night], MONDAY, 0.0, DAY)
    assert [(t.at / 3600, t.starts) for t in (*found.before, *found.turns)] == [
        (-2, True), (6, False), (22, True),
    ]  # fmt: skip


def test_a_plan_for_one_day_needs_a_date() -> None:
    sale = Plan(once="2026-11-27T06:00", until="2026-11-27T22:00", min=20, max=40, label="sale")
    left_out = agenda_of([sale], MONDAY, 0.0, DAY)
    assert not left_out.turns
    assert "no date" in left_out.unread[0].why
    found = agenda_of([sale], clock_of("2026-11-27", None), 0.0, DAY)
    assert [(t.at / 3600, t.starts) for t in found.turns] == [(6, True), (22, False)]


def test_a_plan_that_can_not_be_read_leaves_the_others() -> None:
    wrong = Plan(cron="every day", min=1, label="odd")
    abroad = Plan(cron="0 8 * * *", timezone="Mars/Base", min=1)
    right = Plan(cron="0 8 * * *", min=3)
    found = agenda_of([wrong, abroad, right], MONDAY, 0.0, DAY)
    assert [u.what for u in found.unread] == ["odd", "0 8 * * *"]
    assert [found.plans[t.plan].min for t in found.turns] == [3]


@pytest.mark.parametrize(
    ("starts", "zone", "into_week", "dated"),
    [
        (None, None, 0, False),
        ("friday", None, 4 * 24, False),
        ("fri 06:30", "Europe/Berlin", 4 * 24 + 6.5, False),
        ("18:00", None, 18, False),
        ("2026-11-27", "Asia/Kolkata", 4 * 24, True),
        ("2026-11-27T06:00", None, 4 * 24 + 6, True),
        ("2026-11-27T06:00Z", "Europe/Berlin", 4 * 24 + 7, True),
    ],
)
def test_a_start(starts: str | None, zone: str | None, into_week: float, dated: bool) -> None:
    clock = clock_of(starts, zone)
    assert (clock.into_week / 3600, clock.dated) == (into_week, dated)


@pytest.mark.parametrize("starts", ["someday", "25:00", "friday 6", "2026-13-01"])
def test_what_is_no_start_is_refused(starts: str) -> None:
    with pytest.raises(PlanError):
        clock_of(starts, None)


@given(
    st.integers(0, 59), st.integers(0, 23), st.integers(0, 6), st.integers(0, 300),
    st.sampled_from(["UTC", "Europe/Berlin", "Asia/Kolkata", "America/New_York"]),
)  # fmt: skip
def test_every_moment_reads_as_the_line_says(
    minute: int, hour: int, weekday: int, day: int, zone: str
) -> None:
    begin = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=day)
    place = ZoneInfo(zone)
    found = list(Cron.parse(f"{minute} {hour} * * {weekday}").between(
        begin, begin + timedelta(days=14), place))  # fmt: skip
    assert found == sorted(found)
    assert 1 <= len(found) <= 3
    for moment in found:
        local = moment.astimezone(place)
        assert local.isoweekday() % 7 == weekday
        assert local.minute == minute or hour in (1, 2, 3)
        assert local.hour == hour or hour == 2, "only a time in the gap moves"
        last = Cron.parse(f"{minute} {hour} * * {weekday}").before(moment, place)
        assert last == moment
