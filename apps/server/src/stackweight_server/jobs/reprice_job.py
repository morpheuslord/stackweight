"""The reprice job: evaluate baselines again after a provider's prices change.

A scan's baseline is evaluated once, when the scan is ingested, and the history shows that
result. When a provider's price snapshot becomes active, the pricing worker queues this job. It
queues two kinds of baselines again:

- those whose latest evaluation had no prices of that provider at all, because the scan came
  before the first price download finished;
- those of the scans people watch, the newest of each open branch and the live one, when their
  latest evaluation used another snapshot. If that moves the total, the history gets an event.

Older scans keep the prices of their time, as a record of what was estimated then. The
evaluation's input hash includes the snapshot ids, so each queued baseline is computed afresh
and stored as its newest result.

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

from stackweight_server.alerts.watch import look_at_all
from stackweight_server.db.models import (
    Branch,
    EvaluationRecord,
    PriceSnapshot,
    Scan,
    ScanTag,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import BranchState, ScanStatus, SnapshotStatus
from stackweight_server.db.models.history import LIVE_TAG
from stackweight_server.history.figures import NO_PRICES
from stackweight_server.jobs.runtime import JobRuntime

_log = structlog.get_logger(__name__)

MAX_SCANS: Final = 2000
"""Most baselines queued by one run, newest scans first."""
KEEP_EVALUATIONS: Final = 3
"""Stored evaluations kept per baseline scenario besides the one the history shows; older ones
are deleted by this job."""


def stale_baselines(provider: str, active: str) -> Select[Any]:
    """Select the baseline scenarios to evaluate again for ``provider``.

    Each done scan's latest baseline evaluation is read. It is stale when it had no prices of
    ``provider``, when it was stored before evaluations recorded their snapshots, or, for a
    watched scan, when it read them from a snapshot other than ``active``.
    """
    used = EvaluationRecord.snapshot_ids
    latest = (
        select(
            ScenarioRecord.id.label("scenario_id"),
            Scan.id.label("scan_id"),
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
    heads = select(Branch.head_scan_id).where(
        Branch.state == BranchState.OPEN, Branch.head_scan_id.is_not(None)
    )
    live = select(ScanTag.scan_id).where(ScanTag.name == LIVE_TAG)
    watched = or_(latest.c.scan_id.in_(heads), latest.c.scan_id.in_(live))
    return (
        select(latest.c.scenario_id)
        .where(
            or_(
                latest.c.used.is_(None),
                read == NO_PRICES,
                and_(watched, read.is_not(None), read != active),
            )
        )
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
    # New prices end what is said about old ones, also where no total moves.
    await look_at_all(rt.sessionmaker)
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
    shown = select(Scan.recorded_evaluation_id).where(Scan.recorded_evaluation_id.is_not(None))
    old = select(ranked.c.id).where(ranked.c.rank > KEEP_EVALUATIONS, ranked.c.id.not_in(shown))
    await db.execute(delete(EvaluationRecord).where(EvaluationRecord.id.in_(old)))
