"""The queueing formulas against textbook figures and exact special cases."""

import itertools
import math
from functools import partial

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.timeline.queueing import (
    Workers,
    crowd_behind,
    departing,
    erlang_b,
    erlang_c,
    in_system,
    merged,
    queue_wait,
    settle,
    wait_scv,
)
from stackweight.timeline.system import Left, _alike
from stackweight.timeline.uneven import finished, phases


def test_erlang_formulas_match_the_textbook() -> None:
    # 10 servers offered 8 erlangs: B = 0.1217, C = 0.4092 (standard Erlang tables).
    assert erlang_b(10, 8.0) == pytest.approx(0.12166, abs=1e-5)
    assert erlang_c(10, 0.8) == pytest.approx(0.40918, abs=1e-4)
    assert erlang_c(1, 0.7) == pytest.approx(0.7)


@given(st.integers(1, 64), st.floats(0.01, 0.98))
def test_waiting_chance_grows_with_load_and_falls_with_servers(servers: int, use: float) -> None:
    here = erlang_c(servers, use)
    assert 0 <= here <= 1
    assert erlang_c(servers, min(use + 0.01, 0.999)) >= here - 1e-12
    assert erlang_c(servers + 1, use) <= here + 1e-9


def test_one_server_waits_as_mg1() -> None:
    # Pollaczek and Khinchine: W = p / (1 - p) * S * (1 + Cs²) / 2.
    for scv in (0.0, 1.0, 4.0):
        wait = queue_wait(1, 10.0, 0.8, 1.0, scv)
        assert wait.mean == pytest.approx(0.8 / 0.2 * 10 * (1 + scv) / 2, rel=1e-6)


def test_a_full_queue_has_no_wait_to_report() -> None:
    with pytest.raises(ValueError, match="no steady state"):
        queue_wait(2, 1.0, 1.0)
    assert queue_wait(2, 1.0, 0.0).mean == 0


def test_little_law_ties_length_and_wait() -> None:
    servers, use, service = 4, 0.85, 0.02
    arriving = use * servers / service
    wait = queue_wait(servers, service, use).mean
    assert in_system(servers, use) == pytest.approx(arriving * (wait + service), rel=1e-6)


def test_waits_vary_as_in_an_mg1_queue() -> None:
    # Exact for one server: E[W²] of those that wait, by Takács, with gamma work.
    for use in (0.5, 0.9):
        assert wait_scv(use, 1.0) == pytest.approx(1.0)
        for scv in (0.25, 2.25):
            mean = (1 + scv) / 2 / (1 - use)
            third = (1 + scv) * (1 + 2 * scv)
            square = 2 * (use * mean) ** 2 + use * third / 3 / (1 - use)
            exact = square / use / (mean * mean) - 1
            assert wait_scv(use, scv) == pytest.approx(exact, rel=1e-9)


def test_what_leaves_a_queue_is_between_its_arrivals_and_its_work() -> None:
    # A quiet queue passes on what came; a busy one before a quiet one shows its own work.
    assert departing(1, 0.05, 1.0, 4.0, 0.5) == pytest.approx(1.0, abs=0.1)
    assert departing(1, 0.95, 1.0, 4.0, 0.3) == pytest.approx(4.0, abs=0.35)
    # The queue behind is the busier one, so it sees through to the arrivals.
    assert departing(1, 0.5, 1.0, 4.0, 0.97) < 1.05
    assert departing(1, 0.8, 1.0, 1.0, 0.8) == pytest.approx(1.0)


def test_many_streams_together_look_random() -> None:
    assert merged([(10.0, 0.25, 1)], 0.8) == pytest.approx(0.25)
    assert merged([(1.0, 0.25, 50)], 0.5) == pytest.approx(1.0, abs=0.05)
    assert merged([(1.0, 4.0, 2)], 0.99) == pytest.approx(4.0, abs=0.01), "but not when full"


def test_exponential_phases_give_the_rates_of_the_convolution() -> None:
    returning = Workers.of(6, [(1, 0.01)], 0.03).rates
    whole = Workers.of(6, [(1, 0.02), (1, 0.01)], 0.03).rates[-1]
    assert finished(1, 0.02, 1.0, returning) == pytest.approx(whole, rel=0.02)


@given(st.floats(0.1, 6.0))
def test_phases_have_the_moments_they_stand_for(spread: float) -> None:
    starts, rates, in_turn = phases(spread)
    assert sum(starts) == pytest.approx(1)
    if in_turn:
        # The first is skipped at times, so k or k - 1 equal phases are passed.
        k, rate = len(rates), rates[0]
        lengths = {k: starts[0], k - 1: starts[1]}
        mean = sum(share * n / rate for n, share in lengths.items())
        square = sum(share * n * (n + 1) / rate**2 for n, share in lengths.items())
    else:
        mean = sum(s / r for s, r in zip(starts, rates, strict=True))
        square = sum(2 * s / r**2 for s, r in zip(starts, rates, strict=True))
        third = sum(6 * s / r**3 for s, r in zip(starts, rates, strict=True))
        assert third == pytest.approx((1 + spread) * (1 + 2 * spread), rel=1e-3)
    assert mean == pytest.approx(1, rel=1e-6)
    assert square - 1 == pytest.approx(spread, rel=1e-3)


