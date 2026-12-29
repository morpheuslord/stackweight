"""The latest baseline evaluation of many projects, read in one query."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import ColumnElement, Integer, Text, cast, func, literal, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import EvaluationRecord, Scan, ScenarioRecord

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
    """What the total leaves out: see :func:`without_price`."""


def _hidden_items() -> ColumnElement[Any]:
    return func.jsonb_path_query_array(EvaluationRecord.estimate, _HIDDEN_ITEMS, type_=JSONB)


def without_price() -> ColumnElement[str | None]:
    """Return how many things the total of an evaluation leaves out, as text.

    These are the resources without a price or with a charge that has none, and what the code asks
    for that was not read or is not known. Evaluations stored before the latter two were kept have
    none of them.
    """
    coverage = EvaluationRecord.coverage
    left_out = func.coalesce(coverage["left_out"], cast(literal("[]"), JSONB))
    unpriced = cast(coverage[("counts", "unpriced")].astext, Integer)
    partly = func.coalesce(cast(coverage["partly_priced"].astext, Integer), 0)
    return cast(unpriced + partly + func.jsonb_array_length(left_out), Text)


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
        # The latest evaluation of each project is picked first, so the hidden-cost items are
        # read out of one estimate per project and not out of every estimate it ever had.
        latest = (
            select(
                Scan.project_id, Scan.id.label("scan_id"), EvaluationRecord.id.label("evaluation")
            )
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .join(Scan, Scan.id == ScenarioRecord.scan_id)
            .where(Scan.project_id.in_(project_ids), ScenarioRecord.is_baseline.is_(True))
            .ext(distinct_on(Scan.project_id))
            .order_by(Scan.project_id, Scan.created_at.desc(), EvaluationRecord.computed_at.desc())
            .subquery()
        )
        ev = EvaluationRecord
        query = select(
            latest.c.project_id,
            latest.c.scan_id,
            ev.computed_at,
            ev.totals["total_usd"].astext,
            ev.range_usd[0].astext,
            ev.range_usd[1].astext,
            ev.totals[("by_category", "hidden")].astext,
            ev.coverage["score"].astext,
            without_price(),
            ev.coverage[("counts", "priced_with_assumptions")].astext,
            ev.top_bottleneck["address"].astext,
            ev.top_bottleneck["dimension"].astext,
            ev.top_bottleneck["util_peak"].astext,
            ev.top_bottleneck["saturation_scale"].astext,
            _hidden_items(),
        ).join(latest, latest.c.evaluation == ev.id)
        rows = (await self.session.execute(query)).all()
        out: dict[uuid.UUID, BaselineSummary] = {}
        for row in rows:
            items = row[-1]
            hidden = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
            figures: tuple[Any, ...] = row[1:-1]  # each has a type of its own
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
            ) = figures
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
        ev = EvaluationRecord
        query = (
            select(
                ScenarioRecord.scan_id,
                ev.computed_at,
                ev.totals["total_usd"].astext,
                ev.coverage["score"].astext,
                ev.top_bottleneck["address"].astext,
                ev.top_bottleneck["dimension"].astext,
                ev.top_bottleneck["util_peak"].astext,
                ev.top_bottleneck["saturation_scale"].astext,
                without_price(),
            )
            .join(ScenarioRecord, ScenarioRecord.id == ev.scenario_id)
            .where(ScenarioRecord.scan_id.in_(scan_ids), ScenarioRecord.is_baseline.is_(True))
            .ext(distinct_on(ScenarioRecord.scan_id))
            .order_by(ScenarioRecord.scan_id, ev.computed_at.desc())
        )
        rows = (await self.session.execute(query)).all()
        return {row[0]: ScanFigures(*row[1:]) for row in rows}
