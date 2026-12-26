"""Scan ingestion and reading: uploads, agent submissions, progress events and scan rows."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from stackweight.environments.names import matches
from stackweight.ingest.archive import ArchiveRejected, extract_archive
from stackweight.ingest.environments import find_environments
from stackweight_server.db.models import Organisation, Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.history.bundle import Bundle, read_bundle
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
    write_sources,
)
from stackweight_server.jobs.events import ScanEvent, Stage
from stackweight_server.jobs.runtime import builtin_catalog, upload_path
from stackweight_server.problems import (
    ConflictProblem,
    ForbiddenProblem,
    NotFoundProblem,
    UnprocessableProblem,
)
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.rbac.authorizer import is_own_agent_project
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.repositories.summaries import ScanFigures, SummaryRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.ingest import (
    FrameworkChanged,
    accept_stack,
    flag_unknown_types,
    keep_made_with,
)
from stackweight_server.services.pushes import (
    PushTarget,
    limit_submissions,
    place,
    pushed_load,
    start_evaluation,
    with_fields,
)

SCAN_NOT_FOUND = "The scan does not exist or you cannot see it."
FILE_NOT_FOUND = "The scan has no such file."
UNREADABLE_ARCHIVE = "The scan's kept archive could not be read."


@dataclass(frozen=True, slots=True)
class FoundEnvironment:
    """An environment that the code of an upload can be read for, and the files behind it."""

    name: str
    files: list[str]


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


_STATUS_MESSAGES: dict[ScanStatus, tuple[Stage, str]] = {
    ScanStatus.QUEUED: ("queued", "Waiting for a worker"),
    ScanStatus.PARSING: ("parsing", "Parsing"),
    ScanStatus.EVALUATING: ("evaluating", "Estimating the baseline"),
    ScanStatus.DONE: ("done", "The estimate is ready."),
    ScanStatus.FAILED: ("failed", "The scan failed."),
}


def _revision_message(parent: Scan, environment: str | None) -> str:
    if environment == parent.environment:
        return f"Edit of scan #{parent.number}"
    return f"Scan #{parent.number} read for {environment or 'no environment'}"


def _environments_in(archive: Path) -> list[FoundEnvironment]:
    """Return the environments of an archive's code, extracted as for a scan."""
    work = Path(tempfile.mkdtemp(prefix="sw-environments-"))
    try:
        found = find_environments(extract_archive(archive, work / "stack").root)
        return [
            FoundEnvironment(
                name=name,
                files=sorted(
                    {n for f in found.found if matches(f.name, name) for n in f.files},
                ),
            )
            for name in found.names()
        ]
    finally:
        shutil.rmtree(work, ignore_errors=True)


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
        target: PushTarget | None = None,
    ) -> Scan:
        """Store an uploaded zip, create a queued scan and queue its parse.

        The permission is checked before any of the body is read. ``target`` says where the
        scan goes; fields of a multipart form say what it leaves open.

        Raises:
            ConflictProblem: The scan it should follow is not the newest of its branch.
        """
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_CREATE
        )
        settings = self.ctx.services.settings
        check_declared_length(content_length, settings.max_upload_bytes, "upload")
        part, size, fields = await save_zip_upload(
            stream, content_type, settings.upload_dir, settings.max_upload_bytes
        )
        kept: Path | None = None
        try:
            wanted = with_fields(target or PushTarget(), fields)
            branch = await place(self.ctx, project_id, wanted)
            scan = await self.scans.add(
                project_id,
                ScanSource.UPLOAD,
                created_by_user_id=self.ctx.user_id,
                branch_id=branch.id,
                message=(wanted.message or "").strip() or None,
            )
            scan.environment = wanted.environment
            scan.stats = {"upload_bytes": size}
            await keep_made_with(self.ctx.db, scan)
            kept = upload_path(settings, scan.id)
            await asyncio.to_thread(part.replace, kept)
            await self.ctx.audit(
                "scan.created",
                "scan",
                scan.id,
                org_id=await self._org_of(project_id),
                data={"source": "upload", "size_bytes": size, "branch": branch.name},
            )
            await self.ctx.commit()
        except BaseException:
            await self.ctx.db.rollback()
            remove_quietly(part)
            if kept is not None:
                remove_quietly(kept)
            raise
        await self.ctx.services.events.publish(
            scan.id, ScanEvent(stage="queued", message="Waiting for a worker")
        )
        await asyncio.to_thread(self.ctx.services.jobs.parse_upload, scan.id)
        return scan

    async def environments_of_upload(
        self,
        project_id: uuid.UUID,
        stream: AsyncIterator[bytes],
        content_type: str,
        content_length: str | None,
    ) -> list[FoundEnvironment]:
        """Return the environments the code in a zip can be read for. Nothing of it is kept.

        Raises:
            UnprocessableProblem: The archive breaks a safety rule.
        """
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_CREATE
        )
        settings = self.ctx.services.settings
        check_declared_length(content_length, settings.max_upload_bytes, "upload")
        part, _, _ = await save_zip_upload(
            stream, content_type, settings.upload_dir, settings.max_upload_bytes
        )
        try:
            return await asyncio.to_thread(_environments_in, part)
        except (ArchiveRejected, OSError) as exc:
            raise UnprocessableProblem(
                "The archive could not be read.", extra={"code": "archive_unreadable"}
            ) from exc
        finally:
            remove_quietly(part)

    async def submit(
        self,
        project_id: uuid.UUID,
        stream: AsyncIterator[bytes],
        content_length: str | None,
    ) -> Scan:
        """Accept a push and queue its baseline evaluation; see :mod:`..history.bundle`.

        The whole push is stored in one transaction, so a history never holds half a system.
        A push that was stored before, sent again because its answer got lost, returns the scan
        it made then.

        Raises:
            NotFoundProblem: The key belongs to another project, or there is no such branch.
            ForbiddenProblem: The push has code and the project does not accept it.
            ConflictProblem: Its parent is not the newest scan (code ``not_latest``).
            TooManyRequestsProblem: The key passed its submissions per hour.
            PayloadTooLargeProblem: A size limit was passed.
            UnprocessableProblem: The payload is not valid.
        """
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_SUBMIT
        )
        settings = self.ctx.services.settings
        await limit_submissions(self.ctx)
        check_declared_length(content_length, settings.max_agent_payload_bytes, "payload")
        raw = await read_gzip_body(
            stream,
            settings.max_agent_payload_bytes,
            settings.max_agent_payload_decompressed_bytes,
        )
        digest = hashlib.sha256(raw).hexdigest()
        bundle = await asyncio.to_thread(read_bundle, raw)
        del raw
        project = await self.ctx.db.get(Project, project_id)
        if project is None:  # pragma: no cover - the authoriser already answered 404
            raise NotFoundProblem(SCAN_NOT_FOUND)
        if bundle.files is not None and not ProjectSettings.of(project.settings).accept_agent_code:
            raise ForbiddenProblem(
                "This project does not accept code from the agent. Push without it, or ask a "
                "maintainer to turn it on in the project's settings.",
                extra={"code": "code_not_accepted"},
            )
        repeated = await self._sent_before(project_id, digest)
        if repeated is not None:
            return repeated
        code = await self._store_code(bundle.files) if bundle.files else None
        try:
            scan, baseline = await self._record(project, bundle, digest)
            if code is not None:
                await asyncio.to_thread(code.replace, upload_path(settings, scan.id))
            await self.ctx.commit()
        except IntegrityError as exc:
            await self.ctx.db.rollback()
            again = await self._sent_before(project_id, digest)
            if again is not None:
                return again
            raise ConflictProblem(
                "Another push arrived at the same moment. Try again.", extra={"code": "busy"}
            ) from exc
        finally:
            if code is not None:
                remove_quietly(code)
        await start_evaluation(self.ctx, scan, baseline)
        if bundle.load_yaml is not None:
            await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)
        return scan

    async def _sent_before(self, project_id: uuid.UUID, digest: str) -> Scan | None:
        found = await self.ctx.db.execute(
            select(Scan).where(Scan.project_id == project_id, Scan.push_digest == digest)
        )
        return found.scalar_one_or_none()

    async def _store_code(self, files: dict[str, str]) -> Path:
        settings = self.ctx.services.settings
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        part = settings.upload_dir / f"push-{uuid.uuid4().hex}.part"
        try:
            await asyncio.to_thread(write_sources, files, part, settings.max_upload_bytes)
        except SourcePathError as exc:
            raise UnprocessableProblem(str(exc), extra={"code": "invalid_path"}) from exc
        except RevisionTooLarge as exc:
            raise too_large(exc.limit, "code") from exc
        return part

    async def _record(
        self, project: Project, bundle: Bundle, digest: str
    ) -> tuple[Scan, ScenarioRecord]:
        """Store a push as the next scan of its branch; the caller commits."""
        principal = self.ctx.principal
        target = PushTarget(bundle.branch, bundle.message, bundle.parent, bundle.new_history)
        branch = await place(self.ctx, project.id, target)
        message = bundle.message.strip() or None
        load = None
        if bundle.load_yaml is not None:
            if principal.on_behalf_of is not None:
                await self.ctx.authorizer.require_person(
                    principal, project.id, Permission.DEFINITIONS_WRITE
                )
            load = await pushed_load(self.ctx, project, branch, bundle.load_yaml, message)
        stack = flag_unknown_types(bundle.stack, builtin_catalog())
        scan = await self.scans.add(
            project.id,
            ScanSource.AGENT,
            created_by_agent_key_id=principal.agent_key_id,
            branch_id=branch.id,
            message=message,
        )
        scan.push_digest = digest
        try:
            baseline = await accept_stack(
                self.ctx.db, scan, stack, load_version=load, frameworks="tried"
            )
        except FrameworkChanged as exc:
            raise ConflictProblem(
                str(exc),
                extra={
                    "code": "framework_changed",
                    "deployments": [asdict(change) for change in exc.changes],
                },
            ) from exc
        await self.ctx.audit(
            "scan.submitted",
            "scan",
            scan.id,
            org_id=project.org_id,
            data={
                "source": "agent",
                "resources": len(stack.resources),
                "branch": branch.name,
                "code_files": len(bundle.files or {}),
            },
        )
        return scan, baseline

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
        followers = await HistoryRepository(self.ctx.db).bridge(scan)
        await self.ctx.db.delete(scan)
        await self.ctx.audit("scan.deleted", "scan", scan_id, org_id=org_id, data=data)
        await self.ctx.commit()
        remove_quietly(upload_path(self.ctx.services.settings, scan_id))
        for follower in followers:
            await asyncio.to_thread(self.ctx.services.jobs.compare_scan, follower)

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
        archive = upload_path(self.ctx.services.settings, scan.id)
        if not await asyncio.to_thread(archive.is_file):
            return None, "agent" if scan.source is ScanSource.AGENT else "not_kept"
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
        environment: str | None = None,
    ) -> Scan:
        """Save edited files of an uploaded scan as a new scan and queue its parse.

        The new archive holds the parent's files with the edits applied and goes through
        the normal upload pipeline, so it is extracted and parsed under the same limits.
        The parent stays as it was, so the two can be compared. ``environment`` reads the same
        files for another environment, or for none when it is empty; the parent's stays when it
        is ``None``.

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
        read_for = parent.environment if environment is None else environment.strip() or None
        if not checked and not gone and read_for == parent.environment:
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
                branch_id=parent.branch_id,
                message=(name or "").strip() or _revision_message(parent, read_for),
            )
            scan.environment = read_for
            scan.stats = {"upload_bytes": size}
            await keep_made_with(self.ctx.db, scan)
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
