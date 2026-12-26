"""Evaluation with the default engine: load results, project benchmarks and sweeps.

The ``app`` fixture uses the default evaluator, so interactive evaluations run in the process
pool of :mod:`stackweight_server.evaluation.worker`.
"""

import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, queued, stored_scan
from server_support.world import ProjectWorld, build_project_world

from stackweight.benchmarks.model import BenchmarkEntry, SourceRef
from stackweight.load.operations import Dimension
from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import BenchmarkScope
from stackweight_server.evaluation.inputs import core_entry, entry_columns
from stackweight_server.evaluation.worker import EvaluationPool
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.load import BenchmarkRepository, DefinitionRepository

DEFINITIONS = """\
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 1, per: users, every: second}
actions:
  call_api:
    rate: "drivers.calls_per_user * drivers.users"
    ops: {api_request: 1}
relations:
  - op: api_request
    to: "aws_instance.api"
"""


def _entry(capacity: float) -> BenchmarkEntry:
    return BenchmarkEntry(
        id="user.k6.api_request_per_s.2026-12-01.abc",
        match={"provider": "aws", "type": "aws_instance"},
        dimension=Dimension.API_REQUEST_PER_S,
        capacity=capacity,
        unit="ops/s",
        method="user_measured",
        source=SourceRef(title="k6 run on 2026-12-01", retrieved=date(2026, 12, 1)),
        conditions="vus 10",
    )


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    return await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]


async def _definitions(app: FastAPI, project: Project) -> uuid.UUID:
    async with services(app).sessionmaker() as db:
        repo = DefinitionRepository(db)
        dset = await repo.add_set(project.id, "main")
        version = await repo.add_version(dset.id, DEFINITIONS, {}, created_by=None)
        await db.commit()
        return version.id


async def _benchmark(app: FastAPI, project: Project, capacity: float) -> None:
    async with services(app).sessionmaker() as db:
        await BenchmarkRepository(db).add(
            scope=BenchmarkScope.PROJECT, project_id=project.id, **entry_columns(_entry(capacity))
        )
        await db.commit()


def test_entry_columns_round_trip() -> None:
    from stackweight_server.db.models import BenchmarkEntry as Row

    row = Row(scope=BenchmarkScope.PROJECT, **entry_columns(_entry(250.0)))
    assert core_entry(row) == _entry(250.0)


async def test_cost_only_without_definitions(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["load"] is None and body["sweep_status"] == "unavailable"
    assert any("no load definitions" in note for note in body["notes"])
    assert queued(app) == []


async def test_a_driver_that_the_definition_lacks_is_left_out_and_named(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    project = world.project
    assert project is not None
    await _definitions(app, project)
    pool = services(app).eval_executor
    async with client_for(app, world.viewer) as http:
        answers = [
            await http.post(
                f"/api/v1/scans/{scan[0].id}/evaluate",
                json={"load_inputs": {"driver_values": values}},
            )
            for values in ({"users": 200}, {"users": 200, "driver_3": 0, "customers": 5})
        ]
    known, stray = (answer.json() for answer in answers)
    assert [answer.status_code for answer in answers] == [200, 200], stray
    assert stray["load"]["routing"] == known["load"]["routing"]
    assert stray["notes"] == [
        *known["notes"],
        "Values for drivers the load definition does not have were ignored: customers, driver_3.",
    ]
    assert isinstance(pool, EvaluationPool)
    assert pool.restarts == 0


async def test_load_results_stored_with_project_benchmark(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    project = world.project
    assert project is not None
    version_id = await _definitions(app, project)
    await _benchmark(app, project, 400.0)
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")
        inline = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate",
            json={"load_inputs": {"driver_values": {"users": 200}}},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    load = body["load"]
    assert load is not None and body["sweep_status"] == "pending"
    util = next(
        u
        for u in load["utilisation"]
        if u["address"] == "aws_instance.api" and u["dimension"] == "api_request_per_s"
    )
    assert util["capacity"] is not None, util
    assert util["capacity"]["entry_id"] == _entry(1).id
    assert util["util_peak"] == pytest.approx(0.25)
    top = load["bottlenecks"][0]
    assert top["address"] == "aws_instance.api" and top["rank"] == 1
    assert top["saturation_scale"] == pytest.approx(4.0)
    assert queued(app) == [("evaluate_scenario", (str(scan[1].id), True))]
    assert inline.status_code == 200, inline.text
    inline_util = next(
        u for u in inline.json()["load"]["utilisation"] if u["dimension"] == "api_request_per_s"
    )
    assert inline_util["util_peak"] == pytest.approx(0.5)

    # The scan's own job comes first and uses what the scan arrived with, which had no load. The one
    # queued here follows it and uses what is in force.
    runtime = JobRuntime.from_services(services(app))
    await run_evaluate(runtime, scan[1].id, with_sweep=True)
    await run_evaluate(runtime, scan[1].id, with_sweep=True)
    async with client_for(app, world.viewer) as http:
        stored = (await http.get(f"/api/v1/evaluations/{body['evaluation_id']}")).json()
        again = (await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")).json()
    assert len(stored["sweep"]["points"]) > 1
    assert stored["load"]["bottlenecks"][0]["address"] == "aws_instance.api"
    assert again["cached"] is True and again["sweep_status"] == "ready"
    async with services(app).sessionmaker() as db:
        from stackweight_server.repositories.scans import EvaluationRepository

        record = await EvaluationRepository(db).get(uuid.UUID(body["evaluation_id"]))
        assert record is not None and record.definition_set_version_id == version_id


async def test_new_benchmark_changes_the_input_hash(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    project = world.project
    assert project is not None
    await _definitions(app, project)
    url = f"/api/v1/scans/{scan[0].id}/evaluate"
    async with client_for(app, world.viewer) as http:
        before = (await http.post(url, json={})).json()
        await _benchmark(app, project, 1000.0)
        after = (await http.post(url, json={})).json()
    assert before["input_hash"] != after["input_hash"]


async def test_scenario_naming_other_projects_definitions_conflicts(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    body = {"definition_set_version_id": str(uuid.uuid4())}
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json=body)
    assert response.status_code == 409


async def test_unknown_addresses_are_reported_not_fatal(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    body = {"toggles": {"aws_instance.gone": False}}
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json=body)
    assert response.status_code == 200, response.text
    assert any("aws_instance.gone" in note for note in response.json()["notes"])
