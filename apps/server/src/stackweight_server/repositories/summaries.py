"""The latest baseline evaluation of many projects, read in one query."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import (
    ColumnElement,
    Integer,
    Text,
    cast,
    func,
    literal,
    literal_column,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import EvaluationRecord, Project, Scan, ScenarioRecord

_HIDDEN: Final = """(
    SELECT jsonb_agg(jsonb_build_object(
        'rule_id', g.rule, 'monthly_usd', g.usd::text, 'priced', g.priced,
        'unpriced', g.items - g.priced, 'resources', g.resources))
    FROM (
        SELECT i.rule, sum(i.usd) AS usd, count(i.usd) AS priced, count(*) AS items,
            count(DISTINCT i.address) AS resources
        FROM (
            SELECT coalesce(nullif(item ->> 'rule_id', ''), item ->> 'component_id') AS rule,
                item ->> 'address' AS address,
                CASE WHEN item -> 'priced' = 'true'::jsonb
                    AND item ->> 'monthly_usd' ~ '^-?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]{1,3})?$'
                    THEN (item ->> 'monthly_usd')::numeric END AS usd
            FROM jsonb_array_elements(evaluations.estimate -> 'line_items') AS item
            WHERE item ->> 'category' = 'hidden'
        ) AS i WHERE i.rule <> '' GROUP BY i.rule
    ) AS g
)"""
"""The hidden costs of an estimate, added up by rule in the database.

A stack of 43 resources has 38 KB of hidden line items. Reading them for every project of a
list took longer than everything else it does.
"""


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
    hidden: list[dict[str, Any]] = field(default_factory=list)
    """The hidden costs, one for each rule: ``rule_id``, ``monthly_usd`` as text (``None`` when no
    item is priced), and how many items are ``priced``, ``unpriced`` and on how many ``resources``.
    """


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
        # The latest evaluation of each project is picked first, from its newest scan back. So the
        # time depends on how many projects there are and not on how many scans they have.
        newest = (
            select(Scan.id.label("scan_id"), EvaluationRecord.id.label("evaluation"))
            .join(ScenarioRecord, ScenarioRecord.scan_id == Scan.id)
            .join(EvaluationRecord, EvaluationRecord.scenario_id == ScenarioRecord.id)
            .where(Scan.project_id == Project.id, ScenarioRecord.is_baseline.is_(True))
            .order_by(Scan.created_at.desc(), EvaluationRecord.computed_at.desc())
            .limit(1)
            .correlate(Project)
            .lateral()
        )
        latest = (
            select(Project.id.label("project_id"), newest.c.scan_id, newest.c.evaluation)
            .join(newest, true())
            .where(Project.id.in_(project_ids))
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
            literal_column(_HIDDEN, JSONB).label("hidden"),
        ).join(latest, latest.c.evaluation == ev.id)
        rows = (await self.session.execute(query)).all()
        out: dict[uuid.UUID, BaselineSummary] = {}
        for row in rows:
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
                hidden=row[-1] or [],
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
