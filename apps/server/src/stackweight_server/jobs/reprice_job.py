"""The reprice job: evaluate baselines again after a provider's prices change.

A scan's baseline is evaluated once, when the scan is ingested, and the project overview and
scan list read that stored result. A scan uploaded before the first price download finished
was priced with no prices at all, and every scan keeps the prices of the night it was
evaluated. So when a provider's price snapshot becomes active, the pricing worker queues this
job; it finds the done scans whose latest baseline evaluation used another snapshot of that
provider (or none) and queues their evaluation again. The evaluation's input hash includes
the snapshot ids, so each queued baseline is computed afresh and stored as its newest result.

The message is sent with a delay longer than the price source's snapshot cache, so the
evaluation workers already see the new snapshot when they run.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

import structlog
from sqlalchemy import Select, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import EvaluationRecord, PriceSnapshot, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanStatus, SnapshotStatus
from stackweight_server.jobs.runtime import JobRuntime

_log = structlog.get_logger(__name__)

MAX_SCANS: Final = 2000
"""Most baselines queued by one run, newest scans first."""
KEEP_EVALUATIONS: Final = 3
"""Stored evaluations kept per baseline scenario; older ones are deleted by this job."""


def stale_baselines(provider: str, active: str) -> Select[Any]:
    """Select the baseline scenarios to evaluate again for ``provider``.

    Each done scan's latest baseline evaluation is read. It is stale when it read
    ``provider``'s prices from a snapshot other than ``active`` (``none`` included), or when
    it was stored before evaluations recorded their snapshots.
    """
    used = EvaluationRecord.snapshot_ids
    latest = (
        select(
            ScenarioRecord.id.label("scenario_id"),
            Scan.created_at.label("created_at"),
            used.label("used"),
        )
        .join(Scan, Scan.id == ScenarioRecord.scan_id)
        .join(EvaluationRecord, EvaluationRecord.scenario_id == ScenarioRecord.id)
        .where(ScenarioRecord.is_baseline.is_(True), Scan.status == ScanStatus.DONE)
        .ext(distinct_on(ScenarioRecord.id))
        .order_by(ScenarioRecord.id, EvaluationRecord.computed_at.desc())
        .subquery()
    )
    read = latest.c.used[provider].astext
    return (
        select(latest.c.scenario_id)
        .where(or_(latest.c.used.is_(None), and_(read.is_not(None), read != active)))
        .order_by(latest.c.created_at.desc())
        .limit(MAX_SCANS)
    )


async def run_reprice(rt: JobRuntime, provider: str) -> list[uuid.UUID]:
    """Queue the evaluation of every stale baseline for ``provider``; return their ids.

    Nothing is queued when the provider has no active snapshot. Old evaluations of the
    queued baselines beyond :data:`KEEP_EVALUATIONS` are deleted, so nightly refreshes do not
    pile up results nobody reads.
    """
    async with rt.sessionmaker() as db:
        active = (
            await db.execute(
                select(PriceSnapshot.id)
                .where(
                    PriceSnapshot.provider == provider,
                    PriceSnapshot.status == SnapshotStatus.ACTIVE,
                )
                .order_by(PriceSnapshot.activated_at.desc().nulls_last())
                .limit(1)
            )
        ).scalar_one_or_none()
        if active is None:
            _log.info("reprice_skipped", provider=provider, reason="no_active_snapshot")
            return []
        found = await db.execute(stale_baselines(provider, str(active)))
        scenario_ids: list[uuid.UUID] = list(found.scalars())
        if scenario_ids:
            await _prune(db, scenario_ids)
            await db.commit()
    for scenario_id in scenario_ids:
        rt.queue.evaluate_scenario(scenario_id, with_sweep=True)
    _log.info("reprice_queued", provider=provider, baselines=len(scenario_ids))
    return scenario_ids


async def _prune(db: AsyncSession, scenario_ids: list[uuid.UUID]) -> None:
    ranked = (
        select(
            EvaluationRecord.id,
            func.row_number()
            .over(
                partition_by=EvaluationRecord.scenario_id,
                order_by=EvaluationRecord.computed_at.desc(),
            )
            .label("rank"),
        )
        .where(EvaluationRecord.scenario_id.in_(scenario_ids))
        .subquery()
    )
    old = select(ranked.c.id).where(ranked.c.rank > KEEP_EVALUATIONS)
    await db.execute(delete(EvaluationRecord).where(EvaluationRecord.id.in_(old)))
