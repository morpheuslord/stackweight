"""Scenarios: named changes to a scan, edited with optimistic concurrency control."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import update

from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import EvaluationInputError, spec_of, store_spec
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    Problem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import ScanRepository, ScenarioRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.scans import ScanService

SCENARIO_NOT_FOUND = "The scenario does not exist or you cannot see it."
BASELINE_LOCKED = "The baseline scenario cannot be changed. Create a scenario from it instead."


class PreconditionRequiredProblem(Problem):
    """The request must carry ``If-Match`` (428)."""

    status = 428
    title = "Precondition required"


def parse_if_match(value: str | None, what: str = "scenario") -> int:
    """Return the version named by an ``If-Match`` header such as ``"3"``.

    Raises:
        PreconditionRequiredProblem: The header is missing.
        UnprocessableProblem: The header does not hold a version.
    """
    if value is None:
        raise PreconditionRequiredProblem(
            f'Send If-Match with the {what} version from its ETag, for example "3".'
        )
    text = value.strip().removeprefix("W/").strip('"')
    if not text.isdigit() or len(text) > 9:
        raise UnprocessableProblem(f"If-Match must hold the {what} version from its ETag.")
    return int(text)


def stored_spec(record: ScenarioRecord) -> ScenarioSpec:
    """Return a scenario's content, refusing rows that no longer validate."""
    try:
        return spec_of(record)
    except EvaluationInputError as exc:
        raise UnprocessableProblem("The stored scenario is not valid.") from exc


class ScenarioService:
    """Scenario endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.scenarios = ScenarioRepository(ctx.db)
        self.scans = ScanService(ctx)

    async def _org_of(self, scan: Scan) -> uuid.UUID | None:
        project = await self.ctx.db.get(Project, scan.project_id)
        return project.org_id if project else None

    async def require(
        self, scenario_id: uuid.UUID, permission: Permission
    ) -> tuple[ScenarioRecord, Scan]:
        """Return a scenario and its scan when the caller holds ``permission`` on the scan.

        Raises:
            NotFoundProblem: The scenario does not exist or the caller cannot read its scan.
            ForbiddenProblem: The caller can read it but lacks ``permission``.
        """
        record = await self.scenarios.get(scenario_id)
        if record is None:
            raise NotFoundProblem(SCENARIO_NOT_FOUND)
        try:
            scan = await self.scans.require_scan(record.scan_id, permission)
        except NotFoundProblem as exc:
            raise NotFoundProblem(SCENARIO_NOT_FOUND) from exc
        return record, scan

    async def list_for_scan(self, scan_id: uuid.UUID) -> list[ScenarioRecord]:
        """Return a scan's scenarios, the baseline first."""
        await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        return await self.scenarios.list_for_scan(scan_id)

    async def create(
        self,
        scan_id: uuid.UUID,
        name: str,
        spec: ScenarioSpec | None,
        from_scenario_id: uuid.UUID | None,
    ) -> ScenarioRecord:
        """Create a scenario on a scan, empty, from ``spec`` or copied from another one.

        Raises:
            UnprocessableProblem: ``from_scenario_id`` names a scenario of another scan.
        """
        scan = await self.scans.require_scan(scan_id, Permission.SCENARIO_WRITE)
        if await ScanRepository(self.ctx.db).get_parsed_stack(scan_id) is None:
            raise ConflictProblem("The scan has no parsed stack yet.")
        content = spec or ScenarioSpec()
        if from_scenario_id is not None:
            source = await self.scenarios.get(from_scenario_id)
            if source is None or source.scan_id != scan_id:
                raise UnprocessableProblem("Copy a scenario from the same scan.")
            content = stored_spec(source)
        record = await self.scenarios.add(scan_id, name)
        store_spec(record, content)
        await self.ctx.audit(
            "scenario.created", "scenario", record.id, org_id=await self._org_of(scan)
        )
        await self.ctx.commit()
        await self.ctx.db.refresh(record)
        return record

    async def get(self, scenario_id: uuid.UUID) -> ScenarioRecord:
        """Return a scenario the caller can read."""
        record, _ = await self.require(scenario_id, Permission.SCAN_READ)
        return record

    async def patch(
        self,
        scenario_id: uuid.UUID,
        expected_version: int,
        *,
        name: str | None,
        spec: ScenarioSpec | None,
        current: Callable[[ScenarioRecord], dict[str, Any]],
    ) -> ScenarioRecord:
        """Change a scenario when its version is still ``expected_version``.

        Args:
            scenario_id: The scenario.
            expected_version: The version from the caller's ``If-Match``.
            name: A new name, or ``None`` to keep it.
            spec: New content replacing the old, or ``None`` to keep it.
            current: Turns a row into the JSON put in the conflict response.

        Raises:
            ConflictProblem: The version moved on (``current`` holds the scenario now), or
                the scenario is the baseline and ``spec`` was given.
        """
        record, scan = await self.require(scenario_id, Permission.SCENARIO_WRITE)
        if record.is_baseline and spec is not None:
            raise ConflictProblem(BASELINE_LOCKED)
        values: dict[str, Any] = {"version": ScenarioRecord.version + 1}
        if name is not None:
            values["name"] = name
        if spec is not None:
            staged = ScenarioRecord()
            store_spec(staged, spec)
            for column in (
                "overrides",
                "toggles",
                "added_resources",
                "unknown_fills",
                "load_inputs",
                "pricing_adjustments",
                "definition_set_version_id",
            ):
                values[column] = getattr(staged, column)
        result = await self.ctx.db.execute(
            update(ScenarioRecord)
            .where(ScenarioRecord.id == scenario_id, ScenarioRecord.version == expected_version)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            await self.ctx.db.rollback()
            fresh = await self.scenarios.get(scenario_id)
            if fresh is None:  # pragma: no cover - deleted meanwhile
                raise NotFoundProblem(SCENARIO_NOT_FOUND)
            await self.ctx.db.refresh(fresh)
            raise ConflictProblem(
                "The scenario was changed by someone else. Review the current version.",
                extra={"code": "version_conflict", "current": current(fresh)},
            )
        await self.ctx.audit(
            "scenario.updated",
            "scenario",
            scenario_id,
            org_id=await self._org_of(scan),
            data={"version": expected_version + 1},
        )
        await self.ctx.commit()
        await self.ctx.db.refresh(record)
        return record

    async def delete(self, scenario_id: uuid.UUID) -> None:
        """Delete a scenario and its evaluations; the baseline cannot be deleted."""
        record, scan = await self.require(scenario_id, Permission.SCENARIO_WRITE)
        if record.is_baseline:
            raise ConflictProblem(BASELINE_LOCKED)
        await self.ctx.db.delete(record)
        await self.ctx.audit(
            "scenario.deleted", "scenario", scenario_id, org_id=await self._org_of(scan)
        )
        await self.ctx.commit()
