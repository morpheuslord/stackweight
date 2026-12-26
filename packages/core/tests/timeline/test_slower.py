"""A database that does its work more slowly is one whose work takes longer.

Whatever lets requests through to it, the two have to give the same answers: connections, the
workers of the service before it, both or neither.
"""

from __future__ import annotations

from typing import Final

import pytest
from support.estimating import MemoryPrices, resource
from support.scenarios import make_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.schema import LoadProfileDef

EVALUATOR: Final = Evaluator(
    Catalog.load_builtin(), MemoryPrices(), LibraryBenchmarks.load_builtin()
)
STACK: Final = make_stack([resource("aws_instance.a"), resource("aws_instance.db")])
BEFORE: Final = {
    "nothing": "",
    "connections": "connections: [{to: aws_instance.db, per_instance: 20}]",
    "workers": "concurrency: 12",
    "both": "concurrency: 30, connections: [{to: aws_instance.db, per_instance: 8}]",
}


def answers(before: str, order: str, work_ms: float, speed: float) -> tuple[float, float, float]:
    """Return the average, the 95th percentile and the use of the first limit after an hour."""
    limits = f", {BEFORE[before]}" if BEFORE[before] else ""
    text = f"""
version: 1
drivers: {{rate: {{kind: count, value: 60}}}}
actions:
  go:
    rate: drivers.rate
    request:
      at: aws_instance.a
      steps:
        - {{do: compute, time: 1ms}}
        - {{do: compute, to: aws_instance.db, time: {work_ms}ms}}
runtime:
  - {{target: aws_instance.a, vcpus: 1{limits}}}
  - {{target: aws_instance.db, vcpus: 1, order: {order}, variability: 0.5}}
"""
    slow = {"target": "aws_instance.db", "at": 0, "lasts": 7200, "capacity": speed}
    profile = {"kind": "points", "points": [(0, 1), (3600, 1)], "step": 5, "events": [slow]}
    load = LoadProfileDef.model_validate(profile)
    found = EVALUATOR.evaluate(
        STACK,
        Scenario(name="x", load_inputs=LoadInputs(load_profile=load)),
        compile_definitions(text),
        with_sweep=False,
    ).timeline
    assert found is not None
    action = found.actions[0]
    assert action.p95_ms[-1] is not None
    return action.mean_ms[-1], action.p95_ms[-1], max(u.use[-1] for u in found.limits)


@pytest.mark.parametrize("order", ["shared", "in_order"])
@pytest.mark.parametrize("before", BEFORE)
def test_slower_is_as_more_work(before: str, order: str) -> None:
    slower = answers(before, order, 9.0, 0.7)
    longer = answers(before, order, 9.0 / 0.7, 1.0)
    usual = answers(before, order, 9.0, 1.0)
    assert slower == pytest.approx(longer, rel=0.02)
    assert slower[0] > 1.5 * usual[0]
