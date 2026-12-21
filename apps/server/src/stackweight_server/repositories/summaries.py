"""The latest baseline evaluation of many projects, read in one query."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import EvaluationRecord, Scan, ScenarioRecord

_TOP = ("result", "bottlenecks", "0")


@dataclass(frozen=True, slots=True)
class BaselineSummary:
    """Figures from one stored baseline evaluation, as the JSON documents hold them.

    Money stays as the decimal text the estimate stored; counts and scores are parsed by the
    caller, which knows the output model.
    """

    scan_id: uuid.UUID
    evaluated_at: datetime
    monthly_usd: str | None
    range_low_usd: str | None
    range_high_usd: str | None
    hidden_usd: str | None
    coverage_score: str | None
    unpriced: str | None
    assumed: str | None
    top_address: str | None
    top_dimension: str | None
    top_util_peak: str | None


class SummaryRepository:
    """Reads project list summaries without loading whole estimate documents."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def latest_baselines(
        self, project_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, BaselineSummary]:
        """Return the latest baseline evaluation of each project, in one query.

        "Latest" is the newest scan that has a stored baseline evaluation, and that
        scenario's most recent evaluation. Only the figures a list needs are extracted in
        the database, so the line items and load result never leave it.
        """
        if not project_ids:
            return {}
        est, load = EvaluationRecord.estimate, EvaluationRecord.load
        query = (
            select(
                Scan.project_id,
                Scan.id,
                EvaluationRecord.computed_at,
                est[("totals", "total_usd")].astext,
                est[("range_usd", "0")].astext,
                est[("range_usd", "1")].astext,
                est[("totals", "by_category", "hidden")].astext,
                est[("coverage", "score")].astext,
                est[("coverage", "counts", "unpriced")].astext,
                est[("coverage", "counts", "priced_with_assumptions")].astext,
                load[(*_TOP, "address")].astext,
                load[(*_TOP, "dimension")].astext,
                load[(*_TOP, "util_peak")].astext,
            )
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .join(Scan, Scan.id == ScenarioRecord.scan_id)
            .where(Scan.project_id.in_(project_ids), ScenarioRecord.is_baseline.is_(True))
            .ext(distinct_on(Scan.project_id))
            .order_by(Scan.project_id, Scan.created_at.desc(), EvaluationRecord.computed_at.desc())
        )
        rows = (await self.session.execute(query)).all()
        return {row[0]: BaselineSummary(*row[1:]) for row in rows}
