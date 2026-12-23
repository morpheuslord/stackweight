"""Scan ingestion and reading: uploads, agent submissions, progress events and scan rows."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from stackweight.ingest.archive import ArchiveRejected
from stackweight.models.parsed_stack import SCHEMA_VERSION, ParsedStack
from stackweight_server.db.models import Organisation, Project, Scan
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.ingest.bodies import (
    check_declared_length,
    read_gzip_body,
    remove_quietly,
    save_zip_upload,
    too_large,
)
from stackweight_server.ingest.sources import (
    EDITABLE_FILE_BYTES,
    RevisionTooLarge,
    SourceFile,
    SourceFileMissing,
    SourcePathError,
    build_revision,
    check_path,
    list_sources,
    read_source,
)
from stackweight_server.jobs.events import ScanEvent, Stage
from stackweight_server.jobs.runtime import builtin_catalog, upload_path
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.rbac.authorizer import is_own_agent_project
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.repositories.summaries import ScanFigures, SummaryRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.ingest import accept_stack, flag_unknown_types

SCAN_NOT_FOUND = "The scan does not exist or you cannot see it."
FILE_NOT_FOUND = "The scan has no such file."
UNREADABLE_ARCHIVE = "The scan's kept archive could not be read."

type SourcesUnavailable = Literal["agent", "not_kept"]
"""Why a scan's files cannot be shown: an agent sent only the parsed result, or the project
does not keep uploaded files (or no longer has this one)."""


@dataclass(frozen=True, slots=True)
class ScanSources:
    """A scan's source files, or why there are none.

    Attributes:
        scan: The scan.
        files: The files the parser reads, sorted; empty when ``unavailable`` is set.
        unavailable: Why the files cannot be shown, or ``None`` when they can.
    """

    scan: Scan
    files: list[SourceFile]
    unavailable: SourcesUnavailable | None


_HOUR = 3600
_MAX_VALIDATION_ERRORS = 50
_STATUS_MESSAGES: dict[ScanStatus, tuple[Stage, str]] = {
    ScanStatus.QUEUED: ("queued", "Waiting for a worker"),
    ScanStatus.PARSING: ("parsing", "Parsing"),
    ScanStatus.EVALUATING: ("evaluating", "Estimating the baseline"),
    ScanStatus.DONE: ("done", "The estimate is ready."),
    ScanStatus.FAILED: ("failed", "The scan failed."),
}


def _schema_errors(exc: ValidationError) -> UnprocessableProblem:
    errors = [
        {"loc": [str(p) for p in e["loc"]], "msg": e["msg"]}
        for e in exc.errors(include_input=False, include_url=False)[:_MAX_VALIDATION_ERRORS]
    ]
    return UnprocessableProblem(
        "The payload does not match the ParsedStack schema.",
        extra={"code": "schema_violation", "errors": errors},
    )


def parse_agent_payload(raw: bytes) -> ParsedStack:
    """Validate an agent's decompressed payload as a ``ParsedStack``.

    The bytes go straight to the schema validator, which also parses the JSON, so the
    document is never built twice and deep nesting is refused instead of overflowing.

    Raises:
        UnprocessableProblem: The bytes are not JSON, the schema version is not supported or
            the document does not match the schema.
    """
    try:
        return ParsedStack.model_validate_json(raw)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        if any(e["type"] == "json_invalid" for e in errors):
            raise UnprocessableProblem(
                "The payload is not valid JSON.", extra={"code": "invalid_json"}
            ) from exc
        if any(tuple(e["loc"]) == ("schema_version",) for e in errors):
            raise UnprocessableProblem(
                f"The schema version is missing or not supported; send {SCHEMA_VERSION}.",
                extra={"code": "unsupported_schema_version", "supported": [SCHEMA_VERSION]},
            ) from exc
        raise _schema_errors(exc) from exc


class ScanService:
    """Scan endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repository."""
        self.ctx = ctx
        self.scans = ScanRepository(ctx.db)

    async def _org_of(self, project_id: uuid.UUID) -> uuid.UUID | None:
        project = await self.ctx.db.get(Project, project_id)
        return project.org_id if project else None

    async def require_scan(self, scan_id: uuid.UUID, permission: Permission) -> Scan:
        """Return a scan the caller holds ``permission`` on.

        Raises:
            NotFoundProblem: The scan does not exist or the caller cannot read it.
            ForbiddenProblem: The caller can read it but lacks ``permission``.
        """
        scan, _ = await self._visible_scan(scan_id)
        await self.ctx.authorizer.require_project(self.ctx.principal, scan.project_id, permission)
        return scan

    async def _visible_scan(self, scan_id: uuid.UUID) -> tuple[Scan, frozenset[Permission]]:
        """Return a scan the caller may know exists, with the caller's permissions on it.

        Raises:
            NotFoundProblem: The scan does not exist or the caller cannot read it.
        """
        scan = await self.scans.get(scan_id)
        if scan is None:
            raise NotFoundProblem(SCAN_NOT_FOUND)
        perms = await self.ctx.authorizer.project_permissions(self.ctx.principal, scan.project_id)
        own = is_own_agent_project(self.ctx.principal, scan.project_id)
        if Permission.SCAN_READ not in perms and not own:
            raise NotFoundProblem(SCAN_NOT_FOUND)
        return scan, perms

    async def upload(
        self,
        project_id: uuid.UUID,
        stream: AsyncIterator[bytes],
        content_type: str,
        content_length: str | None,
    ) -> Scan:
        """Store an uploaded zip, create a queued scan and queue its parse.

        The permission is checked before any of the body is read.
        """
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_CREATE
        )
        settings = self.ctx.services.settings
        check_declared_length(content_length, settings.max_upload_bytes, "upload")
        part, size = await save_zip_upload(
            stream, content_type, settings.upload_dir, settings.max_upload_bytes
        )
        target: Path | None = None
        try:
            scan = await self.scans.add(
                project_id, ScanSource.UPLOAD, created_by_user_id=self.ctx.user_id
            )
            scan.stats = {"upload_bytes": size}
            target = upload_path(settings, scan.id)
            await asyncio.to_thread(part.replace, target)
            await self.ctx.audit(
                "scan.created",
                "scan",
                scan.id,
                org_id=await self._org_of(project_id),
                data={"source": "upload", "size_bytes": size},
            )
            await self.ctx.commit()
        except BaseException:
            await self.ctx.db.rollback()
            remove_quietly(part)
            if target is not None:
                remove_quietly(target)
            raise
        await self.ctx.services.events.publish(
            scan.id, ScanEvent(stage="queued", message="Waiting for a worker")
        )
        await asyncio.to_thread(self.ctx.services.jobs.parse_upload, scan.id)
        return scan

    async def submit(
        self,
        project_id: uuid.UUID,
        stream: AsyncIterator[bytes],
        content_length: str | None,
    ) -> Scan:
        """Accept an agent's gzip ``ParsedStack``, store it and queue the baseline evaluation.

        Raises:
            NotFoundProblem: The key belongs to another project.
            TooManyRequestsProblem: The key passed its submissions per hour.
            PayloadTooLargeProblem: A size limit was passed.
            UnprocessableProblem: The payload is not a valid ``ParsedStack``.
        """
        principal = self.ctx.principal
        await self.ctx.authorizer.require_project(principal, project_id, Permission.SCAN_SUBMIT)
        settings = self.ctx.services.settings
        limiter = self.ctx.services.rate_limiter
        rate_key = f"agent-submit:{principal.agent_key_id}"
        if not await limiter.hit(rate_key, settings.agent_submissions_per_hour, _HOUR):
            retry = await limiter.retry_after(rate_key)
            raise TooManyRequestsProblem(
                "This agent key has sent too many scans. Try again later.",
                headers={"Retry-After": str(retry)},
            )
        check_declared_length(content_length, settings.max_agent_payload_bytes, "payload")
        raw = await read_gzip_body(
            stream,
            settings.max_agent_payload_bytes,
            settings.max_agent_payload_decompressed_bytes,
        )
        stack = await asyncio.to_thread(parse_agent_payload, raw)
        del raw
        stack = flag_unknown_types(stack, builtin_catalog())
        scan = await self.scans.add(
            project_id, ScanSource.AGENT, created_by_agent_key_id=principal.agent_key_id
        )
        baseline = await accept_stack(self.ctx.db, scan, stack)
        await self.ctx.audit(
            "scan.submitted",
            "scan",
            scan.id,
            org_id=await self._org_of(project_id),
            data={"source": "agent", "resources": len(stack.resources)},
        )
        await self.ctx.commit()
        await self.ctx.services.events.publish(
            scan.id, ScanEvent(stage="evaluating", message="Estimating the baseline")
        )
        await asyncio.to_thread(
            self.ctx.services.jobs.evaluate_scenario, baseline.id, with_sweep=True
        )
        return scan

    async def get(self, scan_id: uuid.UUID) -> Scan:
        """Return a scan the caller can read."""
        return await self.require_scan(scan_id, Permission.SCAN_READ)

    async def list_for_project(self, project_id: uuid.UUID) -> list[Scan]:
        """Return a project's scans, newest first."""
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_READ
        )
        return await self.scans.list_for_project(project_id)

    async def list_with_figures(
        self, project_id: uuid.UUID
    ) -> list[tuple[Scan, ScanFigures | None]]:
        """Return a project's scans, newest first, each with its latest baseline figures."""
        scans = await self.list_for_project(project_id)
        figures = await SummaryRepository(self.ctx.db).latest_by_scan([s.id for s in scans])
        return [(s, figures.get(s.id)) for s in scans]

    async def delete(self, scan_id: uuid.UUID) -> None:
        """Delete a scan, its stack, scenarios and evaluations, and any kept upload.

        Needs ``scan.delete``, or being the user who uploaded the scan while still holding
        ``scan.create``. Revisions made from the scan are kept; they lose their parent link.
        The project's latest and baseline figures come from the scans left.
        """
        scan, perms = await self._visible_scan(scan_id)
        uploader = (
            self.ctx.principal.user_id is not None
            and scan.created_by_user_id == self.ctx.principal.user_id
            and Permission.SCAN_CREATE in perms
        )
        # The uploader still passes the organisation's second-factor check.
        needed = Permission.SCAN_CREATE if uploader else Permission.SCAN_DELETE
        await self.ctx.authorizer.require_project(self.ctx.principal, scan.project_id, needed)
        org_id = await self._org_of(scan.project_id)
        data = {"number": scan.number, "name": scan.name, "source": scan.source.value}
        await self.ctx.db.delete(scan)
        await self.ctx.audit("scan.deleted", "scan", scan_id, org_id=org_id, data=data)
        await self.ctx.commit()
        remove_quietly(upload_path(self.ctx.services.settings, scan_id))

    async def rename(self, scan_id: uuid.UUID, name: str | None) -> Scan:
        """Set a scan's display name; ``None`` or blank goes back to ``Scan #<number>``."""
        scan = await self.require_scan(scan_id, Permission.SCAN_UPDATE)
        cleaned = (name or "").strip() or None
        before = scan.name
        if cleaned != before:
            scan.name = cleaned
            await self.ctx.audit(
                "scan.renamed",
                "scan",
                scan.id,
                org_id=await self._org_of(scan.project_id),
                data={"number": scan.number, "from": before, "to": cleaned},
            )
            await self.ctx.commit()
            await self.ctx.db.refresh(scan)
        return scan

    async def web_url(self, scan: Scan) -> str | None:
        """Return the address of the scan's page in the web app."""
        project = await self.ctx.db.get(Project, scan.project_id)
        if project is None:
            return None
        org = await self.ctx.db.get(Organisation, project.org_id)
        if org is None:
            return None
        base = str(self.ctx.services.settings.public_base_url).rstrip("/")
        return f"{base}/{org.slug}/p/{project.slug}/scans/{scan.id}"

    async def _archive_of(self, scan: Scan) -> tuple[Path | None, SourcesUnavailable | None]:
        if scan.source is ScanSource.AGENT:
            return None, "agent"
        archive = upload_path(self.ctx.services.settings, scan.id)
        if not await asyncio.to_thread(archive.is_file):
            return None, "not_kept"
        return archive, None

    async def sources(self, scan_id: uuid.UUID) -> ScanSources:
        """Return the files of an uploaded scan the parser reads, from its kept archive.

        Needs ``scan.create``: the files can hold values the results do not show.
        """
        scan = await self.require_scan(scan_id, Permission.SCAN_CREATE)
        archive, unavailable = await self._archive_of(scan)
        if archive is None:
            return ScanSources(scan=scan, files=[], unavailable=unavailable)
        try:
            files = await asyncio.to_thread(list_sources, archive)
        except (ArchiveRejected, OSError) as exc:
            raise UnprocessableProblem(
                UNREADABLE_ARCHIVE, extra={"code": "archive_unreadable"}
            ) from exc
        return ScanSources(scan=scan, files=files, unavailable=None)

    async def source_file(self, scan_id: uuid.UUID, path: str) -> str:
        """Return one editable file of an uploaded scan as text.

        Raises:
            NotFoundProblem: The scan or the file does not exist, or the files are not kept.
            UnprocessableProblem: The path is not safe, or the file is not editable text.
        """
        scan = await self.require_scan(scan_id, Permission.SCAN_CREATE)
        archive, _ = await self._archive_of(scan)
        if archive is None:
            raise NotFoundProblem(FILE_NOT_FOUND, extra={"code": "sources_unavailable"})
        try:
            return await asyncio.to_thread(read_source, archive, path)
        except SourceFileMissing as exc:
            raise NotFoundProblem(FILE_NOT_FOUND) from exc
        except SourcePathError as exc:
            raise UnprocessableProblem(str(exc), extra={"code": "invalid_path"}) from exc
        except (ArchiveRejected, OSError) as exc:
            raise UnprocessableProblem(
                UNREADABLE_ARCHIVE, extra={"code": "archive_unreadable"}
            ) from exc

    async def revise(
        self,
        scan_id: uuid.UUID,
        changes: Mapping[str, str],
        deleted: list[str],
        name: str | None,
    ) -> Scan:
        """Save edited files of an uploaded scan as a new scan and queue its parse.

        The new archive holds the parent's files with the edits applied and goes through
        the normal upload pipeline, so it is extracted and parsed under the same limits.
        The parent stays as it was, so the two can be compared.

        Raises:
            NotFoundProblem: The scan's files are not kept (or it came from the agent).
            UnprocessableProblem: A path is not safe, a file is too large, or nothing changed.
            PayloadTooLargeProblem: The new archive would pass the upload limit.
        """
        parent = await self.require_scan(scan_id, Permission.SCAN_CREATE)
        archive, unavailable = await self._archive_of(parent)
        if archive is None:
            raise ConflictProblem(
                "This scan's files are not kept, so it cannot be edited."
                if unavailable == "not_kept"
                else "The agent sent only the parsed result; re-scan with the agent instead.",
                extra={"code": "sources_unavailable", "reason": unavailable},
            )
        checked: dict[str, str] = {}
        gone: set[str] = set()
        try:
            for raw, text in changes.items():
                if len(text.encode("utf-8")) > EDITABLE_FILE_BYTES:
                    raise SourcePathError(f"{raw} is larger than {EDITABLE_FILE_BYTES} bytes")
                checked[check_path(raw)] = text
            gone = {check_path(raw) for raw in deleted}
        except SourcePathError as exc:
            raise UnprocessableProblem(str(exc), extra={"code": "invalid_path"}) from exc
        if gone & checked.keys():
            raise UnprocessableProblem(
                "A file cannot be both changed and deleted.", extra={"code": "invalid_path"}
            )
        if not checked and not gone:
            raise UnprocessableProblem("Nothing was changed.", extra={"code": "no_changes"})
        settings = self.ctx.services.settings
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        part = settings.upload_dir / f"revision-{uuid.uuid4().hex}.part"
        try:
            files = await asyncio.to_thread(
                build_revision,
                archive,
                checked,
                frozenset(gone),
                part,
                settings.max_upload_bytes,
            )
        except SourcePathError as exc:
            raise UnprocessableProblem(str(exc), extra={"code": "invalid_path"}) from exc
        except RevisionTooLarge as exc:
            raise too_large(exc.limit, "revision") from exc
        except (ArchiveRejected, OSError) as exc:
            raise UnprocessableProblem(
                UNREADABLE_ARCHIVE, extra={"code": "archive_unreadable"}
            ) from exc
        target: Path | None = None
        try:
            size = part.stat().st_size
            scan = await self.scans.add(
                parent.project_id,
                ScanSource.UPLOAD,
                created_by_user_id=self.ctx.user_id,
                parent_scan_id=parent.id,
                name=(name or "").strip() or None,
            )
            scan.stats = {"upload_bytes": size}
            target = upload_path(settings, scan.id)
            await asyncio.to_thread(part.replace, target)
            await self.ctx.audit(
                "scan.revised",
                "scan",
                scan.id,
                org_id=await self._org_of(parent.project_id),
                data={
                    "parent_scan_id": str(parent.id),
                    "parent_number": parent.number,
                    "changed": sorted(checked)[:50],
                    "deleted": sorted(gone)[:50],
                    "files": len(files),
                    "size_bytes": size,
                },
            )
            await self.ctx.commit()
        except BaseException:
            await self.ctx.db.rollback()
            remove_quietly(part)
            if target is not None:
                remove_quietly(target)
            raise
        await self.ctx.services.events.publish(
            scan.id, ScanEvent(stage="queued", message="Waiting for a worker")
        )
        await asyncio.to_thread(self.ctx.services.jobs.parse_upload, scan.id)
        return scan

    async def keeps_uploads(self, project_id: uuid.UUID) -> bool:
        """Whether the project keeps uploaded archives after parsing."""
        project = await self.ctx.db.get(Project, project_id)
        return ProjectSettings.of(project.settings if project else None).retain_uploads

    async def events(self, scan_id: uuid.UUID) -> AsyncIterator[ScanEvent]:
        """Return the scan's progress events, starting with the last one stored.

        When no event is kept (it expired) and the scan has finished, one event built from
        the scan's status is returned instead, so the stream still ends.
        """
        scan = await self.require_scan(scan_id, Permission.SCAN_READ)
        status, error = scan.status, scan.error
        events = self.ctx.services.events
        if status in (ScanStatus.DONE, ScanStatus.FAILED) and await events.last(scan_id) is None:
            stage, message = _STATUS_MESSAGES[status]
            final = ScanEvent(stage=stage, message=(error or message)[:500])

            async def once() -> AsyncIterator[ScanEvent]:
                yield final

            return once()
        return events.subscribe(scan_id)
