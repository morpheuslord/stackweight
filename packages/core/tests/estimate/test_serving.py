"""The time for which an instance is billed, against a play of each request."""

from __future__ import annotations

import math
import random

import pytest

from stackweight.estimate.serving import idle_instances, serving_instances

HOURS = 20


def played(per_s: float, wait_s: float, step: float, *, seed: int = 3) -> float:
    """Return the share of the time in which one instance is paid for, request by request.

    Each stretch in which it has a request is rounded up, and what is paid already isn't paid twice.
    """
    dice = random.Random(seed)
    now = paid_until = total = 0.0
    begins, ends = 0.0, -1.0
    while now < HOURS * 3600:
        now += dice.expovariate(per_s)
        if now > ends:
            until = begins + math.ceil((ends - begins) / step) * step
            total += max(until - max(begins, paid_until), 0.0)
            paid_until = max(until, paid_until)
            begins = now
        ends = max(ends, now + dice.expovariate(1 / wait_s))
    return total / now


@pytest.mark.parametrize(
    ("per_s", "wait_s"), [(0.5, 0.02), (2.0, 0.02), (8.0, 0.02), (0.5, 0.4), (2.0, 0.4), (8.0, 0.4)]
)
def test_an_instance_is_paid_for_while_it_has_a_request(per_s: float, wait_s: float) -> None:
    found = serving_instances(1, per_s, wait_s, 0.0, cpus=1, places=80, step=0.1)
    assert found == pytest.approx(played(per_s, wait_s, 0.1), rel=0.04)


def test_requests_that_overlap_are_paid_for_once() -> None:
    """Twenty at once that wait half a second fill the time of one instance, not that of ten."""
    assert serving_instances(1, 20, 0.5, 0.0, cpus=1, places=80) == pytest.approx(1, abs=1e-4)
    # One at a time, each takes an instance for itself.
    assert serving_instances(20, 20, 0.5, 0.0, cpus=1, places=1) == pytest.approx(10)
    # CPU time alone keeps one CPU busy for as long as it takes.
    assert serving_instances(2, 60, 0.0, 0.01, cpus=1, places=80) == pytest.approx(0.6)
    assert serving_instances(2, 0, 0.5, 0.01, cpus=1, places=80) == 0
    assert serving_instances(2, 500, 0.0, 0.01, cpus=1, places=80) == 2


def test_only_what_is_missing_from_the_least_number_idles() -> None:
    assert idle_instances(2, 2, 0.0) == 2
    assert idle_instances(2, 2, 2.0) == 0
    assert idle_instances(0, 3, 1.0) == 0
    # Each of four serves half the time: none does one time in sixteen, and one does one in four.
    assert idle_instances(2, 4, 2.0) == pytest.approx(2 / 16 + 1 / 4)
