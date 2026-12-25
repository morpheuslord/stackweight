"""Scans, parsed stacks, scenarios and stored evaluations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import (
    EvaluationRecord,
    ParsedStackRecord,
    Project,
    Scan,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.repositories.history import HistoryRepository


class ScanRepository:
    """Reads and writes scans and their parsed stacks."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, scan_id: uuid.UUID) -> Scan | None:
        """Return the scan with this id."""
        return await self.session.get(Scan, scan_id)

    async def add(
        self,
        project_id: uuid.UUID,
        source: ScanSource,
        *,
        created_by_user_id: uuid.UUID | None = None,
        created_by_agent_key_id: uuid.UUID | None = None,
        parent_scan_id: uuid.UUID | None = None,
        name: str | None = None,
        branch_id: uuid.UUID | None = None,
        message: str | None = None,
    ) -> Scan:
        """Create a queued scan with the project's next number, on ``main`` unless told.

        It joins the line of its branch once its stack is accepted, so a scan that could not be
        read is never in the history of another one.

        The number comes from the project's scan count, raised in the same statement, so two
        scans made at once never share one and a deleted scan's number is never reused.
        """
        number = await self.session.scalar(
            update(Project)
            .where(Project.id == project_id)
            .values(scan_count=Project.scan_count + 1)
            .returning(Project.scan_count)
            .execution_options(synchronize_session=False)
        )
        if number is None:
            msg = f"project {project_id} does not exist"
            raise LookupError(msg)
        if branch_id is None:
            branch_id = (await HistoryRepository(self.session).main(project_id)).id
        scan = Scan(
            project_id=project_id,
            source=source,
            status=ScanStatus.QUEUED,
            stats={},
            created_by_user_id=created_by_user_id,
            created_by_agent_key_id=created_by_agent_key_id,
            number=int(number),
            name=name,
            parent_scan_id=parent_scan_id,
            branch_id=branch_id,
            message=message,
        )
        self.session.add(scan)
        await self.session.flush()
        return scan

    async def list_for_project(self, project_id: uuid.UUID) -> list[Scan]:
        """Return a project's scans, newest first."""
        result = await self.session.execute(
            select(Scan).where(Scan.project_id == project_id).order_by(Scan.id.desc())
        )
        return list(result.scalars())

    async def set_status(
        self, scan_id: uuid.UUID, status: ScanStatus, *, error: str | None = None
    ) -> None:
        """Move a scan to ``status``, recording ``error`` when it failed."""
        await self.session.execute(
            update(Scan)
            .execution_options(synchronize_session="fetch")
            .where(Scan.id == scan_id)
            .values(status=status, error=error)
        )

    async def store_parsed_stack(
        self, scan_id: uuid.UUID, document: dict[str, Any], *, size_bytes: int
    ) -> ParsedStackRecord:
        """Store the ParsedStack document for a scan."""
        record = ParsedStackRecord(scan_id=scan_id, document=document, size_bytes=size_bytes)
        self.session.add(record)
        await self.session.flush()
        return record

    async def get_parsed_stack(self, scan_id: uuid.UUID) -> ParsedStackRecord | None:
        """Return the ParsedStack document stored for a scan."""
        result = await self.session.execute(
            select(ParsedStackRecord).where(ParsedStackRecord.scan_id == scan_id)
        )
        return result.scalar_one_or_none()


class ScenarioRepository:
    """Reads and writes scenarios."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, scenario_id: uuid.UUID) -> ScenarioRecord | None:
        """Return the scenario with this id."""
        return await self.session.get(ScenarioRecord, scenario_id)

    async def add(
        self, scan_id: uuid.UUID, name: str, *, is_baseline: bool = False
    ) -> ScenarioRecord:
        """Create an empty scenario on a scan."""
        scenario = ScenarioRecord(
            scan_id=scan_id,
            name=name,
            is_baseline=is_baseline,
            overrides={},
            toggles={},
            added_resources=[],
            unknown_fills={},
            load_inputs={},
            pricing_adjustments={},
            version=1,
        )
        self.session.add(scenario)
        await self.session.flush()
        return scenario

    async def list_for_scan(self, scan_id: uuid.UUID) -> list[ScenarioRecord]:
        """Return a scan's scenarios, the baseline first, then oldest first."""
        result = await self.session.execute(
            select(ScenarioRecord)
            .where(ScenarioRecord.scan_id == scan_id)
            .order_by(ScenarioRecord.is_baseline.desc(), ScenarioRecord.id)
        )
        return list(result.scalars())

    async def baseline_for_scan(self, scan_id: uuid.UUID) -> ScenarioRecord | None:
        """Return the baseline scenario of a scan."""
        result = await self.session.execute(
            select(ScenarioRecord)
            .where(ScenarioRecord.scan_id == scan_id, ScenarioRecord.is_baseline.is_(True))
            .order_by(ScenarioRecord.id)
            .limit(1)
        )
        return result.scalar_one_or_none()


class EvaluationRepository:
    """Reads and writes stored evaluations."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, evaluation_id: uuid.UUID) -> EvaluationRecord | None:
        """Return the evaluation with this id."""
        return await self.session.get(EvaluationRecord, evaluation_id)

    async def get_by_input_hash(self, input_hash: str) -> EvaluationRecord | None:
        """Return the evaluation computed from inputs with this hash."""
        result = await self.session.execute(
            select(EvaluationRecord).where(EvaluationRecord.input_hash == input_hash)
        )
        return result.scalar_one_or_none()

    async def latest_for_scenario(self, scenario_id: uuid.UUID) -> EvaluationRecord | None:
        """Return a scenario's newest stored evaluation."""
        result = await self.session.execute(
            select(EvaluationRecord)
            .where(EvaluationRecord.scenario_id == scenario_id)
            .order_by(EvaluationRecord.computed_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def add(
        self,
        *,
        scenario_id: uuid.UUID,
        input_hash: str,
        estimate: dict[str, Any],
        load: dict[str, Any],
        computed_at: datetime,
        duration_ms: int,
        price_snapshot_id: uuid.UUID | None,
        definition_set_version_id: uuid.UUID | None,
        snapshot_ids: dict[str, str] | None = None,
        engine_id: str | None = None,
    ) -> EvaluationRecord:
        """Store an evaluation."""
        record = EvaluationRecord(
            scenario_id=scenario_id,
            input_hash=input_hash,
            estimate=estimate,
            load=load,
            computed_at=computed_at,
            duration_ms=duration_ms,
            price_snapshot_id=price_snapshot_id,
            definition_set_version_id=definition_set_version_id,
            snapshot_ids=snapshot_ids,
            engine_id=engine_id,
        )
        self.session.add(record)
        await self.session.flush()
        return record
