"""The security map of a project's running cloud, for the people who look at it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select

from stackweight.security import LiveCloud, SecurityMap, security_map
from stackweight_server.db.models import CloudReading, CloudScan, Project
from stackweight_server.ingest.bodies import check_declared_length, read_gzip_body
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.project_settings import CloudSecurity
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.projects import ProjectRepository
from stackweight_server.services import cloud_scans
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.evaluation import EvaluationService

_SHOWN = 20


@dataclass(frozen=True, slots=True)
class SecurityState:
    """Where a project's security map stands."""

    settings: CloudSecurity
    scanner_seen_at: datetime | None
    scanner_connected: bool
    scan: CloudScan | None
    reading: CloudReading | None


def read_live(raw: bytes) -> LiveCloud:
    """Return a reading that was sent.

    Raises:
        UnprocessableProblem: It is not one, or of a newer format.
    """
    try:
        return LiveCloud.model_validate_json(raw)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False)[0]
        where = ".".join(str(p) for p in first["loc"]) or "the document"
        raise UnprocessableProblem(
            f"This is no reading of a cloud that this server knows: {where} is wrong. A newer "
            "Stackweight may have written it.",
            extra={"code": "not_a_reading"},
        ) from exc


class SecurityService:
    """Endpoints of the security map. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def _project(self, project_id: uuid.UUID, permission: Permission) -> Project:
        await self.ctx.authorizer.require_project(self.ctx.principal, project_id, permission)
        project = await ProjectRepository(self.ctx.db).get(project_id)
        if project is None:  # pragma: no cover - deleted between the two reads
            raise NotFoundProblem("The project does not exist or you cannot see it.")
        return project

    async def state(self, project_id: uuid.UUID) -> SecurityState:
        """Return whether the map is on, who reads the cloud, and how the last scan went."""
        project = await self._project(project_id, Permission.SCAN_READ)
        db = self.ctx.db
        seen = await cloud_scans.scanner_seen(db, project_id)
        now = datetime.now(UTC)
        return SecurityState(
            settings=cloud_scans.settings_of(project),
            scanner_seen_at=seen,
            scanner_connected=seen is not None and now - seen <= cloud_scans.CONNECTED,
            scan=next(iter(await self._scans(project_id, 1)), None),
            reading=await self._reading(project_id),
        )

    async def _reading(self, project_id: uuid.UUID) -> CloudReading | None:
        found: CloudReading | None = await self.ctx.db.scalar(
            select(CloudReading).where(CloudReading.project_id == project_id)
        )
        return found

    async def _scans(self, project_id: uuid.UUID, limit: int) -> list[CloudScan]:
        rows = await self.ctx.db.scalars(
            select(CloudScan)
            .where(CloudScan.project_id == project_id)
            .order_by(CloudScan.created_at.desc(), CloudScan.id.desc())
            .limit(limit)
        )
        return list(rows)

    async def scans(self, project_id: uuid.UUID) -> list[CloudScan]:
        """Return the newest scans of a project's cloud."""
        await self._project(project_id, Permission.SCAN_READ)
        return await self._scans(project_id, _SHOWN)

    async def start(self, project_id: uuid.UUID) -> CloudScan:
        """Ask for a reading; it waits for the scanner.

        Raises:
            ConflictProblem: The map is off, no scanner has a key, or one waits or runs already.
        """
        project = await self._project(project_id, self._asking)
        self._must_be_on(project)
        if await cloud_scans.scanner_seen(self.ctx.db, project_id) is None:
            raise ConflictProblem(cloud_scans.NO_SCANNER, extra={"code": "no_scanner"})
        scan = await cloud_scans.start(self.ctx.db, project, by=self.ctx.principal.user_id)
        await self._audit("cloud_scan.requested", project, scan.id)
        await self.ctx.commit()
        return scan

    @property
    def _asking(self) -> Permission:
        """What it takes to ask for a scan: what it takes to make one of the code.

        A key that pushes may ask as well, so that a deployment can end with a look at the cloud.
        """
        key = self.ctx.principal.agent_key_id is not None
        return Permission.SCAN_SUBMIT if key else Permission.SCAN_CREATE

    @staticmethod
    def _must_be_on(project: Project) -> None:
        if not cloud_scans.settings_of(project).enabled:
            raise ConflictProblem(
                "The security map is off for this project. A maintainer can switch it on in the "
                "project's settings.",
                extra={"code": "security_map_off"},
            )

    async def cancel(self, project_id: uuid.UUID, scan_id: uuid.UUID) -> CloudScan:
        """Stop a scan. One that is over stays as it is."""
        project = await self._project(project_id, self._asking)
        scan = await cloud_scans.of_scanner(self.ctx.db, scan_id, project_id)
        if scan.status in cloud_scans.ACTIVE:
            cloud_scans.cancel(scan)
            await self._audit("cloud_scan.cancelled", project, scan.id)
        await self.ctx.commit()
        return scan

    async def store(
        self, project_id: uuid.UUID, stream: AsyncIterator[bytes], content_length: str | None
    ) -> CloudReading:
        """Keep a reading that somebody made on their own machine."""
        project = await self._project(project_id, Permission.SCAN_SUBMIT)
        self._must_be_on(project)
        live = await self.received(stream, content_length)
        reading = await cloud_scans.keep(self.ctx.db, project_id, live)
        await self._audit("cloud_reading.stored", project, reading.id)
        await self.ctx.commit()
        return reading

    async def received(self, stream: AsyncIterator[bytes], content_length: str | None) -> LiveCloud:
        """Return the reading in a request's body."""
        settings = self.ctx.services.settings
        check_declared_length(content_length, settings.max_agent_payload_bytes, "reading")
        raw = await read_gzip_body(
            stream,
            settings.max_agent_payload_bytes,
            settings.max_agent_payload_decompressed_bytes,
        )
        return await asyncio.to_thread(read_live, raw)

    async def forget(self, project_id: uuid.UUID) -> None:
        """Delete what was read of a project's cloud."""
        project = await self._project(project_id, Permission.PROJECT_SETTINGS_UPDATE)
        await cloud_scans.forget(self.ctx.db, project_id)
        await self._audit("cloud_reading.deleted", project, None)
        await self.ctx.commit()

    async def map(self, scan_id: uuid.UUID) -> SecurityMap:
        """Return the running cloud over the code of a scan.

        Raises:
            ConflictProblem: The map is off for the project.
            NotFoundProblem: The cloud was not read yet.
        """
        evaluation = EvaluationService(self.ctx)
        scan = await evaluation.scans.require_scan(scan_id, Permission.SCAN_READ)
        project = await self._project(scan.project_id, Permission.SCAN_READ)
        self._must_be_on(project)
        reading = await self._reading(project.id)
        if reading is None:
            raise NotFoundProblem(
                "The running cloud was not read yet.", extra={"code": "no_reading"}
            )
        graph = await evaluation.drawn(scan, None)
        return await asyncio.to_thread(
            lambda: security_map(
                graph,
                LiveCloud.unpacked(reading.document),
                cloud_scans.settings_of(project).accepted,
            )
        )

    async def _audit(self, action: str, project: Project, target: uuid.UUID | None) -> None:
        await self.ctx.audit(action, "cloud_scan", target, org_id=project.org_id)
