"""The load model against a simulator for the shapes systems take in real life.

:mod:`support.shapes` and :mod:`support.spikes` draw the systems, :mod:`support.shape_simulator`
plays them. ``tools/realism/simulated.py`` does the same for hundreds of each and prints a
table; the tolerances here leave room for a few systems and short runs.
"""

from __future__ import annotations

import statistics
from functools import cache

import pytest
from support.comparing import Compared, compare, compare_spike, counted, counted_spike

SEEDS = range(5000, 5004)


@cache
def played(kind: str, requests: int = 8000) -> list[Compared]:
    return [compare(counted(kind, seed, requests)) for seed in SEEDS]


@pytest.mark.parametrize(
    ("kind", "average"),
    [
        ("cache", 0.08),
        ("workers", 0.10),
        ("pool", 0.08),
        ("fan_out", 0.05),
        ("functions", 0.05),
        ("pods", 0.12),
        ("replicas", 0.08),
        ("limited", 0.02),
        ("chain", 0.05),
        ("between", 0.08),
    ],
)
def test_a_shape_answers_as_fast_and_breaks_where_it_was_played(kind: str, average: float) -> None:
    found = played(kind)
    assert statistics.median(abs(t[0]) for c in found for t in c.times) <= average
    assert statistics.median(abs(c.breaks or 0.0) for c in found) <= 0.05
    assert sum(bool(c.first) for c in found) >= len(found) - 1, "the first limit is named right"


@pytest.mark.parametrize("seed", [52, 74, 168, 295])
def test_connections_let_only_so_many_requests_wait_for_the_database(seed: int) -> None:
    """Few connections, and a database with about as many CPUs, below the limit of both."""
    found = compare(counted("pool", seed, 20_000))
    assert abs(found.times[0][0]) <= 0.2
    assert abs(found.breaks or 0.0) <= 0.05


def test_a_rate_limit_and_retries_fail_the_same_share() -> None:
    assert all(abs(c.errors or 0.0) <= 0.02 for c in played("limited", 25_000))


def test_functions_are_refused_by_chance_before_the_limit_is_full() -> None:
    """At 1.35 times the limit a small one refuses more than the 26% that do not fit."""
    assert all(abs(c.errors or 0.0) <= 0.04 for c in played("functions"))


@pytest.mark.parametrize("kind", ["group", "autoscaled_pods", "backlog", "flushed"])
def test_a_spike_ends_the_same_way(kind: str) -> None:
    found = [compare_spike(counted_spike(kind, seed, runs=1)) for seed in list(SEEDS)[:2]]
    assert all(c.spike["same"] for c in found), "both fail requests, or neither does"
    assert all(abs(c.errors or 0.0) <= 0.03 for c in found)


@pytest.mark.agreement
def test_pods_wait_for_their_nodes_as_played() -> None:
    found = [compare_spike(counted_spike("nodes", seed, runs=1)) for seed in SEEDS]
    assert all(c.spike["same"] for c in found), "both fail requests, or neither does"
    assert all(abs(c.errors or 0.0) <= 0.03 for c in found)
    assert statistics.median(abs(c.spike["nodes"]) for c in found) <= 1


@pytest.mark.parametrize("seed", [610037, 610005])
def test_pods_that_join_full_ones_have_a_queue_of_their_own(seed: int) -> None:
    """The first pods stay full and refuse; the new ones fill up from empty."""
    found = compare_spike(counted_spike("autoscaled_pods", seed, runs=1))
    assert abs(found.spike["worst"]) <= 0.10
    assert abs(found.errors or 0.0) <= 0.02
