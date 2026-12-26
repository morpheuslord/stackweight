"""The evaluate job: evaluate a saved scenario and store the result.

For a scan's baseline this is the last ingestion step: the scan moves from ``evaluating`` to
``done`` (or ``failed``) and subscribers get the final event. For other scenarios it computes
the sweep after an interactive evaluation.

A baseline's result is also written into the history (:mod:`stackweight_server.history.noting`):
its first one is what the history shows for the scan, and a later one that moved the total of a
branch's newest scan becomes an event. The comparison with the scan before is queued next.

The first evaluation uses the load, prices and settings the scan was made with, because others
may have arrived while it waited. When one of these moved on and people watch the scan, it is
evaluated again with the present ones, which the history shows as an event.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import structlog
from dramatiq.middleware.time_limit import TimeLimitExceeded
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.alerts.watch import look_quietly
from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.evaluation.around import Around, around_now
from stackweight_server.evaluation.inputs import definition_version
from stackweight_server.evaluation.progress import ProgressTarget
from stackweight_server.evaluation.store import EvaluationInputError, Evaluations, spec_of
from stackweight_server.history.noting import note
from stackweight_server.jobs.broker import is_transient
from stackweight_server.jobs.events import ScanEvent, scan_stream
from stackweight_server.jobs.lost import STOPPED, Tries
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.scans import ScanRepository, ScenarioRepository
from stackweight_server.services.ingest import fail_scan

_log = structlog.get_logger(__name__)

EVALUATION_FAILED = "The estimate could not be computed."
TIMED_OUT = "Working out the estimate took longer than the server allows."
DONE = "The estimate is ready."


async def _made_with(
    db: AsyncSession, scan: Scan, scenario: ScenarioRecord, *, watched: bool
) -> Around | None:
    """Return what a scan was made with, while the history has no evaluation of it yet.

    A scan that nobody watches keeps it until there were prices for it as well.
    """
    if not scenario.is_baseline:
        return None
    if scan.recorded_evaluation_id is not None and (watched or scan.total_usd is not None):
        return None
    kept = await db.scalar(select(Scan.made_with).where(Scan.id == scan.id))
    return Around.model_validate(kept) if kept is not None else None


async def _present(db: AsyncSession, scan: Scan, scenario: ScenarioRecord) -> Around | None:
    """Return what the scan would be worked out with at this moment."""
    project = await db.get(Project, scan.project_id)
    if project is None:  # pragma: no cover - the scan's project cascades on delete
        return None
    await db.refresh(project)
    version = await definition_version(db, project, scenario.definition_set_version_id)
    return await around_now(db, project, version.id if version is not None else None)


async def run_evaluate(rt: JobRuntime, scenario_id: uuid.UUID, *, with_sweep: bool) -> None:
    """Evaluate a saved scenario and store the result.

    Args:
        rt: The job runtime.
        scenario_id: The scenario; a deleted one is skipped.
        with_sweep: Also compute the load sweep, when the engine supports it.

    Raises:
        Exception: Only transient database or Redis errors, so the job is retried.
    """
    tries = Tries(rt.redis, f"evaluate:{scenario_id}")
    if not await tries.begin():
        await _give_up(rt, scenario_id, STOPPED)
        return
    try:
        await _evaluate(rt, scenario_id, with_sweep=with_sweep)
    except TimeLimitExceeded:
        await _give_up(rt, scenario_id, TIMED_OUT)
        raise
    finally:
        await tries.end()


async def _give_up(rt: JobRuntime, scenario_id: uuid.UUID, message: str) -> None:
    """Mark a scan failed that still waits for this scenario's result."""
    async with rt.sessionmaker() as db:
        scenario = await ScenarioRepository(db).get(scenario_id)
        scan = await db.get(Scan, scenario.scan_id) if scenario is not None else None
    _log.warning("evaluate_given_up", scenario_id=str(scenario_id))
    if scenario is None or scan is None or not scenario.is_baseline:
        return
    if scan.status is ScanStatus.EVALUATING:
        await fail_scan(rt, scan.id, message)


async def _evaluate(rt: JobRuntime, scenario_id: uuid.UUID, *, with_sweep: bool) -> None:
    started = time.perf_counter()
    outcome = "failed"
    async with rt.sessionmaker() as db:
        scenario = await ScenarioRepository(db).get(scenario_id)
        scan = await db.get(Scan, scenario.scan_id) if scenario is not None else None
        if scenario is None or scan is None:
            _log.info("evaluate_skipped", scenario_id=str(scenario_id))
            return
        finishes_scan = scenario.is_baseline and scan.status is ScanStatus.EVALUATING
        observe = (
            rt.metrics.evaluation_seconds.labels("sweep" if with_sweep else "interactive").observe
            if rt.metrics is not None
            else None
        )
        # The baseline's progress goes to the scan's stream, where the upload page reads it.
        progress = (
            ProgressTarget(scan_stream(scan.id), rt.events.retention_seconds)
            if finishes_scan
            else None
        )
        due: list[uuid.UUID] = []
        moved_on = False
        try:
            watched = await HistoryRepository(db).watched(scan.project_id)
            around = await _made_with(db, scan, scenario, watched=scan.id in watched)
            result = await Evaluations(
                db, rt.evaluator, observe=observe, events=rt.events
            ).evaluate(
                scan,
                spec_of(scenario),
                scenario_id=scenario.id,
                with_sweep=with_sweep,
                progress=progress,
                around=around,
            )
            if finishes_scan:
                await ScanRepository(db).set_status(scan.id, ScanStatus.DONE)
            if scenario.is_baseline and result.record is not None:
                watched = await HistoryRepository(db).watched(scan.project_id)
                due = await note(
                    db,
                    scan,
                    scenario,
                    result.record,
                    result.output,
                    watched.get(scan.id),
                    watched=scan.id in watched,
                    load_version=result.load_version,
                )
            if around is not None and scan.id in watched:
                moved_on = await _present(db, scan, scenario) != around
            await db.commit()
            if moved_on:
                await asyncio.to_thread(rt.queue.evaluate_scenario, scenario.id, with_sweep=True)
            for scan_id in due:
                await asyncio.to_thread(rt.queue.compare_scan, scan_id)
            outcome = "done"
        except Exception as exc:  # pylint: disable=broad-exception-caught  # fails the job
            await db.rollback()
            if is_transient(exc):
                outcome = "retry"
                raise
            _log.warning(
                "evaluate_failed",
                scenario_id=str(scenario_id),
                error_type=type(exc).__name__,
                input_error=isinstance(exc, EvaluationInputError),
            )
            if finishes_scan:
                await fail_scan(rt, scan.id, EVALUATION_FAILED)
            return
        finally:
            if rt.metrics is not None:
                rt.metrics.job_seconds.labels("evaluate_scenario", outcome).observe(
                    time.perf_counter() - started
                )
    if scenario.is_baseline:
        await look_quietly(rt.sessionmaker, scan.project_id)
    if finishes_scan:
        await rt.events.publish(scan.id, ScanEvent(stage="done", message=DONE, progress=1.0))
