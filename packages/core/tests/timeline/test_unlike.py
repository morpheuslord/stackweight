"""One line for several CPUs with quick and heavy work, against requests played one by one."""

from __future__ import annotations

import heapq
import random

import pytest
import yaml
from support.modelled import model_from
from support.shapes import document, machines_named, milliseconds

from stackweight.timeline.queueing import queue_wait
from stackweight.timeline.steady import steady_latency, steady_state
from stackweight.timeline.unlike import line_for, split


def played(
    servers: int, heavy: float, times: float, use: float, spread: float
) -> tuple[float, float, float]:
    """Return the share that waits, the average wait and its mean square; a quick piece is 1."""
    rng = random.Random(7)
    each = 1 - heavy + heavy * times
    rate = use * servers / each
    free = [0.0] * servers
    now = waited = first = second = 0.0
    count = 300_000
    for _ in range(count):
        now += rng.expovariate(rate)
        begins = max(heapq.heappop(free), now)
        size = times if rng.random() < heavy else 1.0
        heapq.heappush(free, begins + rng.gammavariate(1 / spread, size * spread))
        wait = begins - now
        waited += wait > 0
        first += wait
        second += wait * wait
    return waited / count, first / count, second / count


@pytest.mark.parametrize(
    ("servers", "heavy", "times", "use", "spread"),
    [
        (2, 0.01, 50, 0.6, 0.25),
        (4, 0.01, 50, 0.6, 0.25),
        (4, 0.02, 30, 0.8, 0.25),
        (4, 0.01, 20, 0.5, 1.0),
        (8, 0.0, 1, 0.85, 0.25),
    ],
)
def test_a_line_of_unlike_work_is_what_was_played(
    servers: int, heavy: float, times: float, use: float, spread: float
) -> None:
    kinds = [(1 - heavy, 1.0, spread), (heavy, times, spread)]
    mix = split(kinds)
    assert mix is not None
    line = line_for(servers, mix, use, kinds)
    each = 1 - heavy + heavy * times
    uneven = (1 + spread) * (1 - heavy + heavy * times**2) / each**2 - 1
    simple = queue_wait(servers, each, use, service_scv=uneven)
    chance, mean, square = played(servers, heavy, times, use, spread)
    assert simple.chance * line.chance == pytest.approx(chance, rel=0.06)
    assert simple.mean * line.mean == pytest.approx(mean, rel=0.09)
    assert (1 + line.scv) * mean**2 / chance == pytest.approx(square, rel=0.2)


def test_equal_work_is_erlangs_queue() -> None:
    mix = split([(1.0, 2.0, 1.0)])
    assert mix is not None
    for servers in (1, 3, 40):
        for use in (0.2, 0.7, 0.93):
            line = line_for(servers, mix, use)
            assert line.chance == pytest.approx(1, abs=0.01)
            assert line.mean == pytest.approx(1, abs=0.01)
            assert line.scv == pytest.approx(1, abs=0.02)


def test_one_server_is_pollaczek_and_khinchines_formula() -> None:
    kinds = [(0.99, 1.0, 0.25), (0.01, 60.0, 0.25)]
    mix = split(kinds)
    assert mix is not None
    line = line_for(1, mix, 0.7, kinds)
    assert line.mean == pytest.approx(1, abs=0.01)
    assert line.shape is not None
    small = 1e-5
    assert (1 - line.shape(complex(small))).real / small == pytest.approx(1, abs=1e-3)


def test_the_gain_is_gone_when_a_line_is_full() -> None:
    mix = split([(0.99, 1.0, 1.0), (0.01, 50.0, 1.0)])
    assert mix is not None
    gains = [line_for(4, mix, use).mean for use in (0.4, 0.6, 0.8, 0.95, 0.999)]
    assert gains == sorted(gains)
    assert gains[0] < 0.6
    assert gains[-1] == pytest.approx(1, abs=0.02)


def test_no_work_has_no_kinds() -> None:
    assert split([]) is None
    assert split([(0.0, 1.0, 1.0), (1.0, 0.0, 1.0)]) is None


def test_response_times_use_the_line() -> None:
    """Quick and rare heavy requests on one machine with four event loops."""
    quick, heavy, rare = 0.005, 0.25, 0.01
    rate = 0.6 * 4 / ((1 - rare) * quick + rare * heavy)
    at = "aws_instance.api"
    actions = {
        name: {
            "rate": str(rate * share),
            "request": {"at": at, "steps": [{"do": "compute", "time": milliseconds(time)}]},
        }
        for name, share, time in (("quick", 1 - rare, quick), ("heavy", rare, heavy))
    }
    runtime = [{"target": at, "vcpus": 4, "order": "in_order", "variability": 0.5}]
    text = yaml.safe_dump(document(actions, runtime))
    model, _ = model_from(text, machines_named("api", 1))
    rates = [a.rate for a in model.actions]
    entries = steady_latency(model, rates, "average", steady_state(model, rates))
    _, wait, _ = played(4, rare, heavy / quick, 0.6, 0.25)
    for entry in entries:
        size = quick if entry.action == "quick" else heavy
        assert entry.mean_ms == pytest.approx(1000 * (size + wait * quick), rel=0.05)
