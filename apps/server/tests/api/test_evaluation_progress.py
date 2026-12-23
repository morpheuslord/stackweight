"""Progress of evaluations: the scan's baseline job and interactive evaluations.

The ``app`` fixture uses the default evaluator, so interactive evaluations run in the process
pool and publish their progress with the pool's own Redis client; the evaluate job runs the
engine in a thread and publishes through the loop.
"""

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world

from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.events import ScanEvent, evaluation_stream, scan_stream
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.load import DefinitionRepository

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
TOKEN = "tok_" + "a" * 20


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    project = world.project
    assert project is not None
    await _definitions(app, project)
    return await stored_scan(app, project, parsed_stack(tmp_path))


async def _definitions(app: FastAPI, project: Project) -> None:
    async with services(app).sessionmaker() as db:
        repo = DefinitionRepository(db)
        dset = await repo.add_set(project.id, "main")
        await repo.add_version(dset.id, DEFINITIONS, {}, created_by=None)
        await db.commit()


async def _collect(app: FastAPI, stream: str) -> tuple[asyncio.Task[None], list[ScanEvent]]:
    seen: list[ScanEvent] = []
    ready = asyncio.Event()

    async def consume() -> None:
        subscription = services(app).events.subscribe_to(stream, max_seconds=30)
        ready.set()
        async for event in subscription:
            seen.append(event)

    task = asyncio.create_task(consume())
    await ready.wait()
    await asyncio.sleep(0.2)  # let the subscription open
    return task, seen


def _sse(text: str) -> list[dict]:  # type: ignore[type-arg]
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


async def test_baseline_job_reports_steps_before_done(
    app: FastAPI, scan: tuple[Scan, ScenarioRecord]
) -> None:
    task, seen = await _collect(app, scan_stream(scan[0].id))
    await run_evaluate(JobRuntime.from_services(services(app)), scan[1].id, with_sweep=True)
    await asyncio.wait_for(task, 10)
    evaluating = [e for e in seen if e.stage == "evaluating"]
    steps = [e.step for e in evaluating]
    assert "sweep" in steps and steps[0] == "scenario"
    sweep = next(e for e in evaluating if e.step == "sweep")
    assert sweep.total == 20 and sweep.done is not None
    assert sweep.message.startswith("Load sweep: point ")
    fractions = [e.progress or 0.0 for e in evaluating]
    assert fractions == sorted(fractions)
    assert seen[-1].stage == "done"
    last = await services(app).events.last(scan[0].id)
    assert last is not None and last.stage == "done"


async def test_inline_sweep_with_progress_token(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    assert world.viewer is not None
    stream = evaluation_stream(f"user:{world.viewer.id}", TOKEN)
    task, seen = await _collect(app, stream)
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate",
            params={"sweep": "true", "progress": TOKEN},
            json={},
        )
        replay = await http.get(f"/api/v1/evaluation-progress/{TOKEN}/events")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sweep_status"] == "ready"
    assert len(body["sweep"]["points"]) == 20
    await asyncio.wait_for(task, 10)
    stages = [e.stage for e in seen]
    assert stages[0] == "queued" and stages[-1] == "done"
    assert any(e.step == "sweep" for e in seen)
    # The pool process publishes the sweep's first, coarse points before the rest.
    partial = [e for e in seen if e.sweep is not None]
    assert len(partial) == 1 and partial[0].step == "sweep"
    coarse = partial[0].sweep
    assert coarse is not None and len(coarse.points) == 5
    scales = [p["scale"] for p in body["sweep"]["points"]]
    assert [p.scale for p in coarse.points] == [scales[i] for i in (0, 4, 9, 14, 19)]
    assert seen.index(partial[0]) < len(seen) - 1
    assert replay.status_code == 200
    assert replay.headers["content-type"].startswith("text/event-stream")
    assert [e["stage"] for e in _sse(replay.text)] == ["done"]


async def test_inline_without_sweep_or_token(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json={})
    assert response.status_code == 200, response.text
    assert response.json()["sweep_status"] == "not_requested"
    assert response.json()["sweep"] is None


