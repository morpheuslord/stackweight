from __future__ import annotations

import textwrap

import pytest
from pydantic import ValidationError

from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import (
    LoadInputs,
    action_rates,
    resolve_drivers,
    resolve_peak_factor,
)
from stackweight.load.schema import DefinitionError
from stackweight.load.trace import TraceStore

DEFS = """
version: 1
drivers:
  users: {kind: count, value: 1000, unit: users}
  teams: {kind: count, value: 10}
  msgs: {kind: rate, value: 20, per: users, every: day}
  batch: {kind: rate, value: 60, every: minute}
  peak_factor: {kind: count, value: 3}
actions:
  send:
    rate: "drivers.msgs * drivers.users"
    ops: {api_request: 1}
  sync:
    rate: "drivers.batch"
    ops: {db_write: 1}
"""


def compiled(text: str = DEFS) -> CompiledDefinitions:
    return compile_definitions(textwrap.dedent(text))


def run(defs: CompiledDefinitions, inputs: LoadInputs | None = None):
    trace = TraceStore()
    drivers = resolve_drivers(defs, inputs or LoadInputs(), trace)
    return drivers, action_rates(defs, drivers, trace), trace


def test_per_entity_rate_normalised() -> None:
    drivers, rates, _ = run(compiled())
    assert drivers["msgs"][0] == pytest.approx(20 / 86400)
    assert drivers["batch"][0] == pytest.approx(1.0)
    assert rates["send"][0] == pytest.approx(1000 * 20 / 86400)
    assert rates["sync"][0] == pytest.approx(1.0)


def test_scale_multiplies_count_drivers_only() -> None:
    drivers, rates, trace = run(compiled(), LoadInputs(scale=2))
    assert drivers["users"][0] == 2000
    assert drivers["peak_factor"][0] == 3
    assert drivers["teams"][0] == 20
    assert drivers["msgs"][0] == pytest.approx(20 / 86400)
    assert drivers["batch"][0] == pytest.approx(1.0)
    assert rates["send"][0] == pytest.approx(2000 * 20 / 86400)
    users = trace.get(drivers["users"][1])
    assert users.expression == "users * scale"
    assert [trace.get(c).value for c in users.children] == [1000, 2]


def test_driver_override_wins() -> None:
    drivers, rates, trace = run(compiled(), LoadInputs(driver_values={"users": 50, "msgs": 86400}))
    assert drivers["users"][0] == 50
    assert drivers["msgs"][0] == pytest.approx(1.0)
    assert rates["send"][0] == pytest.approx(50)
    assert "scenario value" in trace.get(drivers["users"][1]).label


def test_override_of_unknown_driver_is_error() -> None:
    with pytest.raises(DefinitionError) as info:
        run(compiled(), LoadInputs(driver_values={"people": 1}))
    assert info.value.diagnostics[0].path == "driver_values.people"


def test_trace_links_action_to_drivers() -> None:
    drivers, rates, trace = run(compiled())
    node = trace.get(rates["send"][1])
    assert node.expression == "drivers.msgs * drivers.users"
    assert node.children == [drivers["msgs"][1], drivers["users"][1]]
    assert node.unit == "events/s"
    assert trace.get(drivers["msgs"][1]).unit == "/s per users"
    assert trace.get(drivers["batch"][1]).unit == "/s"
    assert trace.get(drivers["users"][1]).unit == "users"
    assert trace.get(drivers["peak_factor"][1]).unit == "count"


def test_peak_factor_resolution() -> None:
    defs = compiled()
    assert resolve_peak_factor(defs, LoadInputs()) == 3
    assert resolve_peak_factor(defs, LoadInputs(peak_factor=2)) == 2
    assert resolve_peak_factor(defs, LoadInputs(driver_values={"peak_factor": 4})) == 4
    assert resolve_peak_factor(defs, LoadInputs(driver_values={"peak_factor": 0})) == 1.0
    no_peak = compiled(DEFS.replace("  peak_factor: {kind: count, value: 3}\n", ""))
    assert resolve_peak_factor(no_peak, LoadInputs()) == 1.0


@pytest.mark.parametrize(
    ("rate", "fragment"),
    [
        ("drivers.users - 2000", "zero or more"),
        ("drivers.users > 1", "must be a number"),
        ("'fast'", "must be a number"),
        ("drivers.users / (drivers.users - 1000)", "finite"),
    ],
)
def test_bad_rate_results(rate: str, fragment: str) -> None:
    defs = compiled(DEFS.replace('"drivers.batch"', f'"{rate}"'))
    with pytest.raises(DefinitionError) as info:
        run(defs)
    assert info.value.diagnostics[0].path == "actions.sync.rate"
    assert fragment in info.value.diagnostics[0].message


def test_time_profile_validation() -> None:
    assert LoadInputs(time_profile=[1.0] * 24).time_profile == [1.0] * 24
    assert LoadInputs(time_profile=[0.5] * 12 + [1.5] * 12).time_profile is not None
    with pytest.raises(ValidationError, match=r"average 1\.0"):
        LoadInputs(time_profile=[2.0] * 24)
    with pytest.raises(ValidationError, match="24 hourly"):
        LoadInputs(time_profile=[1.0] * 23)
    with pytest.raises(ValidationError):
        LoadInputs(time_profile=[-1.0] + [1.0] * 23)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"scale": 0},
        {"scale": float("inf")},
        {"peak_factor": 0},
        {"driver_values": {"users": -1}},
        {"driver_values": {"users": float("nan")}},
        {"colour": "red"},
    ],
)
def test_input_bounds(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LoadInputs.model_validate(kwargs)
