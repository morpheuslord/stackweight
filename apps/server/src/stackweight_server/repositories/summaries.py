"""The latest baseline evaluation of many projects, read in one query."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import ColumnElement, func, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import EvaluationRecord, Scan, ScenarioRecord

_TOP = ("result", "bottlenecks", "0")
_HIDDEN_ITEMS: Final[ColumnElement[Any]] = literal_column(
    """'$.line_items[*] ? (@.category == "hidden")'::jsonpath"""
)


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
    top_saturation_scale: str | None = None
    hidden_items: list[dict[str, Any]] = field(default_factory=list)
    """The estimate's hidden-cost line items, as stored (only these leave the database)."""


@dataclass(frozen=True, slots=True)
class ScanFigures:
    """Figures from a scan's latest baseline evaluation, for the scan list."""

    evaluated_at: datetime
    monthly_usd: str | None
    coverage_score: str | None
    top_address: str | None
    top_dimension: str | None
    top_util_peak: str | None
    top_saturation_scale: str | None
    unpriced: str | None = None
    """Unpriced resources, as the stored coverage counts hold it."""


def _hidden_items() -> ColumnElement[Any]:
    return func.jsonb_path_query_array(EvaluationRecord.estimate, _HIDDEN_ITEMS, type_=JSONB)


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
                load[(*_TOP, "saturation_scale")].astext,
                _hidden_items(),
            )
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .join(Scan, Scan.id == ScenarioRecord.scan_id)
            .where(Scan.project_id.in_(project_ids), ScenarioRecord.is_baseline.is_(True))
            .ext(distinct_on(Scan.project_id))
            .order_by(Scan.project_id, Scan.created_at.desc(), EvaluationRecord.computed_at.desc())
        )
        rows = (await self.session.execute(query)).all()
        out: dict[uuid.UUID, BaselineSummary] = {}
        for row in rows:
            items = row[-1]
            hidden = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
            (
                scan_id,
                evaluated_at,
                monthly,
                low,
                high,
                hidden_usd,
                score,
                unpriced,
                assumed,
                top_address,
                top_dimension,
                top_util,
                top_scale,
            ) = row[1:-1]
            out[row[0]] = BaselineSummary(
                scan_id=scan_id,
                evaluated_at=evaluated_at,
                monthly_usd=monthly,
                range_low_usd=low,
                range_high_usd=high,
                hidden_usd=hidden_usd,
                coverage_score=score,
                unpriced=unpriced,
                assumed=assumed,
                top_address=top_address,
                top_dimension=top_dimension,
                top_util_peak=top_util,
                top_saturation_scale=top_scale,
                hidden_items=hidden,
            )
        return out

    async def latest_by_scan(self, scan_ids: list[uuid.UUID]) -> dict[uuid.UUID, ScanFigures]:
        """Return each scan's latest baseline evaluation figures, in one query.

        Scans without a stored baseline evaluation are left out.
        """
        if not scan_ids:
            return {}
        est, load = EvaluationRecord.estimate, EvaluationRecord.load
        query = (
            select(
                ScenarioRecord.scan_id,
                EvaluationRecord.computed_at,
                est[("totals", "total_usd")].astext,
                est[("coverage", "score")].astext,
                load[(*_TOP, "address")].astext,
                load[(*_TOP, "dimension")].astext,
                load[(*_TOP, "util_peak")].astext,
                load[(*_TOP, "saturation_scale")].astext,
                est[("coverage", "counts", "unpriced")].astext,
            )
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .where(ScenarioRecord.scan_id.in_(scan_ids), ScenarioRecord.is_baseline.is_(True))
            .ext(distinct_on(ScenarioRecord.scan_id))
            .order_by(ScenarioRecord.scan_id, EvaluationRecord.computed_at.desc())
        )
        rows = (await self.session.execute(query)).all()
        return {row[0]: ScanFigures(*row[1:]) for row in rows}
