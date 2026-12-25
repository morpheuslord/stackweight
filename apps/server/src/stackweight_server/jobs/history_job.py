"""Keeping the history up to date when something around the code changed.

``refresh_project`` runs after a load definition or a setting changed: the scans people watch,
the newest of each open branch and the live one, are evaluated again. ``refresh_history`` runs
when the server starts. After an upgrade it evaluates every watched scan the older engine
computed, and it compares scans that were made before there were comparisons.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Final

import structlog
from sqlalchemy import Select, or_, select
from sqlalchemy.dialects.postgresql import distinct_on

from stackweight_server.db.models import (
    Branch,
    DefinitionSetVersion,
    EvaluationRecord,
    Scan,
    ScanTag,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import BranchState, ScanStatus
from stackweight_server.db.models.history import LIVE_TAG
from stackweight_server.evaluation.store import output_of, spec_of
from stackweight_server.history.figures import figures_of
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.repositories.history import HistoryRepository

_log = structlog.get_logger(__name__)

MOST_COMPARISONS: Final = 500
"""Most missing comparisons queued by one run, the newest scans first."""


async def run_refresh_project(rt: JobRuntime, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Queue the evaluation of a project's watched scans; return their baselines' ids."""
    async with rt.sessionmaker() as db:
        watched = await HistoryRepository(db).watched(project_id)
        found = await db.execute(
            select(ScenarioRecord.id)
            .join(Scan, Scan.id == ScenarioRecord.scan_id)
            .where(
                ScenarioRecord.scan_id.in_(list(watched)),
                ScenarioRecord.is_baseline.is_(True),
                Scan.status == ScanStatus.DONE,
            )
            .order_by(Scan.number)
        )
        scenario_ids: list[uuid.UUID] = list(found.scalars())
    for scenario_id in scenario_ids:
        await asyncio.to_thread(rt.queue.evaluate_scenario, scenario_id, with_sweep=True)
    return scenario_ids


def _outdated(engine_id: str) -> Select[Any]:
    """Select the watched baselines whose latest evaluation came from another engine."""
    latest = (
        select(
            ScenarioRecord.id.label("scenario_id"),
            ScenarioRecord.scan_id.label("scan_id"),
            EvaluationRecord.engine_id.label("engine_id"),
        )
        .join(Scan, Scan.id == ScenarioRecord.scan_id)
        .join(EvaluationRecord, EvaluationRecord.scenario_id == ScenarioRecord.id)
        .where(ScenarioRecord.is_baseline.is_(True), Scan.status == ScanStatus.DONE)
        .ext(distinct_on(ScenarioRecord.id))
        .order_by(ScenarioRecord.id, EvaluationRecord.computed_at.desc())
        .subquery()
    )
    heads = select(Branch.head_scan_id).where(
        Branch.state == BranchState.OPEN, Branch.head_scan_id.is_not(None)
    )
    live = select(ScanTag.scan_id).where(ScanTag.name == LIVE_TAG)
    return select(latest.c.scenario_id).where(
        or_(latest.c.scan_id.in_(heads), latest.c.scan_id.in_(live)),
        or_(latest.c.engine_id.is_(None), latest.c.engine_id != engine_id),
    )


async def run_refresh_history(rt: JobRuntime) -> tuple[int, int]:
    """Queue what an upgrade leaves to do; return how many evaluations and comparisons."""
    async with rt.sessionmaker() as db:
        outdated = list((await db.execute(_outdated(rt.evaluator.engine_id))).scalars())
        found = await db.execute(
            select(Scan)
            .where(Scan.recorded_evaluation_id.is_not(None), Scan.comparison.is_(None))
            .order_by(Scan.created_at.desc())
            .limit(MOST_COMPARISONS)
        )
        missing = list(found.scalars())
        for scan in missing:
            if scan.holds_users is None:
                await _fill_users(rt, scan.id)
    for scenario_id in outdated:
        await asyncio.to_thread(rt.queue.evaluate_scenario, scenario_id, with_sweep=True)
    for scan in missing:
        await asyncio.to_thread(rt.queue.compare_scan, scan.id)
    _log.info("history_refreshed", evaluations=len(outdated), comparisons=len(missing))
    return len(outdated), len(missing)


async def _fill_users(rt: JobRuntime, scan_id: uuid.UUID) -> None:
    """Work out the users a scan holds from its stored evaluation, for scans of old releases."""
    async with rt.sessionmaker() as db:
        scan = await db.get(Scan, scan_id)
        record = (
            await db.get(EvaluationRecord, scan.recorded_evaluation_id)
            if scan is not None and scan.recorded_evaluation_id is not None
            else None
        )
        if scan is None or record is None or record.definition_set_version_id is None:
            return
        version = await db.get(DefinitionSetVersion, record.definition_set_version_id)
        scenario = await db.get(ScenarioRecord, record.scenario_id)
        if version is None or scenario is None:
            return
        output = await asyncio.to_thread(output_of, record)
        figures = figures_of(output, spec_of(scenario), version.source_yaml)
        scan.holds_users, scan.needs_users = figures.holds_users, figures.needs_users
        await db.commit()
