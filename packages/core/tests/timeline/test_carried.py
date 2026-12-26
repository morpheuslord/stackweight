"""The load at the peak with the instances that scaling has by then, against hand calculations."""

from __future__ import annotations

import math
from typing import Any

import pytest
from support.estimating import resource
from support.scenarios import make_stack, scenario_prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import compile_definitions
from stackweight.load.engine import LoadResult
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

GROUP = "aws_autoscaling_group.api"
TEXT = """
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}, peak_factor: {{kind: count, value: {peak}}}}}
actions:
  read:
    rate: drivers.rate
    request: {{at: aws_autoscaling_group.api, steps: [{{do: compute, time: 10ms}}]}}
runtime:
  - target: aws_autoscaling_group.api
    vcpus: 1
{more}
"""


def evaluated(rate: float, peak: float = 1.0, more: str = "", *, sweep: bool = False) -> Evaluation:
    """Evaluate two machines of one CPU, each request 10 ms of it."""
    evaluator = Evaluator(
        Catalog.load_builtin(), scenario_prices(), LibraryBenchmarks.load_builtin()
    )
    attrs: dict[str, Any] = {"min_size": 2, "desired_capacity": 2, "max_size": 10}
    stack = make_stack([resource(GROUP, attrs=attrs)])
    definitions = compile_definitions(TEXT.format(rate=rate, peak=peak, more=more))
    return evaluator.evaluate(stack, Scenario(name="x"), definitions, with_sweep=sweep)


def loaded(rate: float, peak: float = 1.0, more: str = "") -> LoadResult:
    load = evaluated(rate, peak, more).load
    assert load is not None
    return load


def cpu(load: LoadResult) -> Utilisation:
    return next(u for u in load.utilisation if u.dimension == "cpu_ms_per_s")


HALF = "    scaling: {min: 2, max: 10, metric: cpu, target: 50}"


def test_a_group_has_what_its_target_asks_for_at_the_peak() -> None:
    # 100 a second of 10 ms are one CPU: two machines at 50%. Three times that needs six.
    load = loaded(100, 3, HALF)
    found = cpu(load)
    assert (found.util_avg, found.util_peak, found.instances) == (0.5, 0.5, 6)
    assert found.util_at_start == pytest.approx(1.5)
    assert found.band == "low"
    limit = next(u for u in load.limits if u.limit == "cpu_ms_per_s")
    assert (limit.use_peak, limit.instances) == (pytest.approx(0.5), 6)
    assert limit.use_at_start == pytest.approx(1.5)
    assert limit.holds_until == pytest.approx(10)
    peak = next(e for e in load.latency if e.load == "peak")
    assert peak.p95_ms is not None, "it carries the peak, so it has a response time"
    assert not peak.limited_by


def test_a_group_that_reaches_its_most_is_still_over_its_limit() -> None:
    found = cpu(loaded(100, 12, HALF))
    assert (found.instances, found.band) == (10, "high")
    assert found.util_peak == pytest.approx(1.2)
    assert found.util_at_start == pytest.approx(6)


def test_nothing_is_said_where_nothing_is_added() -> None:
    for more in ("", HALF):
        found = cpu(loaded(80, 1, more))
        assert (found.instances, found.util_at_start) == (None, None)
        assert found.util_peak == pytest.approx(0.4)
    fixed = cpu(loaded(100, 3))
    assert (fixed.instances, fixed.util_peak) == (None, pytest.approx(1.5))


def test_requests_for_each_instance_decide_too() -> None:
    more = "    scaling: {min: 2, max: 10, metric: requests, target: 40}"
    found = cpu(loaded(100, 3, more))
    assert found.instances == 8  # 300 requests a second, 40 each: 7.5
    assert found.util_peak == pytest.approx(3 / 8)


def test_the_breaking_point_is_that_of_every_instance() -> None:
    for peak in (1, 3):
        load = loaded(100, peak, HALF)
        first = load.bottlenecks[0]
        # Ten machines are full at 1,000 a second, whatever the peak is over the average.
        assert first.saturation_scale == pytest.approx(10 / peak, rel=0.01)


def test_every_scale_of_a_sweep_has_its_own_count() -> None:
    result = evaluated(100, 3, HALF, sweep=True)
    assert result.sweep is not None
    assert result.load is not None
    key = f"{GROUP}|cpu_ms_per_s"
    for point in result.sweep.points:
        busy = 3 * point.scale  # CPUs
        count = min(max(math.ceil(busy / 0.5 - 1e-6), 2), 10)
        assert point.util_peak[key] == pytest.approx(busy / count, rel=1e-6)
