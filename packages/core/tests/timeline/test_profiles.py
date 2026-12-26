"""Load profiles: shapes, their averages, and reading them from text and CSV."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from stackweight.timeline.profiles import (
    ProfileError,
    curve_of,
    parse_profile,
    points_from_csv,
)
from stackweight.timeline.schema import LoadProfileDef, ShapeDef


@given(st.floats(1.1, 12), st.floats(0, 0.9), st.floats(0, 24))
def test_a_day_averages_one_and_reaches_its_peak(peak: float, trough: float, hour: float) -> None:
    curve = curve_of(ShapeDef(kind="day", peak=peak, trough=trough, peak_hour=hour))
    assert curve.mean == pytest.approx(1, abs=2e-3)
    assert curve.peak == pytest.approx(peak, rel=0.02)
    assert trough - 1e-9 <= min(curve.values) < 1
    assert curve.repeats
    assert curve.duration_s == 86400


def test_a_day_uses_the_time_profile_or_the_peak_factor() -> None:
    hours = [0.5] * 12 + [1.5] * 12
    curve = curve_of(ShapeDef(kind="day"), hours=hours)
    assert curve.values[0] == 0.5
    assert curve.values[-1] == 1.5
    assert curve_of(ShapeDef(kind="day"), peak_factor=3).peak == pytest.approx(3, rel=0.01)


def test_a_week_follows_its_days() -> None:
    days = [1.2, 1.2, 1.2, 1.2, 1.2, 0.5, 0.5]
    curve = curve_of(ShapeDef(kind="week", days=days, hours=[1.0] * 24))
    per_day = len(curve.values) // 7
    assert curve.mean == pytest.approx(1)
    assert curve.values[per_day // 2] == pytest.approx(1.2)
    assert curve.values[-per_day // 2] == pytest.approx(0.5)


def test_a_spike_goes_up_stays_and_comes_back() -> None:
    curve = curve_of(ShapeDef(kind="spike", to=5, at=600, rise=60, hold=1200, fall=60))
    at = [curve.values[int(t / curve.step_s)] for t in (300, 1200, 2400)]
    assert at == pytest.approx([1, 5, 1])
    assert not curve.repeats
    assert curve.step_s <= 10


def test_a_launch_fades_by_half() -> None:
    curve = curve_of(ShapeDef(kind="launch", to=9, at=0, rise=1, half_life=3600))
    assert curve.values[int(3600 / curve.step_s)] == pytest.approx(5, abs=0.1)


def test_a_ramp_on_a_day_curve_multiplies() -> None:
    shape = ShapeDef(kind="ramp", to=2, at=0, rise=1, on_day=True, hours=[1.0] * 24, duration=7200)
    assert curve_of(shape).values[-1] == pytest.approx(2)


def test_points_are_joined_and_requests_per_minute_are_absolute() -> None:
    shape = ShapeDef(kind="points", points=[(0, 60), (60, 120)], unit="requests_per_minute")
    curve = curve_of(shape)
    assert curve.absolute
    assert curve.mean == pytest.approx(1.5)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"kind": "spike"}, "needs 'to'"),
        ({"kind": "day", "peak": 0.5}, "above 1"),
        ({"kind": "day", "trough": 1.0}, "below 1"),
        ({"kind": "day", "hours": [1.0] * 23}, "24 values"),
        ({"kind": "day", "hours": [2.0] * 24}, "average 1"),
        ({"kind": "day", "days": [1.0] * 7}, "kind 'week'"),
        ({"kind": "steady", "points": [(0, 1), (1, 1)]}, "kind 'points'"),
        ({"kind": "points", "points": [(5, 1), (1, 1)]}, "time order"),
        ({"kind": "points", "points": [(0, -1), (1, 1)]}, "zero or more"),
        ({"kind": "steady", "duration": "90d"}, "31 days"),
        ({"kind": "steady", "step": 0.01}, "100ms"),
        ({"kind": "steady", "duration": "soon"}, "duration"),
        ({"kind": "steady", "duration": True}, "duration"),
    ],
)
def test_impossible_shapes_are_refused(fields: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ShapeDef.model_validate(fields)


def test_a_profile_on_one_line() -> None:
    found = parse_profile("spike:to=5, rise=2m, hold=30m")
    assert (found.kind, found.to, found.rise, found.hold) == ("spike", 5, 120, 1800)
    assert parse_profile("day") == LoadProfileDef(kind="day")
    assert parse_profile("ramp:to=3,over=1h,on_day=true").rise == 3600


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("wave", "kind"),
        ("spike:to", "not a setting"),
        ("spike:to=5,points=1", "definition file"),
        ("spike:to=5,color=red", "color"),
        ("spike:to=-1", "to"),
    ],
)
def test_a_wrong_line_says_what_is_wrong(text: str, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        parse_profile(text)


def test_csv_with_dates_and_named_columns() -> None:
    text = "host,time,requests\na,2026-12-01T10:01:00Z,120\na,2026-12-01T10:00:00Z,60\n"
    assert points_from_csv(text) == [(0, 60), (60, 120)]


def test_csv_of_plain_minutes_and_repeated_times() -> None:
    assert points_from_csv("0,10\n1,20\n1,5\n\n# note\n2,30\n") == [(0, 10), (60, 25), (120, 30)]
    assert points_from_csv("1764547200,1\n1764547260,2\n") == [(0, 1), (60, 2)]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "no rows"),
        ("0,1\n", "two different times"),
        ("0,1\n1\n", "line 2"),
        ("0,1\n1,-4\n", "zero or more"),
        ("0,1\n1,many\n1,2\n", "not a number"),
        ("0,1\nnoon,3\n", "not a time"),
        ("0,nan\n1,2\n", "zero or more"),
        ("time,requests\n" + "\n".join(f"{i},1" for i in range(20_001)), "at most"),
    ],
)
def test_a_csv_that_cannot_be_read_names_the_line(text: str, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        points_from_csv(text)


def test_a_day_that_is_described_wins_over_the_hours_of_the_definitions() -> None:
    hours = [0.5] * 12 + [1.5] * 12
    told = LoadProfileDef.model_validate({"kind": "day", "peak": 3, "trough": 0.2, "peak_hour": 9})
    curve = curve_of(told, hours=hours)
    assert curve.peak == pytest.approx(3, rel=1e-3)
    assert min(curve.values) == pytest.approx(0.2, rel=0.01)
    assert curve.values.index(curve.peak) * curve.step_s == pytest.approx(9 * 3600, abs=120)
    assert curve_of(LoadProfileDef(kind="day"), hours=hours).peak == 1.5
