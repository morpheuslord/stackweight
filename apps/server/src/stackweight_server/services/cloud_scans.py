"""Readings of the running cloud in the background: their life, whoever asks for them.

A scan is a row in the database and nothing else. Somebody asks for one and gets an answer at
once; a scanner takes it, says every few seconds that it still works on it, and sends what it
read. Each step is one change of the row, so that it can be asked for again without harm, and a
server or a scanner that starts again goes on from there:

- a scanner that says nothing any more is taken to be gone. Its scan waits for another try, once,
  and then fails with the reason;
- what a scan read replaces the reading before only when it is complete;
- a project has one scan at a time, and an account is read by one scan at a time.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import structlog
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stackweight.models.parsed_stack import ParsedStack
from stackweight.security import LiveCloud
from stackweight.security.evidence import KEPT_DAYS
from stackweight.security.running import CloudgRun, scope_of
from stackweight_server.db.models import AgentKey, CloudReading, CloudScan, Project
from stackweight_server.db.models.enums import CloudScanStatus
from stackweight_server.db.models.history import MAIN_BRANCH
from stackweight_server.history.refs import resolve
from stackweight_server.problems import ConflictProblem, NotFoundProblem
from stackweight_server.project_settings import CloudSecurity, ProjectSettings
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.scans import ScanRepository

_log = structlog.get_logger(__name__)

ACTIVE: Final = (CloudScanStatus.WAITING, CloudScanStatus.RUNNING)
CONNECTED: Final = timedelta(minutes=2)
"""A scanner asks for work far more often than this."""
SILENT: Final = timedelta(minutes=5)
"""How long a scanner may say nothing about its scan before it is taken to be gone."""
NOBODY: Final = timedelta(minutes=30)
"""How long a scan waits when no scanner is connected."""
LOGS_KEPT: Final = timedelta(days=KEPT_DAYS)
"""How long the counts of logs, and the names of who changed something, stay in a reading."""
LONGEST: Final = timedelta(hours=4)
MOST_TRIES: Final = 2
EVERY: Final = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
_CLAIMS: Final = 7_501_542
"""The advisory lock under which scans are handed out, one by one."""

NOT_ANSWERING: Final = (
    "The scanner stopped answering while it read the account, twice. Its log says why; a common "
    "reason is too little memory."
)
NO_SCANNER: Final = (
    "No scanner is connected. Start the security-scan profile, with a key of this project that "
    "has the scope security.scan."
)
TOO_LONG: Final = (
    "Reading the account took longer than 4 hours. Read fewer regions, or no full scan."
)


def settings_of(project: Project) -> CloudSecurity:
    """Return what a project says about reading its cloud."""
    return ProjectSettings.of(project.settings).cloud_security


async def scope_for(db: AsyncSession, project: Project) -> dict[str, Any]:
    """Return what to read for a project: where the newest scan of its code is deployed to.

    Raises:
        ConflictProblem: There is no code yet, or nothing in it is in a cloud that can be read.
    """
    settings = settings_of(project)
    scan = await resolve(db, project.id, MAIN_BRANCH)
    record = await ScanRepository(db).get_parsed_stack(scan.id)
    if record is None:
        raise ConflictProblem(
            f"Scan #{scan.number} was not read, so nobody knows where the code runs.",
            extra={"code": "not_read"},
        )
    stack = await asyncio.to_thread(ParsedStack.model_validate, record.document)
    try:
        scope = scope_of(stack, ",".join(settings.regions) or None, ())
    except CloudgRun as exc:
        raise ConflictProblem(f"{str(exc).capitalize()}.", extra={"code": "no_cloud"}) from exc
    return {
        "clouds": list(scope.providers),
        "regions": list(scope.regions),
        "clusters": scope.clusters,
        "depth": settings.depth,
    }


async def scanner_seen(db: AsyncSession, project_id: uuid.UUID) -> datetime | None:
    """Return when a scanner last asked for this project's work; ``None`` without a key for one."""
    now = datetime.now(UTC)
    rows = await db.execute(
        select(AgentKey.last_used_at, AgentKey.created_at).where(
            AgentKey.project_id == project_id,
            AgentKey.revoked_at.is_(None),
            AgentKey.expires_at > now,
            AgentKey.scopes.contains([AgentKeyScope.SECURITY_SCAN.value]),
        )
    )
    return max((used for used, _ in rows if used is not None), default=None)


async def start(
    db: AsyncSession, project: Project, *, by: uuid.UUID | None, scheduled: bool = False
) -> CloudScan:
    """Ask for a reading of a project's cloud. The caller commits.

    Raises:
        ConflictProblem: One waits or runs already, or there is nothing to read.
    """
    scan = CloudScan(
        project_id=project.id,
        status=CloudScanStatus.WAITING,
        requested_by=by,
        scheduled=scheduled,
        scope=await scope_for(db, project),
        accounts=[],
        attempt=0,
        step="Waiting for the scanner",
    )
    db.add(scan)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictProblem(
            "This cloud is being read already. Wait for it, or cancel it first.",
            extra={"code": "scan_active"},
        ) from exc
    return scan


