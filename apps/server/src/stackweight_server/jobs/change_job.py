"""Comparing two scans in the background.

``compare_scan`` compares a scan with the one before it as soon as both are evaluated, so the
history has its headline at once. ``compute_change`` works out a comparison somebody asked
for. Both keep the result under the same key, so neither is ever computed twice.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import structlog

from stackweight.history.model import Change
from stackweight_server.alerts.watch import look_quietly
from stackweight_server.db.models import ChangeRecord, Scan
from stackweight_server.db.models.enums import ChangeStatus
from stackweight_server.evaluation.store import EvaluationInputError, Evaluations
from stackweight_server.history.comparing import (
    CHANGE_RETENTION_SECONDS,
    FAILED,
    FIRST_SCAN,
    READY,
    Comparisons,
    change_stream,
    reporter,
    summary_of,
)
from stackweight_server.jobs.broker import is_transient
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.history import HistoryRepository

_log = structlog.get_logger(__name__)


async def _tell(rt: JobRuntime, key: str, event: ScanEvent) -> None:
    await rt.events.publish_to(
        change_stream(key), event, retention_seconds=CHANGE_RETENTION_SECONDS
    )


async def _work_out(
    rt: JobRuntime, before_id: uuid.UUID, after_id: uuid.UUID, *, same_inputs: bool
) -> tuple[str, Change] | None:
    """Return a comparison and its key, computed only when it is not stored yet.

    ``None`` means that it could not be made; the row then says ``failed``.
    """
    async with rt.sessionmaker() as db:
        work = Comparisons(db, Evaluations(db, rt.evaluator))
        before, after = await db.get(Scan, before_id), await db.get(Scan, after_id)
        if before is None or after is None:
            return None
        try:
            key = await work.key(before, after, same_inputs=same_inputs)
        except EvaluationInputError:
            return None
        record = await work.reserve(key, before, after, same_inputs=same_inputs)
        if record.status is ChangeStatus.DONE and record.result is not None:
            return key, Change.model_validate(record.result)
        record.status = ChangeStatus.RUNNING
        await db.commit()
        started = time.perf_counter()
        outcome = "failed"
        try:
            pair = await work.pair(before, after, same_inputs=same_inputs)
            tick = reporter(rt.events, key, asyncio.get_running_loop())
            change = await work.compute(pair, same_inputs=same_inputs, progress=tick)
            await work.finish(record, change, time.perf_counter() - started)
            await db.commit()
            outcome = "done"
        except Exception as exc:  # pylint: disable=broad-exception-caught  # fails the job
            await db.rollback()
            if is_transient(exc):
                outcome = "retry"
                raise
            _log.warning("change_failed", key=key, error_type=type(exc).__name__)
            failed = await work.find(key)
            if failed is not None:
                failed.status = ChangeStatus.FAILED
                await db.commit()
            await _tell(rt, key, ScanEvent(stage="failed", message=FAILED))
            return None
        finally:
            if rt.metrics is not None:
                rt.metrics.job_seconds.labels("compute_change", outcome).observe(
                    time.perf_counter() - started
                )
    await _tell(rt, key, ScanEvent(stage="done", message=READY, progress=1.0))
    return key, change


async def run_change(rt: JobRuntime, change_id: uuid.UUID) -> None:
    """Work out a comparison that was asked for; a deleted one is skipped."""
    async with rt.sessionmaker() as db:
        record = await db.get(ChangeRecord, change_id)
        if record is None:
            return
        before, after, same = record.from_scan_id, record.to_scan_id, record.same_inputs
        asked = record.key
    found = await _work_out(rt, before, after, same_inputs=same)
    if found is None or found[0] != asked:
        # Prices or settings moved on since it was asked for, so nobody will compute this key.
        async with rt.sessionmaker() as db:
            record = await db.get(ChangeRecord, change_id)
            if record is not None and record.status is ChangeStatus.QUEUED:
                await db.delete(record)
                await db.commit()
                await _tell(rt, asked, ScanEvent(stage="failed", message=FAILED))


async def run_compare_scan(rt: JobRuntime, scan_id: uuid.UUID) -> None:
    """Compare a scan with the one before it, keep the headline and look at the alerts."""
    project_id = await _compare_scan(rt, scan_id)
    if project_id is not None:
        await look_quietly(rt.sessionmaker, project_id)


async def _compare_scan(rt: JobRuntime, scan_id: uuid.UUID) -> uuid.UUID | None:
    """Do the comparison; return the project when the scan has its headline or can have none."""
    async with rt.sessionmaker() as db:
        scan = await db.get(Scan, scan_id)
        if scan is None or scan.recorded_evaluation_id is None:
            return None
        parents = await HistoryRepository(db).parents(scan_id)
        parent = await db.get(Scan, parents[0]) if parents else None
        if parent is None:
            scan.comparison = {"state": "none", "headline": FIRST_SCAN}
            await db.commit()
            return scan.project_id
        if parent.recorded_evaluation_id is None:
            return None  # its own evaluation queues this again
        scan.comparison = {"state": "working"}
        await db.commit()
        before = parent.id
    found = await _work_out(rt, before, scan_id, same_inputs=False)
    async with rt.sessionmaker() as db:
        scan = await db.get(Scan, scan_id)
        if scan is None:
            return None
        if found is None:
            scan.comparison = {"state": "failed"}
        else:
            told = await HistoryRepository(db).last_event(before, until=scan.created_at)
            since = told.after_usd if told is not None else None
            scan.comparison = summary_of(found[1], found[0], since)
        await db.commit()
        return scan.project_id