def test_uneven_work_finishes_less_with_few_requests_inside() -> None:
    steady, plain, uneven = (
        Workers.of(4, [(1, 0.01)], 0.03, spread).full_rate for spread in (0.25, 1.0, 2.25)
    )
    # Counted by playing 300,000 requests through the same system: 84.2 and 74.2 a second.
    assert steady == pytest.approx(84.2, rel=0.04)
    assert uneven == pytest.approx(74.2, rel=0.04)
    assert uneven < plain < steady


def test_the_rest_of_a_group_is_at_the_database_too() -> None:
    # Three times five places before one database that needs 60% of what the CPUs need.
    stations = [(6, 0.0287), (1, 0.0046)]
    calm = crowd_behind(15, stations, 0.0, 1, 40.0)
    full = crowd_behind(15, stations, 0.0, 1, 400.0)
    assert calm == pytest.approx(40 * 0.0046 / (1 - 40 * 0.0046), rel=0.05), "as if alone"
    assert calm < full < 15
    more = crowd_behind(600, [(240, 0.0287), (1, 0.0046)], 0.0, 1, 400.0)
    assert more > 500, "the database is full: everybody waits there"


def test_an_overloaded_queue_grows_by_what_is_not_served() -> None:
    present, use, *_ = settle(lambda x: in_system(2, x), 0.0, 150.0, 100.0, 60.0)
    assert present == pytest.approx(50 * 60, rel=0.01)
    assert use == pytest.approx(1.0, abs=0.01)


def test_a_backlog_drains_at_the_spare_rate() -> None:
    present, *_ = settle(lambda x: in_system(2, x), 6000.0, 50.0, 100.0, 60.0)
    assert present == pytest.approx(3000, rel=0.02)


def test_a_long_step_lands_on_the_steady_state() -> None:
    present, use, *_ = settle(lambda x: in_system(4, x), 0.0, 80.0, 100.0, 1e6)
    assert use == pytest.approx(0.8, abs=1e-4)
    assert present == pytest.approx(in_system(4, 0.8), rel=1e-2)


@given(st.floats(0, 1e4), st.floats(0, 500), st.floats(1, 500), st.floats(0.1, 600))
def test_nothing_is_created_or_lost(
    present: float, arriving: float, full: float, step: float
) -> None:
    after, use, *_ = settle(lambda x: in_system(3, x), present, arriving, full, step)
    assert after >= 0
    assert 0 <= use <= 1
    assert after + use * full * step == pytest.approx(present + arriving * step, abs=0.1, rel=1e-3)


@pytest.mark.parametrize(("seconds", "wanted"), [(100, 11.3), (400, 22.6), (1600, 45.1)])
def test_a_queue_at_exactly_full_grows_with_the_root_of_the_time(
    seconds: int, wanted: float
) -> None:
    """A reflected random walk: ``sqrt(4 * rate * time / pi)`` requests after some time."""
    present = 0.0
    for _ in range(seconds):
        present, *_ = settle(lambda x: in_system(1, x), present, 1.0, 1.0, 1.0)
    assert present == pytest.approx(wanted, rel=0.07)


def test_a_full_queue_with_room_for_100_is_half_full_and_refuses_one_in_a_hundred() -> None:
    """M/M/1/K at 100%: every length is as likely as another."""
    present = refused = 0.0
    for _ in range(4000):
        present, _, refused, _ = settle(lambda x: in_system(1, x), present, 1.0, 1.0, 20.0, 100.0)
    assert present == pytest.approx(50, rel=0.08)
    assert refused == pytest.approx(1 / 101, rel=0.25)


@pytest.mark.parametrize("load", [0.3, 0.7, 0.9])
@pytest.mark.parametrize("size", [2, 10, 60])
def test_requests_that_come_together_wait_for_each_other(load: float, size: int) -> None:
    """With one server the average is known: ``load * (1 + size) / (2 * (1 - load))`` there."""
    present, _, _ = Workers((1.0,), size).at(load)
    assert present == pytest.approx(load * (1 + size) / (2 * (1 - load)), rel=4e-3)


def test_enough_workers_give_the_plain_queue() -> None:
    # 2 CPUs and nothing to wait for: the worker limit changes nothing once it is large.
    inside = Workers.of(200, [(2, 0.01)], 0.0)
    present, _, _ = inside.at(0.8)
    assert inside.full_rate == pytest.approx(200, rel=0.02)
    assert present == pytest.approx(in_system(2, 0.8), rel=0.02)


def test_waiting_requests_hold_their_worker() -> None:
    # 4 workers that each spend 10 ms of CPU and 90 ms waiting finish at most 40 a second.
    inside = Workers.of(4, [(4, 0.010)], 0.090)
    assert inside.full_rate == pytest.approx(40, rel=0.02)
    _, busy, _ = inside.at(0.5)
    assert busy == pytest.approx(20 * 0.1, rel=0.02)


