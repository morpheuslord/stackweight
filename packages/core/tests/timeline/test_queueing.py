"""The queueing formulas against textbook figures and exact special cases."""

import itertools
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.timeline.queueing import (
    Workers,
    erlang_b,
    erlang_c,
    in_system,
    queue_wait,
    settle,
    sharing_variance,
)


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


def test_sharing_variance_is_the_mm1_result() -> None:
    assert sharing_variance(0.0) == 1
    assert sharing_variance(0.8) == pytest.approx(2.8 / 1.2)


def test_an_overloaded_queue_grows_by_what_is_not_served() -> None:
    present, use = settle(lambda x: in_system(2, x), 0.0, 150.0, 100.0, 60.0)
    assert present == pytest.approx(50 * 60, rel=0.01)
    assert use == pytest.approx(1.0, abs=0.01)


def test_a_backlog_drains_at_the_spare_rate() -> None:
    present, _ = settle(lambda x: in_system(2, x), 6000.0, 50.0, 100.0, 60.0)
    assert present == pytest.approx(3000, rel=0.02)


def test_a_long_step_lands_on_the_steady_state() -> None:
    present, use = settle(lambda x: in_system(4, x), 0.0, 80.0, 100.0, 1e6)
    assert use == pytest.approx(0.8, abs=1e-4)
    assert present == pytest.approx(in_system(4, 0.8), rel=1e-2)


@given(st.floats(0, 1e4), st.floats(0, 500), st.floats(1, 500), st.floats(0.1, 600))
def test_nothing_is_created_or_lost(
    present: float, arriving: float, full: float, step: float
) -> None:
    after, use = settle(lambda x: in_system(3, x), present, arriving, full, step)
    assert after >= 0
    assert 0 <= use <= 1
    assert after + use * full * step == pytest.approx(present + arriving * step, abs=0.1, rel=1e-3)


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
