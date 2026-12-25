"""The evaluate job: evaluate a saved scenario and store the result.

For a scan's baseline this is the last ingestion step: the scan moves from ``evaluating`` to
``done`` (or ``failed``) and subscribers get the final event. For other scenarios it computes
the sweep after an interactive evaluation.

A baseline's result is also written into the history (:mod:`stackweight_server.history.noting`):
its first one is what the history shows for the scan, and a later one that moved the total of a
branch's newest scan becomes an event. The comparison with the scan before is queued next.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import structlog

from stackweight_server.alerts.watch import look_quietly
from stackweight_server.db.models import Scan
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.evaluation.progress import ProgressTarget
from stackweight_server.evaluation.store import EvaluationInputError, Evaluations, spec_of
from stackweight_server.history.noting import note
from stackweight_server.jobs.broker import is_transient
from stackweight_server.jobs.events import ScanEvent, scan_stream
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.scans import ScanRepository, ScenarioRepository
from stackweight_server.services.ingest import fail_scan

_log = structlog.get_logger(__name__)

EVALUATION_FAILED = "The estimate could not be computed."
DONE = "The estimate is ready."


async def run_evaluate(rt: JobRuntime, scenario_id: uuid.UUID, *, with_sweep: bool) -> None:
    """Evaluate a saved scenario and store the result.

    Args:
        rt: The job runtime.
        scenario_id: The scenario; a deleted one is skipped.
        with_sweep: Also compute the load sweep, when the engine supports it.

    Raises:
        Exception: Only transient database or Redis errors, so the job is retried.
    """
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
        try:
            result = await Evaluations(
                db, rt.evaluator, observe=observe, events=rt.events
            ).evaluate(
                scan,
                spec_of(scenario),
                scenario_id=scenario.id,
                with_sweep=with_sweep,
                progress=progress,
            )
            if finishes_scan:
                await ScanRepository(db).set_status(scan.id, ScanStatus.DONE)
            due: list[uuid.UUID] = []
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
            await db.commit()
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