def test_worker_rates_match_mean_value_analysis() -> None:
    # Exact mean value analysis of one CPU (20 ms) and one delay (30 ms).
    queue, rates = 0.0, []
    for n in range(1, 9):
        time = 0.020 * (1 + queue)
        rate = n / (0.030 + time)
        queue = rate * time
        rates.append(rate)
    found = Workers.of(8, [(1, 0.020)], 0.030).rates
    assert found == pytest.approx(rates, rel=0.015)


@settings(max_examples=50)
@given(st.integers(1, 60), st.integers(1, 8), st.floats(0.001, 0.2), st.floats(0, 1))
def test_more_requests_inside_never_finish_slower(
    workers: int, servers: int, work: float, waiting: float
) -> None:
    rates = Workers.of(workers, [(servers, work)], waiting).rates
    assert len(rates) == workers
    assert all(b >= a * (1 - 1e-9) for a, b in itertools.pairwise(rates))
    assert all(math.isfinite(r) for r in rates)


@pytest.mark.parametrize("step", [0.5, 2.0, 10.0, 60.0])
@pytest.mark.parametrize("load", [0.5, 0.97, 1.0, 1.2, 2.5, 5.0])
@pytest.mark.parametrize("room", [5.0, 50.0, 201.0])
def test_every_request_is_served_queued_or_refused(room: float, load: float, step: float) -> None:
    present, arriving = 0.0, load * 20.0
    for _ in range(400):
        moved = settle(partial(in_system, 1), present, arriving, 20.0, step, room)
        assert 0 <= moved.present <= room
        assert 0 <= moved.refused <= arriving + 1e-9
        served = moved.use * 20.0
        left = present + step * (arriving - moved.refused - served)
        assert moved.present == pytest.approx(left, abs=1e-3 * max(room, step * arriving))
        present = moved.present
    if load > 1:  # as many as an M/M/1/K queue refuses once it has settled
        exact = arriving * (load - 1) * load**room / (load ** (room + 1) - 1)
        assert moved.refused == pytest.approx(exact, rel=0.03)


def test_a_step_that_overfills_a_queue_does_not_empty_it() -> None:
    """It used to refuse all that came and to leave nothing waiting."""
    moved = settle(partial(in_system, 1), 201.0, 48.0, 20.0, 10.0, 201.0)
    assert moved.present == pytest.approx(201.0, rel=0.01)
    assert moved.refused == pytest.approx(28.0, rel=0.01)


def test_a_queue_that_fills_fast_refuses_nothing_before_it_is_full() -> None:
    present, step = 0.0, 1.0
    while present < 150:
        moved = settle(partial(in_system, 1), present, 60.0, 20.0, step, 400.0)
        assert moved.refused < 0.6
        present = moved.present


def test_a_queue_that_shrinks_is_as_uncertain_as_it_was() -> None:
    """It was long by chance, so half an hour later nobody knows its length any better."""
    before = in_system(1, 0.97)
    moved = settle(partial(in_system, 1), before, 0.8, 1.0, 20.0, wobbled=1.0)
    assert in_system(1, 0.8) < moved.present < before
    assert moved.wobble is not None
    assert moved.wobble > 0.9
    # What an overload has left is there for sure.
    left = settle(partial(in_system, 1), 1000.0, 0.8, 1.0, 20.0, wobbled=0.05)
    assert left.wobble is not None
    assert left.wobble < 0.1


def test_queues_of_about_the_same_length_are_followed_as_one() -> None:
    """A group that adds an instance every few seconds would otherwise have hundreds."""
    each = [Left(1.0, 100.0 + n, 0.1) for n in range(400)]
    found = _alike(each, 25.0)
    assert len(found) == 16
    assert sum(one.instances for one in found) == 400
    waiting = sum(one.instances * one.present for one in found)
    assert waiting == pytest.approx(sum(one.present for one in each))
    assert all(one.wobble == pytest.approx(0.1) for one in found)


def test_many_places_with_long_waits_still_have_rates() -> None:
    """The chance that nothing runs is too small for a float here, which once divided by zero."""
    places = Workers.of(200, [(2.0, 0.05)], 2.0)
    assert min(places.rates[1:]) > 0
    assert places.full_rate == pytest.approx(2.0 / 0.05, rel=0.01)  # both CPUs are busy


@given(
    servers=st.sampled_from([1, 2, 8]),
    load=st.floats(0.05, 3.0),
    present=st.floats(0, 5000),
    step=st.sampled_from([1.0, 20.0, 300.0]),
    room=st.sampled_from([math.inf, 20.0, 300.0]),
)
def test_a_moved_queue_adds_up(
    servers: int, load: float, present: float, step: float, room: float
) -> None:
    """What was there and came is there, served or refused, and no more is served than possible."""
    full, before = 10.0 * servers, min(present, room)
    moved = settle(partial(in_system, servers), before, load * full, full, step, room)
    came = before + step * load * full
    left = moved.present + step * (full * moved.use + moved.refused)
    assert left == pytest.approx(came, rel=2e-3, abs=1e-3)
    assert 0 <= moved.use <= 1
    assert moved.present <= room * (1 + 1e-9)
