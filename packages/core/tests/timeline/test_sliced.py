"""Containers whose CPU limit is enforced in slices, and waits seen from the end of a run."""

from __future__ import annotations

import pytest

from stackweight.timeline.ahead import _in_turn, _sharing
from stackweight.timeline.sliced import standstill


@pytest.mark.parametrize(
    ("limit", "work", "spread", "use", "counted_ms"),
    [
        # The average standstill of 20,000 requests played through one container.
        (0.25, 0.01, 1.0, 0.6, 39.9),
        (0.5, 0.01, 1.0, 0.6, 10.8),
        (0.5, 0.01, 1.0, 0.85, 79.3),
        (1.0, 0.02, 1.0, 0.85, 79.9),
        (2.0, 0.03, 0.25, 0.85, 40.7),
    ],
)
def test_the_standstill_is_what_was_played(
    limit: float, work: float, spread: float, use: float, counted_ms: float
) -> None:
    found = standstill(limit, work, spread, use, 0.1)
    assert found.chance * found.mean * 1000 == pytest.approx(counted_ms, rel=0.2)


def test_a_container_that_is_hardly_used_never_stands_still() -> None:
    found = standstill(2.0, 0.005, 1.0, 0.2, 0.1)
    assert found.chance * found.mean < 1e-5


def test_a_message_waits_until_as_many_have_left_as_came_before_it() -> None:
    # Ten a step arrive and five leave; after five steps twenty can leave.
    served = [5.0] * 5 + [20.0] * 5
    come = [10.0] * 10
    waiting, there = [], 0.0
    for a, b in zip(come, served, strict=True):
        there = max(0.0, there + a - b)
        waiting.append(there)
    waits, ages = _in_turn(waiting, served, 60.0)
    # In the middle of the fourth step 35 have come. 25 leave until the end of the fifth, and ten of
    # 20 in the next: at 330 s. It came at 210 s. At the pace of that moment it would be far longer.
    assert waits[3] == pytest.approx(120.0)
    assert waits[-1] == 0
    assert ages[3] == pytest.approx(120.0), "the oldest came in the second step"


def test_a_crowd_that_thins_out_lets_a_shared_request_go_earlier() -> None:
    steady = _sharing([60_000.0] * 20, 10.0)
    assert steady[0] == pytest.approx(1.0)
    thinning = _sharing([60_000.0] * 2 + [5000.0] * 18, 10.0)
    assert thinning[0] < 0.4