async def claim(
    db: AsyncSession,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    accounts: Sequence[str],
    *,
    new: bool,
) -> CloudScan | None:
    """Hand the project's waiting scan to a scanner; ``None`` when there is none.

    Args:
        db: Database session. This commits.
        project_id: The project of the scanner's key.
        key_id: The key.
        accounts: The accounts that the scanner is signed in to. Nothing is handed out while
            another scan reads one of them.
        new: Whether the scanner has just started, so what it worked on before is lost.
    """
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CLAIMS})
    now = datetime.now(UTC)
    if new:
        lost = await db.scalars(
            select(CloudScan).where(
                CloudScan.project_id == project_id,
                CloudScan.taken_by == key_id,
                CloudScan.status == CloudScanStatus.RUNNING,
            )
        )
        for one in lost:
            _try_again(one, now)
        await db.flush()
    scan = await db.scalar(
        select(CloudScan)
        .where(CloudScan.project_id == project_id, CloudScan.status == CloudScanStatus.WAITING)
        .with_for_update()
    )
    project = await db.get(Project, project_id) if scan is not None else None
    if scan is None or project is None:
        await db.commit()
        return None
    if not settings_of(project).enabled:
        cancel(scan)
        await db.commit()
        return None
    busy = await db.scalars(
        select(CloudScan.accounts).where(CloudScan.status == CloudScanStatus.RUNNING)
    )
    if set(accounts) & {a for held in busy for a in held}:
        scan.step = "Waiting for another project's scan of the same account"
        await db.commit()
        return None
    scan.status = CloudScanStatus.RUNNING
    scan.accounts = sorted(set(accounts))
    scan.taken_by = key_id
    scan.attempt += 1
    scan.step, scan.done = "Starting", 0
    scan.started_at = scan.seen_at = now
    await db.commit()
    return scan


async def of_scanner(db: AsyncSession, scan_id: uuid.UUID, project_id: uuid.UUID) -> CloudScan:
    """Return a scan for its scanner, locked.

    Raises:
        NotFoundProblem: The key's project has no such scan.
    """
    scan = await db.scalar(
        select(CloudScan)
        .where(CloudScan.id == scan_id, CloudScan.project_id == project_id)
        .with_for_update()
    )
    if scan is None:
        raise NotFoundProblem("The scan does not exist.")
    return scan


async def progress(
    db: AsyncSession, scan: CloudScan, key_id: uuid.UUID, step: str, done: int | None
) -> bool:
    """Note how far a scan is; return whether the scanner is to go on. This commits.

    A scan that was cancelled, given up or taken over says no.
    """
    goes_on = scan.status is CloudScanStatus.RUNNING and scan.taken_by == key_id
    if goes_on:
        scan.step, scan.done, scan.seen_at = step[:300], done, datetime.now(UTC)
    await db.commit()
    return goes_on


async def finish(db: AsyncSession, scan: CloudScan, key_id: uuid.UUID, live: LiveCloud) -> None:
    """Keep what a scan read and end it. The caller commits.

    Sent twice, as after an answer that was lost on the way, it changes nothing the second time.

    Raises:
        ConflictProblem: The scan was cancelled or given up; the reading is not kept.
    """
    if scan.taken_by == key_id and scan.status is CloudScanStatus.DONE:
        return
    if scan.taken_by != key_id or scan.status is not CloudScanStatus.RUNNING:
        raise ConflictProblem(
            "This scan is not running any more.", extra={"code": "scan_not_running"}
        )
    now = datetime.now(UTC)
    scan.status, scan.step, scan.done = CloudScanStatus.DONE, None, 100
    scan.finished_at = scan.seen_at = now
    await keep(db, scan.project_id, live, scan.id)


async def keep(
    db: AsyncSession, project_id: uuid.UUID, live: LiveCloud, scan_id: uuid.UUID | None = None
) -> CloudReading:
    """Put a reading in place of the one before. The caller commits."""
    packed = await asyncio.to_thread(live.packed)
    found = await db.scalar(
        select(CloudReading).where(CloudReading.project_id == project_id).with_for_update()
    )
    if found is None:
        found = CloudReading(project_id=project_id)
        db.add(found)
    found.scan_id, found.read_at, found.document = scan_id, live.read_at, packed
    found.logs_until = live.logs.last + LOGS_KEPT if live.logs is not None else None
    await db.flush()
    return found


