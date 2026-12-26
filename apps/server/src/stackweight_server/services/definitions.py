"""Definition sets: versioned load definitions per project, compiled before they are saved.

Every save (create or ``PUT``) compiles the YAML with the core compiler and stores a new
version only when it compiles; errors are returned as a 422 problem with ``diagnostics``.
Validation without saving checks the same things and, when a scan is named, also checks the
relation targets against that scan's resources.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from stackweight.graph.build import build_graph
from stackweight.graph.services import with_services
from stackweight.load.definitions import (
    CompiledDefinitions,
    DefinitionError,
    Diagnostic,
    compile_definitions,
    validate_against_graph,
)
from stackweight.load.unread import unread_usage
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import DefinitionSet, DefinitionSetVersion
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    PayloadTooLargeProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.load import DefinitionRepository
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.projects import ProjectService
from stackweight_server.services.scans import ScanService

SET_NOT_FOUND = "The definition set does not exist or you cannot see it."
NAME_TAKEN = "The project already has a definition set with this name."


def compiled_json(defs: CompiledDefinitions) -> dict[str, Any]:
    """Return what a version keeps of its compilation: the document and the warnings."""
    return {
        "doc": defs.doc.model_dump(mode="json"),
        "warnings": [d.model_dump(mode="json") for d in defs.warnings],
    }


def stored_warnings(version: DefinitionSetVersion) -> list[Diagnostic]:
    """Return the warnings kept with a version."""
    raw = (version.compiled or {}).get("warnings", [])
    return [Diagnostic.model_validate(item) for item in raw if isinstance(item, dict)]


def invalid_definitions(diagnostics: list[Diagnostic]) -> UnprocessableProblem:
    """Return the 422 problem for a definition set that does not compile."""
    errors = sum(1 for d in diagnostics if d.level == "error")
    return UnprocessableProblem(
        f"The definition set has {errors} error{'s' if errors != 1 else ''}.",
        extra={
            "code": "invalid_definitions",
            "diagnostics": [d.model_dump(mode="json") for d in diagnostics],
        },
    )


def _said(message: str | None) -> str | None:
    return (message or "").strip() or None


def _compile(source: str) -> CompiledDefinitions | list[Diagnostic]:
    try:
        return compile_definitions(source)
    except DefinitionError as exc:
        return exc.diagnostics


def _graph_diagnostics(defs: CompiledDefinitions, stack: ParsedStack) -> list[Diagnostic]:
    catalog = builtin_catalog()
    graph = with_services(build_graph(stack, catalog), defs.doc.services, catalog)
    return [*validate_against_graph(defs, graph), *unread_usage(defs, graph, catalog)]


@dataclass(frozen=True, slots=True)
class DefinitionSetState:
    """A definition set with its versions, newest last.

    Attributes:
        dset: The set.
        versions: Every version, oldest first.
    """

    dset: DefinitionSet
    versions: list[DefinitionSetVersion]

    @property
    def latest(self) -> DefinitionSetVersion | None:
        """The newest version the whole project uses, if any; not one pushed on a branch."""
        shared = [v for v in self.versions if v.shared]
        return shared[-1] if shared else None


@dataclass(frozen=True, slots=True)
class Validation:
    """The outcome of validating a definition set without saving it.

    Attributes:
        valid: Whether it has no errors.
        diagnostics: Errors first, then warnings.
    """

    valid: bool
    diagnostics: list[Diagnostic]


class DefinitionService:
    """Definition set endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.repo = DefinitionRepository(ctx.db)
        self.projects = ProjectService(ctx)

    def _check_size(self, source: str) -> None:
        limit = self.ctx.services.settings.max_definitions_bytes
        if len(source.encode("utf-8")) > limit:
            raise PayloadTooLargeProblem(
                f"The definition set is larger than the limit of {limit} bytes.",
                extra={"code": "payload_too_large", "limit_bytes": limit},
            )

    async def _compile_or_fail(self, source: str) -> CompiledDefinitions:
        self._check_size(source)
        result = await asyncio.to_thread(_compile, source)
        if isinstance(result, list):
            raise invalid_definitions(result)
        return result

    async def _versions(self, set_id: uuid.UUID) -> list[DefinitionSetVersion]:
        rows = await self.ctx.db.execute(
            select(DefinitionSetVersion)
            .where(DefinitionSetVersion.set_id == set_id)
            .order_by(DefinitionSetVersion.version)
        )
        return list(rows.scalars())

    async def _require(self, set_id: uuid.UUID, permission: Permission) -> DefinitionSet:
        dset = await self.repo.get_set(set_id)
        if dset is None:
            raise NotFoundProblem(SET_NOT_FOUND)
        try:
            await self.projects.require(dset.project_id, permission)
        except NotFoundProblem as exc:
            raise NotFoundProblem(SET_NOT_FOUND) from exc
        return dset

    async def _refresh(self, project_id: uuid.UUID) -> None:
        """Have the scans people watch worked out again, so the history says what it did."""
        await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)

    async def list_for_project(self, project_id: uuid.UUID) -> list[DefinitionSetState]:
        """Return a project's definition sets by name, with their versions."""
        await self.projects.require(project_id, Permission.PROJECT_READ)
        sets = await self.repo.list_sets(project_id)
        versions = await self.repo.versions_by_set(project_id)
        return [DefinitionSetState(s, versions.get(s.id, [])) for s in sets]

    async def create(
        self, project_id: uuid.UUID, name: str, source: str, message: str | None = None
    ) -> DefinitionSetState:
        """Create a definition set with its first version.

        Raises:
            UnprocessableProblem: The YAML does not compile (``diagnostics`` lists why).
            ConflictProblem: The name is taken in this project.
        """
        project = await self.projects.require(project_id, Permission.DEFINITIONS_WRITE)
        defs = await self._compile_or_fail(source)
        try:
            async with self.ctx.db.begin_nested():
                dset = await self.repo.add_set(project_id, name)
        except IntegrityError as exc:
            raise ConflictProblem(NAME_TAKEN, extra={"code": "name_taken"}) from exc
        version = await self.repo.add_version(
            dset.id,
            source,
            compiled_json(defs),
            created_by=self.ctx.user_id,
            message=_said(message),
        )
        await self.ctx.audit(
            "definitions.created",
            "definition_set",
            dset.id,
            org_id=project.org_id,
            data={"name": name, "version": version.version},
        )
        await self.ctx.commit()
        await self._refresh(project_id)
        await self.ctx.db.refresh(dset)
        return DefinitionSetState(dset, [version])

    async def get(self, set_id: uuid.UUID) -> DefinitionSetState:
        """Return a definition set the caller can read, with its versions."""
        dset = await self._require(set_id, Permission.PROJECT_READ)
        return DefinitionSetState(dset, await self._versions(dset.id))

    async def get_version(self, set_id: uuid.UUID, number: int) -> DefinitionSetVersion:
        """Return one version of a definition set the caller can read."""
        dset = await self._require(set_id, Permission.PROJECT_READ)
        for version in await self._versions(dset.id):
            if version.version == number:
                return version
        raise NotFoundProblem("The definition set has no such version.")

    async def _still_newest(self, dset: DefinitionSet, edited: int) -> None:
        """Refuse a save that was made from another version than the newest one."""
        await self.ctx.db.refresh(dset, with_for_update=True)  # until this save is committed
        newest = DefinitionSetState(dset, await self._versions(dset.id)).latest
        if newest is not None and newest.version != edited:
            raise ConflictProblem(
                f"Version {newest.version} was saved while you edited version {edited}. Load it "
                "to see what changed, or save again to put yours on top.",
                extra={"code": "not_latest", "latest": newest.version},
            )

    async def put(
        self,
        set_id: uuid.UUID,
        source: str,
        name: str | None,
        message: str | None = None,
        *,
        edited: int | None = None,
    ) -> DefinitionSetState:
        """Store a new version of a definition set, and rename it when ``name`` is given.

        Args:
            set_id: The definition set.
            source: The YAML.
            name: Its new name.
            message: What changed, in the caller's words.
            edited: The version the YAML was made from; not checked when it is not given.

        Raises:
            UnprocessableProblem: The YAML does not compile (``diagnostics`` lists why).
            ConflictProblem: ``edited`` is not the newest version (code ``not_latest``), the new
                name is taken, or another save took the version number.
        """
        dset = await self._require(set_id, Permission.DEFINITIONS_WRITE)
        project = await self.projects.require(dset.project_id, Permission.DEFINITIONS_WRITE)
        defs = await self._compile_or_fail(source)
        if edited is not None:
            await self._still_newest(dset, edited)
        try:
            async with self.ctx.db.begin_nested():
                if name is not None and name != dset.name:
                    dset.name = name
                    await self.ctx.db.flush()
                version = await self.repo.add_version(
                    dset.id,
                    source,
                    compiled_json(defs),
                    created_by=self.ctx.user_id,
                    message=_said(message),
                )
        except IntegrityError as exc:
            raise ConflictProblem(
                "The definition set was saved by someone else at the same time, or the name "
                "is taken. Reload it and save again.",
                extra={"code": "save_conflict"},
            ) from exc
        await self.ctx.audit(
            "definitions.updated",
            "definition_set",
            dset.id,
            org_id=project.org_id,
            data={"version": version.version},
        )
        await self.ctx.commit()
        await self._refresh(dset.project_id)
        await self.ctx.db.refresh(dset)
        return DefinitionSetState(dset, await self._versions(dset.id))

    async def validate(self, source: str, scan_id: uuid.UUID | None) -> Validation:
        """Compile a definition set without saving it; check it against a scan when named.

        Raises:
            NotFoundProblem: ``scan_id`` names a scan the caller cannot read.
        """
        _ = self.ctx.user_id
        stack: ParsedStack | None = None
        if scan_id is not None:
            scan = await ScanService(self.ctx).require_scan(scan_id, Permission.SCAN_READ)
            record = await ScanRepository(self.ctx.db).get_parsed_stack(scan.id)
            if record is not None:
                stack = ParsedStack.model_validate(record.document)
        self._check_size(source)
        result = await asyncio.to_thread(_compile, source)
        if isinstance(result, list):
            return Validation(valid=False, diagnostics=result)
        diagnostics = list(result.warnings)
        if stack is not None:
            diagnostics += await asyncio.to_thread(_graph_diagnostics, result, stack)
        diagnostics.sort(key=lambda d: (d.level != "error", d.path))
        return Validation(
            valid=not any(d.level == "error" for d in diagnostics), diagnostics=diagnostics
        )
