"""The range given for response times close to a limit."""

from __future__ import annotations

import math
import random
from dataclasses import replace

import pytest
from support.dispatch_simulator import Fleet
from support.dispatched import model_for
from support.modelled import model_of
from support.request_simulator import Machines, System, Work

from stackweight.timeline.certainty import Crowded, counted_from, drawn, limits_of, unsure_from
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
    # Whitt: 2 / (0.05 * sqrt(57,000)) is 17%, with the model's 8% 19%. Eight of ten gamma times
    # that vary so much are at most a quarter longer than the average of the queue, 95% of the time.
    assert entry.mean_high_ms / (entry.mean_ms or 1) == pytest.approx(1.23, abs=0.02)


def test_a_few_requests_say_little() -> None:
    """The largest of 20 exponential times differs a lot from one try to the next."""
    assert counted_from(20 / 600, 0.95) == pytest.approx(0.33, abs=0.01)
    assert counted_from(100.0, 0.95) < 0.01
    busy = Crowded(0.97, 100.0)
    narrow, wide = limits_of(50, 10, busy), limits_of(50, 10, busy, counted=0.3)
    assert 0 < wide[0] < narrow[0] < narrow[1] < wide[1]


def test_a_short_measurement_sees_one_queue() -> None:
    """Few and long requests: the queue stays as it is meanwhile, and its length is exponential."""
    low, high = Crowded(0.95, 1 / 50).ends(60.0)
    assert low == pytest.approx(-math.log(0.9), abs=0.01)
    assert high == pytest.approx(-math.log(0.1), abs=0.03)
    # Two servers with a queue each even it out.
    two = Crowded(0.95, 1 / 50, count=2).ends(60.0)
    assert low < two[0] < two[1] < high


def test_the_longest_queues_are_missing_from_most_measurements() -> None:
    """In a line everybody waits as long; on a shared CPU the work still makes a difference."""
    line, shared = Crowded(0.95, 1 / 50), Crowded(0.95, 1 / 50, varies=1.0)
    high = line.ends(60.0)[1]
    # The 95th percentile of an exponential wait is three times its average, that of an exponential
    # work times an exponential queue four times.
    assert line.ends(60.0, tail=True)[1] == pytest.approx(high / 3, rel=0.02)
    assert shared.ends(60.0, tail=True)[1] == pytest.approx(high * 3 / 4, rel=0.05)
    # A long one meets all of them.
    long = Crowded(0.9, 1000.0)
    assert long.ends(1e6, tail=True) == pytest.approx(long.ends(1e6), rel=0.01)


def test_a_long_measurement_varies_as_whitt_says() -> None:
    busy = Crowded(0.9, 1000.0)
    chance = 2 / (0.1 * math.sqrt(0.9 * 1000 * 600))
    assert busy.deviation() == pytest.approx(math.hypot(chance, 0.08), rel=0.01)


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


HASHED = Fleet((6,), cpus=2, algorithm="hash", clients=90, session=1e9)


@pytest.mark.parametrize(("instances", "clients"), [(2, 80), (6, 90), (10, 400)])
def test_another_draw_of_the_clients_fills_another_instance_more(
    instances: int, clients: int
) -> None:
    """The ends are those of clients that fall on the instances at random, counted."""
    fleet = Fleet((instances,), algorithm="hash", clients=clients, session=1e9)
    dice, most = random.Random(3), []
    for _ in range(4000):
        homes = [dice.randrange(instances) for _ in range(clients)]
        most.append(max(homes.count(n) for n in range(instances)) / clients * instances)
    most.sort()
    usual = sum(most) / len(most)
    found = drawn(model_for(fleet, 1.0), 0, instances, 0.8 * usual)
    assert found is not None
    assert found[0] == pytest.approx(0.8 * most[400], rel=0.05)
    assert found[1] == pytest.approx(0.8 * most[3600], rel=0.05)


def test_clients_that_come_and_go_are_no_draw() -> None:
    for fleet in (
        Fleet((6,), algorithm="round_robin", clients=90, session=20.0),
        Fleet((6,), algorithm="hash"),
        Fleet((6,), algorithm="round_robin"),
    ):
        assert drawn(model_for(fleet, 1.0), 0, 6, 0.9) is None
    assert unsure_from(model_for(HASHED, 1.0), 0, 6) < 0.8


def test_a_draw_over_the_limit_makes_a_queue_that_grows() -> None:
    """With 4% too much work the line grows for ten minutes and is 12 s long on average."""
    usual = Crowded(0.9, 40.0, 1.6)
    low, high = replace(usual, draws=(0.77, 1.04)).ends()
    waits = 1.6 / 40 / (1 - 0.9)
    assert high * waits == pytest.approx(0.04 * 600 / 2, rel=0.15)
    assert low < usual.ends()[0]
    assert replace(usual, draws=(0.9, 0.9)).ends() == pytest.approx(usual.ends())


def test_the_range_of_hashed_clients_holds_their_draws() -> None:
    """Forty draws of ten minutes had 95th percentiles of 0.4 to 13.5 s between the first and the
    last tenth of them; a single figure of 0.46 s hid that."""
    fleet = Fleet((6,), cpus=8, limit=2, varies=1.5, algorithm="hash", clients=90, session=1e9)
    model = model_for(fleet, 166.0)
    run = simulate(model, Curve(60.0, [1.0] * 30, repeats=False))
    action = series_of(model, run, Curve(60.0, [1.0] * 30, repeats=False), "steady").actions[0]
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    assert action.p95_low_ms[-1] < 410
    assert action.p95_high_ms[-1] > 3000
