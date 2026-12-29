"""Scans whose job got lost, and jobs that take their worker down.

A scan waits for a message in Redis. The message is gone when Redis was away in the moment
after the scan was stored, lost its last second, or was down for longer than a job is tried
again. A worker that took messages in the moment Redis went away holds them and doesn't know
it. The scan would then say "Parsing" for ever. :func:`run_watch` runs beside the API and once
a minute gives every unfinished scan that no message speaks of a new one.

A job that takes its worker down, usually for want of memory, comes back when the worker does.
:class:`Tries` counts how often a job began and never ended, so that it isn't started for ever.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Final

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stackweight_server.db.models import Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.jobs.broker import DEFAULT_TIME_LIMIT_MS, JobQueue, Pending
from stackweight_server.services.cloud_scans import look_after

_log = structlog.get_logger(__name__)

WATCH_SECONDS: Final = 60.0
GRACE: Final = timedelta(seconds=60)
"""How long a scan is left alone after its last change: its message may be on the way."""
FORGOTTEN: Final = timedelta(milliseconds=2 * DEFAULT_TIME_LIMIT_MS) + GRACE
"""How long a worker may keep a job without a sign of life: the longest one, behind another."""
MAX_TRIES: Final = 3
_TRIES_KEY: Final = "sw:tries:"
_TRIES_SECONDS: Final = 24 * 3600
STOPPED: Final = (
    "The worker stopped each time it worked on this scan, which usually means that it ran out "
    "of memory. Give it more, or send a smaller part of the code."
)

_UNFINISHED: Final = (ScanStatus.QUEUED, ScanStatus.PARSING, ScanStatus.EVALUATING)


class Tries:
    """Counts the times a job was started and its worker did not live to see its end.

    Args:
        redis: Redis client.
        job: The job and what it works on.
    """

    def __init__(self, redis: Redis, job: str) -> None:
        """Keep the client and the key."""
        self._redis = redis
        self._key = _TRIES_KEY + job

    async def begin(self) -> bool:
        """Count a start; return whether the job may run."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(self._key)
            pipe.expire(self._key, _TRIES_SECONDS)
            count, _ = await pipe.execute()
        return int(count) <= MAX_TRIES

    async def end(self) -> None:
        """Forget the starts: the worker is still here."""
        with suppress(RedisError):  # one start too many counted is no reason to fail a job
            await self._redis.delete(self._key)


async def _job_of(db: AsyncSession, scan: Scan) -> uuid.UUID | None:
    """Return the id that the message of a scan's next step holds."""
    if scan.status is not ScanStatus.EVALUATING:
        return scan.id
    baseline = select(ScenarioRecord.id).where(
        ScenarioRecord.scan_id == scan.id, ScenarioRecord.is_baseline.is_(True)
    )
    return (await db.execute(baseline.limit(1))).scalar_one_or_none()


def _in_hand(job: uuid.UUID, scan: Scan, pending: Pending) -> bool:
    """Return whether a job will still be done, or is being done."""
    if str(job) in pending.waiting:
        return True
    return str(job) in pending.taken and scan.updated_at > datetime.now(UTC) - FORGOTTEN


async def queue_lost(sessionmaker: async_sessionmaker[AsyncSession], queue: JobQueue) -> int:
    """Queue the next step of each unfinished scan that no message speaks of.

    Returns:
        How many there were.
    """
    before = datetime.now(UTC) - GRACE
    stale = Scan.status.in_(_UNFINISHED), Scan.updated_at < before
    async with sessionmaker() as db:
        # The scans first, then the messages: a job that ends in between has moved its scan on,
        # which the second look at the scan sees.
        waiting = list((await db.execute(select(Scan.id).where(*stale))).scalars())
        if not waiting:
            return 0
        pending = await asyncio.to_thread(queue.pending)
        if pending is None:
            return 0
        found = 0
        for scan_id in waiting:
            scan = await db.scalar(
                select(Scan)
                .where(Scan.id == scan_id, *stale)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            job = await _job_of(db, scan) if scan is not None else None
            if scan is None or job is None or _in_hand(job, scan, pending):
                await db.rollback()
                continue
            status = scan.status
            scan.updated_at = datetime.now(UTC)
            await db.commit()
            if status is ScanStatus.EVALUATING:
                await asyncio.to_thread(queue.evaluate_scenario, job, with_sweep=True)
            else:
                await asyncio.to_thread(queue.parse_upload, job)
            _log.warning("lost_scan_queued", scan_id=str(scan_id), status=status.value)
            found += 1
    return found


async def run_watch(
    sessionmaker: async_sessionmaker[AsyncSession], queue: JobQueue, every: float = WATCH_SECONDS
) -> None:
    """Look for lost scans, and for scans of the cloud that are due, until the application stops."""
    while True:
        await asyncio.sleep(every)
        try:
            await queue_lost(sessionmaker, queue)
        except Exception as exc:  # pylint: disable=broad-exception-caught  # tried again
            _log.warning("lost_scans_unknown", error_type=type(exc).__name__)
        try:
            await look_after(sessionmaker)
        except Exception as exc:  # pylint: disable=broad-exception-caught  # tried again
            _log.warning("cloud_scans_unknown", error_type=type(exc).__name__)
