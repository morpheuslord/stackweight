"""Readings of the running cloud in the background: their life, whoever asks for them.

A scan is a row in the database and nothing else. Somebody asks for one and gets an answer at
once; a scanner takes it, says every few seconds that it still works on it, and sends what it
read. Each step is one change of the row, so that it can be asked for again without harm, and a
server or a scanner that starts again goes on from there:

- a scanner that says nothing any more is taken to be gone. Its scan waits for another try, once,
  and then fails with the reason;
- what a scan read replaces the reading before only when it is complete;
- an environment of a project has one scan at a time, and an account is read by one scan at a time.

A scan and a reading belong to an environment, such as ``prod``. The empty name stands for every
environment that has no reading of its own.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import structlog
from sqlalchemy import and_, delete, func, or_, select, text, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from stackweight.environments.names import canonical
from stackweight.models.parsed_stack import ParsedStack
from stackweight.security import LiveCloud
from stackweight.security.evidence import KEPT_DAYS
from stackweight.security.running import CloudgRun, scope_of
from stackweight_server.cloud_identity.kept import accounts_of, signed_in
from stackweight_server.db.models import (
    AgentKey,
    CloudReading,
    CloudScan,
    CloudSignIn,
    ParsedStackRecord,
    Project,
    Scan,
)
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
_LOOKED_AT: Final = 50
"""How many waiting scans one question for work looks at."""
EVERY: Final = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
_CLAIMS: Final = 7_501_542
"""The advisory lock under which scans are handed out, one by one."""

NOT_ANSWERING: Final = (
    "The scanner stopped answering while it read the account, twice. Its log says why; a common "
    "reason is too little memory."
)
NO_SCANNER: Final = (
    "No scanner is connected. Start the security-scan profile with a scanner key: one of this "
    "project, or, when the project has its sign-in on this page, one for every project."
)
NO_SCANNER_FOR: Final = (
    "No scanner is connected for the environment {0}. Add a sign-in for it on this page, or start "
    "a scanner with SCANNER_ENVIRONMENT={0} and a key of its own."
)
TOO_LONG: Final = (
    "Reading the account took longer than 4 hours. Read fewer regions, or no full scan."
)


def settings_of(project: Project) -> CloudSecurity:
    """Return what a project says about reading its cloud."""
    return ProjectSettings.of(project.settings).cloud_security


def environment_of(name: str | None) -> str:
    """Return the name under which an environment is kept: ``prod`` for ``Production`` as well.

    ``None`` and an empty name are the reading for every environment without one of its own.
    """
    return canonical(name or "")[:100]


def no_scanner(environment: str) -> str:
    """Say that nobody is there to read an environment."""
    return NO_SCANNER_FOR.format(environment) if environment else NO_SCANNER


async def _code_of(db: AsyncSession, project_id: uuid.UUID, environment: str) -> Scan:
    """Return the newest scan of the code that was read for an environment, or the newest one."""
    newest = await resolve(db, project_id, MAIN_BRANCH)
    if not environment or environment_of(newest.environment) == environment:
        return newest
    names = await db.scalars(
        select(Scan.environment)
        .where(Scan.project_id == project_id, Scan.environment.is_not(None))
        .distinct()
    )
    same = [n for n in names if environment_of(n) == environment]
    found = await db.scalar(
        select(Scan)
        .where(Scan.project_id == project_id, Scan.environment.in_(same))
        .where(Scan.id.in_(select(ParsedStackRecord.scan_id)))
        .order_by(Scan.number.desc())
        .limit(1)
    )
    return found or newest


async def scope_for(db: AsyncSession, project: Project, environment: str = "") -> dict[str, Any]:
    """Return what to read for a project: where the newest scan of its code is deployed to.

    For an environment that is the newest scan that was read for it, when there is one.

    Raises:
        ConflictProblem: There is no code yet, or nothing in it is in a cloud that can be read.
    """
    settings = settings_of(project)
    scan = await _code_of(db, project.id, environment)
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


async def scanners(db: AsyncSession, project_id: uuid.UUID) -> dict[str, datetime]:
    """Return for which environments scanners asked for this project's work, and when last.

    A scanner that names none, or is too old to name one, is there for the empty name, and for
    every environment with a sign-in of its own. One with a key for every project is there only
    for those. A key that never asked for work is no scanner's yet.
    """
    now = datetime.now(UTC)
    rows = await db.execute(
        select(AgentKey.scanner_environment, AgentKey.last_used_at, AgentKey.project_id).where(
            or_(
                AgentKey.project_id == project_id,
                and_(AgentKey.project_id.is_(None), AgentKey.user_id.is_(None)),
            ),
            AgentKey.revoked_at.is_(None),
            AgentKey.expires_at > now,
            AgentKey.scopes.contains([AgentKeyScope.SECURITY_SCAN.value]),
        )
    )
    signed = await environments_signed_in(db, project_id)
    seen: dict[str, datetime] = {}
    for environment, used, key_project in rows:
        if environment is None or used is None:
            continue
        reads = {e for e in signed if environment in ("", e)}
        if key_project is not None:
            reads.add(environment)
        for one in reads:
            seen[one] = max(used, seen.get(one, used))
    return seen


async def environments_signed_in(db: AsyncSession, project_id: uuid.UUID) -> set[str]:
    """Return the environments that a project has a sign-in of its own for."""
    rows = await db.scalars(
        select(CloudSignIn.environment).where(CloudSignIn.project_id == project_id).distinct()
    )
    return set(rows)


async def start(
    db: AsyncSession,
    project: Project,
    *,
    by: uuid.UUID | None,
    scheduled: bool = False,
    environment: str = "",
) -> CloudScan:
    """Ask for a reading of a project's cloud. The caller commits.

    Raises:
        ConflictProblem: One waits or runs already, or there is nothing to read.
    """
    scan = CloudScan(
        project_id=project.id,
        environment=environment,
        status=CloudScanStatus.WAITING,
        requested_by=by,
        scheduled=scheduled,
        scope=await scope_for(db, project, environment),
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


@dataclass(frozen=True, slots=True)
class Worker:
    """A scanner that asks for work.

    Attributes:
        key_id: Its key.
        project_id: The project of the key; ``None`` for a key that is for every project.
        environment: The environment that it is signed in to itself.
        sign_ins: Whether it can read with a sign-in from the server. An older one can't.
    """

    key_id: uuid.UUID
    project_id: uuid.UUID | None
    environment: str = ""
    sign_ins: bool = True


@dataclass(frozen=True, slots=True)
class Work:
    """A scan for a scanner, and with whose sign-in it reads which cloud."""

    scan: CloudScan
    sign_ins: list[str]
    """The clouds that the project has a sign-in for."""
    own: bool
    """Whether the scanner may read the others with its own."""


def _for(worker: Worker) -> ColumnElement[bool]:
    """Return which scans a scanner may take.

    With a sign-in of the project, a scanner that names no environment can read any of them. The
    scanner's own sign-in is only good for the project of its key and the environment it names:
    otherwise anybody with a project here could have somebody else's account read.
    """
    signed = (
        select(CloudSignIn.id)
        .where(
            CloudSignIn.project_id == CloudScan.project_id,
            CloudSignIn.environment == CloudScan.environment,
        )
        .exists()
    )
    same = CloudScan.environment == worker.environment
    anywhere = and_(signed, true() if not worker.environment else same)
    if worker.project_id is None:
        return anywhere
    return and_(CloudScan.project_id == worker.project_id, or_(same, anywhere))


async def claim(
    db: AsyncSession, worker: Worker, accounts: Sequence[str], *, new: bool
) -> Work | None:
    """Hand a waiting scan to a scanner; ``None`` when there is none for it. This commits.

    Args:
        db: Database session.
        worker: Who asks.
        accounts: The accounts that the scanner itself is signed in to. No scan is handed out
            while another one reads the same account.
        new: Whether the scanner has just started, so what it worked on before is lost.
    """
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CLAIMS})
    now = datetime.now(UTC)
    key = await db.get(AgentKey, worker.key_id)
    if key is not None and key.scanner_environment != worker.environment:
        key.scanner_environment = worker.environment
    if new:
        lost = await db.scalars(
            select(CloudScan).where(
                _for(worker),
                CloudScan.taken_by == worker.key_id,
                CloudScan.status == CloudScanStatus.RUNNING,
            )
        )
        for one in lost:
            _try_again(one, now)
        await db.flush()
    waiting = await db.scalars(
        select(CloudScan)
        .where(_for(worker), CloudScan.status == CloudScanStatus.WAITING)
        .order_by(CloudScan.created_at, CloudScan.id)
        .limit(_LOOKED_AT)
        .with_for_update()
    )
    found = None
    for scan in list(waiting):
        found = await _taken(db, worker, scan, accounts, now)
        if found is not None:
            break
    await db.commit()
    return found


async def _taken(
    db: AsyncSession, worker: Worker, scan: CloudScan, accounts: Sequence[str], now: datetime
) -> Work | None:
    """Start a scan for a scanner, or note why it still waits."""
    project = await db.get(Project, scan.project_id)
    if project is None:  # pragma: no cover - its scans went with it
        return None
    if not settings_of(project).enabled:
        cancel(scan)
        return None
    clouds = scan.scope["clouds"]
    rows = [r for r in await signed_in(db, project.id, scan.environment) if r.cloud in clouds]
    if rows and not worker.sign_ins:
        scan.step = "Waiting for a newer scanner. This one can't use the project's sign-in"
        return None
    signed = [r.cloud for r in rows]
    own = worker.project_id is not None and worker.environment == scan.environment
    reads = accounts_of(rows, clouds)
    if own:
        reads |= {a for a in accounts if a.partition(":")[0] not in signed}
    busy = await db.scalars(
        select(CloudScan.accounts).where(CloudScan.status == CloudScanStatus.RUNNING)
    )
    if reads & {a for held in busy for a in held}:
        scan.step = "Waiting for another scan of the same account"
        return None
    scan.status = CloudScanStatus.RUNNING
    scan.accounts = sorted(reads)
    scan.taken_by = worker.key_id
    scan.attempt += 1
    scan.step, scan.done = "Starting", 0
    scan.started_at = scan.seen_at = now
    await db.flush()
    return Work(scan, signed, own)


async def of_project(db: AsyncSession, scan_id: uuid.UUID, project_id: uuid.UUID) -> CloudScan:
    """Return a scan of a project, locked.

    Raises:
        NotFoundProblem: The project has no such scan.
    """
    return await _locked(db, scan_id, CloudScan.project_id == project_id)


async def of_worker(db: AsyncSession, scan_id: uuid.UUID, worker: Worker) -> CloudScan:
    """Return a scan for its scanner, locked.

    Raises:
        NotFoundProblem: The key's project has no such scan, or, for a key of every project, it
            took no such scan.
    """
    if worker.project_id is not None:
        return await of_project(db, scan_id, worker.project_id)
    return await _locked(db, scan_id, CloudScan.taken_by == worker.key_id)


async def _locked(db: AsyncSession, scan_id: uuid.UUID, whose: ColumnElement[bool]) -> CloudScan:
    scan: CloudScan | None = await db.scalar(
        select(CloudScan).where(CloudScan.id == scan_id, whose).with_for_update()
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
    await keep(db, scan.project_id, live, scan.id, environment=scan.environment)


async def reading_for(
    db: AsyncSession, project_id: uuid.UUID, environment: str
) -> CloudReading | None:
    """Return the reading of an environment, or the general one when it has none of its own."""
    found: CloudReading | None = await db.scalar(
        select(CloudReading)
        .where(
            CloudReading.project_id == project_id,
            CloudReading.environment.in_({environment, ""}),
        )
        .order_by((CloudReading.environment == "").asc())
        .limit(1)
    )
    return found


async def keep(
    db: AsyncSession,
    project_id: uuid.UUID,
    live: LiveCloud,
    scan_id: uuid.UUID | None = None,
    *,
    environment: str = "",
) -> CloudReading:
    """Put a reading in place of the one before of its environment. The caller commits."""
    found = await db.scalar(
        select(CloudReading)
        .where(CloudReading.project_id == project_id, CloudReading.environment == environment)
        .with_for_update()
    )
    if scan_id is not None and found is not None:
        # A scanner has no code, so the list that was sent with the code stays.
        before = await asyncio.to_thread(LiveCloud.unpacked, found.document)
        live = live.model_copy(update={"accepted": before.accepted})
    packed = await asyncio.to_thread(live.packed)
    if found is None:
        found = CloudReading(project_id=project_id, environment=environment)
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
                seen = (await scanners(db, scan.project_id)).get(scan.environment)
                if now - since > NOBODY and (seen is None or now - seen > CONNECTED):
                    fail(scan, no_scanner(scan.environment))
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
            due = await _due(db, project, now) if project is not None else []
        for environment in due:
            started += await _start_scheduled(sessionmaker, project_id, environment)
    return started


async def _start_scheduled(
    sessionmaker: async_sessionmaker[AsyncSession], project_id: uuid.UUID, environment: str
) -> bool:
    async with sessionmaker() as db:
        project = await db.get(Project, project_id)
        if project is None:  # pragma: no cover - deleted between the two reads
            return False
        try:
            scan = await start(db, project, by=None, scheduled=True, environment=environment)
            await db.commit()
        except (ConflictProblem, NotFoundProblem) as exc:
            await db.rollback()
            _log.info("cloud_scan_not_due", project_id=str(project_id), why=exc.detail)
            return False
        _log.info("cloud_scan_scheduled", scan_id=str(scan.id))
        return True


async def _due(db: AsyncSession, project: Project, now: datetime) -> list[str]:
    """Return the environments that the schedule asks to read and a connected scanner can."""
    every = EVERY.get(settings_of(project).schedule)
    if every is None:
        return []
    rows = await db.execute(
        select(CloudScan.environment, func.max(CloudScan.created_at))
        .where(CloudScan.project_id == project.id)
        .group_by(CloudScan.environment)
    )
    last = {row[0]: row[1] for row in rows}
    return [
        environment
        for environment, seen in sorted((await scanners(db, project.id)).items())
        if now - seen <= CONNECTED and (environment not in last or now - last[environment] >= every)
    ]


async def forget(db: AsyncSession, project_id: uuid.UUID) -> None:
    """Delete a project's readings and end its scans. The caller commits."""
    await db.execute(
        update(CloudScan)
        .where(CloudScan.project_id == project_id, CloudScan.status.in_(ACTIVE))
        .values(status=CloudScanStatus.CANCELLED, finished_at=datetime.now(UTC), step=None)
    )
    await db.execute(delete(CloudReading).where(CloudReading.project_id == project_id))
