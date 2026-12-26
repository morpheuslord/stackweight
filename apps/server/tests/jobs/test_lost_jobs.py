"""Scans whose job got lost, and jobs that take their worker down each time."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from dramatiq.middleware.time_limit import TimeLimitExceeded
from fastapi import FastAPI
from server_support.actors import services
from server_support.scans import parsed_stack, queued, stack_zip, stored_scan
from server_support.world import build_project_world
from sqlalchemy import update

from stackweight_server.db.models import Scan
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.evaluation.store import Evaluations
from stackweight_server.jobs.broker import MAINTENANCE_CHANCE, JobQueue, create_broker
from stackweight_server.jobs.evaluate_job import TIMED_OUT, run_evaluate
from stackweight_server.jobs.lost import FORGOTTEN, MAX_TRIES, STOPPED, Tries, queue_lost
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.runtime import JobRuntime, upload_path
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.settings import Settings


async def _scan(app: FastAPI, scan_id: uuid.UUID) -> Scan:
    async with services(app).sessionmaker() as db:
        scan = await db.get(Scan, scan_id)
        assert scan is not None
        return scan


def _waiting(queue: JobQueue) -> frozenset[str]:
    pending = queue.pending()
    assert pending is not None
    return pending.waiting


async def _aged(
    app: FastAPI,
    *scans: uuid.UUID,
    status: ScanStatus | None = None,
    age: timedelta = timedelta(minutes=10),
) -> None:
    """Make scans look as if nothing happened to them for ten minutes."""
    values: dict[str, object] = {"updated_at": datetime.now(UTC) - age}
    if status is not None:
        values["status"] = status
    async with services(app).sessionmaker() as db:
        await db.execute(update(Scan).where(Scan.id.in_(scans)).values(**values))
        await db.commit()


async def _uploaded(app: FastAPI, project_id: uuid.UUID) -> uuid.UUID:
    svc = services(app)
    async with svc.sessionmaker() as db:
        scan = await ScanRepository(db).add(project_id, ScanSource.UPLOAD)
        await db.commit()
    path = upload_path(svc.settings, scan.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(stack_zip())
    return scan.id


async def test_scans_without_a_message_are_queued_again(
    app: FastAPI, settings: Settings, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    svc = services(app)
    waiting, reading, lost, fresh = [await _uploaded(app, world.project.id) for _ in range(4)]
    stored, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))
    done, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))
    await _aged(app, waiting, lost, stored.id)
    await _aged(app, reading, status=ScanStatus.PARSING)
    await _aged(app, done.id, status=ScanStatus.DONE)
    queue = JobQueue(create_broker(settings))
    queue.parse_upload(waiting)
    assert _waiting(queue) == {str(waiting)}

    assert await queue_lost(svc.sessionmaker, queue) == 3
    assert _waiting(queue) == {str(i) for i in (waiting, reading, lost, baseline.id)}
    assert str(fresh) not in _waiting(queue)
    # Their messages wait now, and looking again finds nothing.
    await _aged(app, reading, lost, stored.id)
    assert await queue_lost(svc.sessionmaker, queue) == 0


async def test_a_job_tried_again_later_is_not_lost(app: FastAPI, settings: Settings) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    scan_id = await _uploaded(app, world.project.id)
    await _aged(app, scan_id)
    queue = JobQueue(create_broker(settings))
    queue._send("default", "parse_upload", str(scan_id), delay_ms=60_000)
    assert await queue_lost(services(app).sessionmaker, queue) == 0


async def test_a_job_that_its_worker_forgot_is_queued_again(
    app: FastAPI, settings: Settings
) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    scan_id = await _uploaded(app, world.project.id)
    queue = JobQueue(create_broker(settings))
    queue.parse_upload(scan_id)
    # A worker takes the message, and its connection breaks before it reads the answer.
    assert len(queue.broker.do_fetch("default", 1)) == 1  # type: ignore[attr-defined]
    pending = queue.pending()
    assert pending is not None and pending.taken == {str(scan_id)} and not pending.waiting
    sessions = services(app).sessionmaker
    await _aged(app, scan_id, status=ScanStatus.PARSING)
    assert await queue_lost(sessions, queue) == 0  # it may still be at work
    await _aged(app, scan_id, age=FORGOTTEN)
    assert await queue_lost(sessions, queue) == 1
    assert _waiting(queue) == {str(scan_id)}


def test_the_jobs_of_a_dead_worker_are_looked_for_often(settings: Settings) -> None:
    broker = create_broker(settings)
    assert broker.maintenance_chance == MAINTENANCE_CHANCE >= 50_000  # type: ignore[attr-defined]


async def test_a_job_that_stops_its_worker_each_time_is_given_up(
    app: FastAPI, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    rt = JobRuntime.from_services(services(app))
    upload = await _uploaded(app, world.project.id)
    stored, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))
    for job in (f"parse:{upload}", f"evaluate:{baseline.id}"):
        for _ in range(MAX_TRIES):
            assert await Tries(rt.redis, job).begin()
    await run_parse(rt, upload)
    await run_evaluate(rt, baseline.id, with_sweep=False)
    for scan_id in (upload, stored.id):
        scan = await _scan(app, scan_id)
        assert (scan.status, scan.error) == (ScanStatus.FAILED, STOPPED)
        event = await rt.events.last(scan_id)
        assert event is not None and event.stage == "failed"
    assert not upload_path(rt.settings, upload).exists()


async def test_starts_that_ended_are_forgotten(app: FastAPI) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    rt = JobRuntime.from_services(services(app))
    upload = await _uploaded(app, world.project.id)
    await run_parse(rt, upload)
    name, args = queued(app)[-1]
    assert name == "evaluate_scenario"
    for _ in range(MAX_TRIES + 1):
        await run_evaluate(rt, uuid.UUID(str(args[0])), with_sweep=False)
    assert (await _scan(app, upload)).status is ScanStatus.DONE
    assert await rt.redis.keys("sw:tries:*") == []


async def test_an_evaluation_over_the_time_limit_fails_its_scan(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    stored, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))

    async def too_long(*_: object, **__: object) -> None:
        raise TimeLimitExceeded

    monkeypatch.setattr(Evaluations, "evaluate", too_long)
    with pytest.raises(TimeLimitExceeded):
        await run_evaluate(JobRuntime.from_services(services(app)), baseline.id, with_sweep=False)
    scan = await _scan(app, stored.id)
    assert (scan.status, scan.error) == (ScanStatus.FAILED, TIMED_OUT)
