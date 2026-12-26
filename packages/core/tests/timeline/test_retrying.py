"""Callers who wait before they try again."""

import pytest

from stackweight.timeline.retrying import Retries


def run(retries: Retries, failing: list[float], step: float = 1.0) -> list[float]:
    out = []
    for share in failing:
        out.append(retries.attempts(0, 100.0, step))
        retries.failed(0, share, step)
    return out


@pytest.mark.parametrize("backoff", [0.0, 1.0, 20.0])
def test_a_steady_share_of_failures_gives_the_same_attempts_whatever_the_wait(
    backoff: float,
) -> None:
    attempts = run(Retries(1, 2, backoff), [0.5] * 400)
    assert attempts[-1] == pytest.approx(100 * (1 + 0.5 + 0.25), rel=1e-6)


def test_a_longer_wait_spreads_the_retries_of_a_short_outage() -> None:
    outage = [0.0, 1.0] + [0.0] * 200
    quick, slow = (run(Retries(1, 1, wait), outage) for wait in (1.0, 30.0))
    assert max(quick) > 160 > 105 > max(slow)
    # Everybody comes back once, sooner or later.
    assert sum(quick) == pytest.approx(sum(slow), rel=1e-3)


def test_without_retries_nothing_comes_back() -> None:
    assert run(Retries(1, 0, 1.0), [1.0, 1.0]) == [100.0, 100.0]


def test_after_the_last_request_the_retries_come_to_an_end() -> None:
    # Half of who waits comes back in every step. That never adds up to all of them, and a rate
    # of 1e-306 a second is too small to divide by.
    retries = Retries(1, 3, 2.0)
    run(retries, [1.0] * 5)
    left = [retries.attempts(0, 0.0, 1.5) for _ in range(200)]
    assert left[0] > 1
    assert left[-1] == 0
