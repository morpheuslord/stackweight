"""The range given for response times close to a limit."""

from __future__ import annotations

import pytest
from support.modelled import model_of
from support.request_simulator import Machines, System, Work

from stackweight.timeline.certainty import Crowded, counted_from, limits_of
from stackweight.timeline.profiles import Curve
from stackweight.timeline.result import series_of
from stackweight.timeline.simulate import simulate
from stackweight.timeline.steady import steady_latency


def one_machine(rate: float) -> System:
    return System({"a": Machines(1, 1)}, [(1.0, [Work("a", 0.01)])], lambda _: rate, rate, 100)


def test_a_quiet_system_has_one_figure() -> None:
    entry = steady_latency(model_of(one_machine(70), 70), [70.0], "average")[0]
    assert entry.certain
    assert entry.mean_low_ms is None


def test_a_nearly_full_one_has_a_range_around_it() -> None:
    entry = steady_latency(model_of(one_machine(95), 95), [95.0], "average")[0]
    assert not entry.certain
    assert entry.mean_low_ms is not None
    assert entry.mean_high_ms is not None
    assert entry.idle_ms < entry.mean_low_ms < (entry.mean_ms or 0) < entry.mean_high_ms
    # Whitt: 2 / (0.05 * sqrt(57,000)) is 17%, with the model's 8% 19%; 1.28 of them is a
    # quarter up and a fifth down.
    assert entry.mean_high_ms / (entry.mean_ms or 1) == pytest.approx(1.26, abs=0.02)


def test_a_few_requests_say_little() -> None:
    """The largest of 20 exponential times differs a lot from one try to the next."""
    assert counted_from(20 / 600, 0.95) == pytest.approx(0.33, abs=0.01)
    assert counted_from(100.0, 0.95) < 0.01
    busy = Crowded(0.97, 100.0)
    narrow, wide = limits_of(50, 10, busy), limits_of(50, 10, busy, counted=0.3)
    assert 0 < wide[0] < narrow[0] < narrow[1] < wide[1]


def test_the_range_grows_with_the_load_and_shrinks_with_the_time() -> None:
    calm, busy = Crowded(0.86, 100.0), Crowded(0.97, 100.0)
    assert calm.deviation() < busy.deviation() < busy.deviation(60.0)
    low, high = limits_of(50.0, 50.0, busy)
    assert low == high == 50.0, "what does not queue is certain"


def test_only_the_busy_part_of_a_day_has_a_range() -> None:
    model = model_of(one_machine(50), 50)
    curve = Curve(60.0, [1.0] * 10 + [1.85] * 10 + [1.0] * 10, False)
    action = series_of(model, simulate(model, curve), curve, "points").actions[0]
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    assert action.p95_low_ms[5] == action.p95_ms[5] == action.p95_high_ms[5]
    assert action.p95_low_ms[18] < action.p95_ms[18] < action.p95_high_ms[18]


def test_a_load_that_is_busy_all_the_time_has_a_range_all_the_time() -> None:
    """The quietest step of a steady profile is no measure of what a request takes at rest."""
    model = model_of(one_machine(92), 92)
    curve = Curve(60.0, [1.0] * 20, False)
    action = series_of(model, simulate(model, curve), curve, "steady").actions[0]
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    assert action.p95_low_ms[9] < 0.9 * action.p95_ms[9] < action.p95_ms[9]
    assert action.p95_high_ms[9] > 1.1 * action.p95_ms[9]