def fail(scan: CloudScan, error: str) -> None:
    """End a scan with a reason. The reading before stays."""
    scan.status, scan.error, scan.step = CloudScanStatus.FAILED, error[:4000], None
    scan.finished_at = datetime.now(UTC)


def cancel(scan: CloudScan) -> None:
    """End a scan because nobody wants it any more. The reading before stays."""
    scan.status, scan.step = CloudScanStatus.CANCELLED, None
    scan.finished_at = datetime.now(UTC)


def _try_again(scan: CloudScan, now: datetime) -> None:
    """Let a scan whose scanner is gone wait for another, or end it after the second time."""
    if scan.attempt >= MOST_TRIES:
        fail(scan, NOT_ANSWERING)
        return
    scan.status, scan.taken_by, scan.accounts = CloudScanStatus.WAITING, None, []
    scan.step, scan.done = "The scanner stopped; waiting to try again", None
    scan.seen_at = now


# -- what nobody asks for ------------------------------------------------------------------------


async def look_after(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """End or repeat the scans that nobody works on any more, and start those that are due.

    Returns:
        How many scans changed.
    """
    now = datetime.now(UTC)
    changed = 0
    async with sessionmaker() as db:
        active = await db.scalars(
            select(CloudScan).where(CloudScan.status.in_(ACTIVE)).with_for_update(skip_locked=True)
        )
        for scan in active:
            before = scan.status, scan.attempt
            if scan.status is CloudScanStatus.WAITING:
                since = max(scan.created_at, scan.seen_at or scan.created_at)
                seen = await scanner_seen(db, scan.project_id)
                if now - since > NOBODY and (seen is None or now - seen > CONNECTED):
                    fail(scan, NO_SCANNER)
            elif scan.started_at is not None and now - scan.started_at > LONGEST:
                fail(scan, TOO_LONG)
            elif scan.seen_at is not None and now - scan.seen_at > SILENT:
                _try_again(scan, now)
            if (scan.status, scan.attempt) != before:
                changed += 1
                _log.warning("cloud_scan_lost", scan_id=str(scan.id), status=scan.status.value)
        await db.commit()
    await _drop_logs(sessionmaker, now)
    return changed + await _start_due(sessionmaker, now)


async def _drop_logs(sessionmaker: async_sessionmaker[AsyncSession], now: datetime) -> None:
    """Take what logs said out of a reading when it is too old to keep. The rest stays."""
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(CloudReading)
            .where(CloudReading.logs_until < now)
            .limit(20)
            .with_for_update(skip_locked=True)
        )
        for reading in rows:
            live = await asyncio.to_thread(LiveCloud.unpacked, reading.document)
            without = live.model_copy(update={"logs": None})
            reading.document = await asyncio.to_thread(without.packed)
            reading.logs_until = None
            _log.info("cloud_reading_logs_dropped", project_id=str(reading.project_id))
        await db.commit()


async def _start_due(sessionmaker: async_sessionmaker[AsyncSession], now: datetime) -> int:
    started = 0
    security = Project.settings["cloud_security"]
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(Project.id).where(
                security["enabled"].as_boolean().is_(True),
                security["schedule"].as_string().in_(list(EVERY)),
            )
        )
        ids = list(rows)
    for project_id in ids:
        async with sessionmaker() as db:
            project = await db.get(Project, project_id)
            if project is None or not await _is_due(db, project, now):
                continue
            try:
                scan = await start(db, project, by=None, scheduled=True)
                await db.commit()
            except (ConflictProblem, NotFoundProblem) as exc:
                await db.rollback()
                _log.info("cloud_scan_not_due", project_id=str(project_id), why=exc.detail)
                continue
            started += 1
            _log.info("cloud_scan_scheduled", scan_id=str(scan.id))
    return started


async def _is_due(db: AsyncSession, project: Project, now: datetime) -> bool:
    """Whether a project's schedule asks for a scan, and a scanner is there to do it."""
    every = EVERY.get(settings_of(project).schedule)
    if every is None:
        return False
    seen = await scanner_seen(db, project.id)
    if seen is None or now - seen > CONNECTED:
        return False
    last = await db.scalar(
        select(CloudScan.created_at)
        .where(CloudScan.project_id == project.id)
        .order_by(CloudScan.created_at.desc())
        .limit(1)
    )
    return last is None or now - last >= every


async def forget(db: AsyncSession, project_id: uuid.UUID) -> None:
    """Delete a project's reading and end its scan. The caller commits."""
    await db.execute(
        update(CloudScan)
        .where(CloudScan.project_id == project_id, CloudScan.status.in_(ACTIVE))
        .values(status=CloudScanStatus.CANCELLED, finished_at=datetime.now(UTC), step=None)
    )
    reading = await db.scalar(select(CloudReading).where(CloudReading.project_id == project_id))
    if reading is not None:
        await db.delete(reading)