async def test_progress_is_kept_apart_per_caller(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    assert world.viewer is not None and world.editor is not None
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate", params={"progress": TOKEN}, json={}
        )
    assert response.status_code == 200, response.text
    events = services(app).events
    mine = await events.last_of(evaluation_stream(f"user:{world.viewer.id}", TOKEN))
    theirs = await events.last_of(evaluation_stream(f"user:{world.editor.id}", TOKEN))
    assert mine is not None and mine.stage == "done"
    assert theirs is None


async def test_failed_evaluation_reports_failed(app: FastAPI, world: ProjectWorld) -> None:
    project = world.project
    assert project is not None and world.viewer is not None
    async with services(app).sessionmaker() as db:
        from stackweight_server.db.models.enums import ScanSource
        from stackweight_server.repositories.scans import ScanRepository

        bare = await ScanRepository(db).add(project.id, ScanSource.AGENT)
        await db.commit()
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{bare.id}/evaluate", params={"progress": TOKEN}, json={}
        )
    assert response.status_code == 409
    last = await services(app).events.last_of(evaluation_stream(f"user:{world.viewer.id}", TOKEN))
    assert last is not None and last.stage == "failed"
    assert "trace" not in last.message.lower()


@pytest.mark.parametrize("token", ["short", "a" * 65, "has space in it xx", "../../etc/passwd/xx"])
async def test_progress_token_is_checked(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord], token: str
) -> None:
    async with client_for(app, world.viewer) as http:
        evaluate = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate", params={"progress": token}, json={}
        )
        stream = await http.get(f"/api/v1/evaluation-progress/{token}/events")
    assert evaluate.status_code == 422
    assert stream.status_code in (404, 422)


async def test_progress_stream_needs_a_session(app: FastAPI) -> None:
    async with client_for(app) as http:
        response = await http.get(f"/api/v1/evaluation-progress/{TOKEN}/events")
    assert response.status_code == 401


def test_stream_names_do_not_mix() -> None:
    scan_id = uuid.uuid4()
    assert scan_stream(scan_id) != evaluation_stream("user:x", str(scan_id))


async def test_dead_pool_process_is_retried_on_new_processes(
    app: FastAPI,
    world: ProjectWorld,
    scan: tuple[Scan, ScenarioRecord],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from server_support import crash

    from stackweight_server.evaluation import store
    from stackweight_server.evaluation.worker import EvaluationPool

    pool = services(app).eval_executor
    assert isinstance(pool, EvaluationPool)
    monkeypatch.setenv(crash.MARKER_ENV, str(tmp_path / "crashed"))
    monkeypatch.setattr(store, "evaluate_in_worker", crash.crash_once)
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate", params={"progress": TOKEN}, json={}
        )
    assert response.status_code == 200, response.text
    assert (tmp_path / "crashed").exists()
    assert pool.restarts == 1


async def test_pool_dying_twice_answers_503_and_reports_failed(
    app: FastAPI,
    world: ProjectWorld,
    scan: tuple[Scan, ScenarioRecord],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server_support import crash

    from stackweight_server.evaluation import store
    from stackweight_server.evaluation.worker import EvaluationPool
    from stackweight_server.services.evaluation import STOPPED

    assert world.viewer is not None
    pool = services(app).eval_executor
    assert isinstance(pool, EvaluationPool)
    monkeypatch.setattr(store, "evaluate_in_worker", crash.crash)
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/evaluate", params={"progress": TOKEN}, json={}
        )
        assert response.status_code == 503
        assert response.json()["detail"] == STOPPED
        assert response.json()["retryable"] is True
        last = await services(app).events.last_of(
            evaluation_stream(f"user:{world.viewer.id}", TOKEN)
        )
        assert last is not None and last.stage == "failed" and last.message == STOPPED
        assert pool.restarts == 2
        assert not pool.broken
        monkeypatch.undo()
        again = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json={})
    assert again.status_code == 200, again.text
