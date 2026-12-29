"""Work that is always there takes its part first, and does not grow with the users."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.comparing import evaluator

from stackweight.history.capacity import evaluation_capacity
from stackweight.history.model import Capacity
from stackweight.load.definitions import compile_definitions
from stackweight.load.engine import LoadResult
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.model import Scenario

MAIN = """
provider "aws" { region = "us-east-1" }
resource "aws_instance" "app" {
  ami           = "ami-0abcdef1234567890"
  instance_type = "m7i.large"
}
"""
LOAD = """
version: 1
drivers:
  users: {kind: count, value: 10}
  views: {kind: rate, value: 360, per: users, every: hour}
  peak_factor: {kind: count, value: 3}
runtime:
  - {target: aws_instance.app, vcpus: 2, memory: 4GiB}
relations:
  - {op: cpu_ms, to: aws_instance.app}
  - {op: memory_mb, to: aws_instance.app}
actions:
  view: {rate: drivers.users * drivers.views, ops: {cpu_ms: 1, memory_mb: 500}, latency_ms: 200}
  containers: {rate: RATE, ops: {memory_mb: 1300}, latency_ms: 60s}
"""
STEADY = "load_profile: {kind: day, peak: 3, per_action: {containers: {kind: steady}}}"
USERS_AT_PEAK = 300
"""MB that the views of ten users hold at the peak: 500 MB for 0.2 s, three times a second."""


def held(folder: Path, load: str) -> tuple[Capacity, LoadResult]:
    (folder / "main.tf").write_text(MAIN)
    stack = parse_stack(folder, ParseOptions())
    definitions, scenario = compile_definitions(load), Scenario(name="x")
    found = evaluator().evaluate(stack, scenario, definitions, with_sweep=False)
    capacity = evaluation_capacity(found, definitions, scenario, stack)
    assert capacity is not None
    assert found.load is not None
    return capacity, found.load


@pytest.mark.parametrize(
    ("rate", "more", "always"),
    [
        ("1.0 / 60", "", 3900),  # as many more at the peak as everything else
        ("1.0 / 60", STEADY, 1300),
    ],
)
def test_users_get_what_is_left(tmp_path: Path, rate: str, more: str, always: float) -> None:
    capacity, load = held(tmp_path, LOAD.replace("RATE", rate) + more)
    memory = next(u for u in load.limits if u.limit == "memory_mb")
    assert memory.use_peak == pytest.approx((always + USERS_AT_PEAK) / memory.capacity)
    left = memory.capacity - always
    assert capacity.holds_users == pytest.approx(max(10 * left / USERS_AT_PEAK, 0), rel=0.01)
    # The saturation scale says the same.
    row = next(b for b in load.bottlenecks if b.dimension == "memory_mb")
    assert row.util_peak == pytest.approx(memory.use_peak)
    assert row.saturation_scale == pytest.approx(left / USERS_AT_PEAK, rel=0.01)


def test_work_that_follows_the_users_grows_with_them(tmp_path: Path) -> None:
    capacity, load = held(tmp_path, LOAD.replace("RATE", "drivers.users / 600"))
    memory = next(u for u in load.limits if u.limit == "memory_mb")
    assert (memory.fixed, memory.steady) == (0, 0)
    assert capacity.holds_users == pytest.approx(10 * memory.capacity / 4200)


def test_steady_work_leaves_room_until_the_limit(tmp_path: Path) -> None:
    capacity, load = held(tmp_path, LOAD.replace("RATE", "1.0 / 60") + STEADY)
    memory = next(u for u in load.limits if u.limit == "memory_mb")
    assert memory.holds_until == pytest.approx((memory.capacity - 1300) / 100)
    assert memory.steady == pytest.approx(1300 / 1400)
    assert capacity.first is not None
    assert capacity.first.used == pytest.approx(memory.use_peak)


def test_nobody_fits_beside_work_that_fills_the_limit(tmp_path: Path) -> None:
    load = LOAD.replace("RATE", "4.0 / 60") + STEADY
    assert held(tmp_path, load)[0].holds_users == 0
