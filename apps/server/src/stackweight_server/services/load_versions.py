"""Versions of the load definition a project uses, and what each one did."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Final

from pydantic import BaseModel
from sqlalchemy import select

from stackweight.history.definition_diff import yaml_changes
from stackweight.history.words import shown
from stackweight.models.values import JSONValue
from stackweight_server.db.models import (
    DefinitionSetVersion,
    EvaluationRecord,
    HistoryEvent,
    Project,
    Scan,
    ScenarioRecord,
)
from stackweight_server.evaluation.cache import OutputCache
from stackweight_server.evaluation.inputs import definition_version
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import (
    EngineStopped,
    EvaluationInputError,
    Evaluations,
    spec_of,
)
from stackweight_server.history.code import hunks_of
from stackweight_server.history.extras import authors
from stackweight_server.history.figures import Figures, difference, figures_of
from stackweight_server.history.views import AuthorOut, CodeHunk
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    ServiceUnavailableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import ScenarioRepository
from stackweight_server.services.changes import limit_comparisons
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.history import HistoryService

MOST_VERSIONS: Final = 200
"""Most versions listed, the newest ones."""


class ScanRefOut(BaseModel):
    """A scan, for a link to it."""

    id: uuid.UUID
    number: int


class LoadVersionOut(BaseModel):
    """One version of the load definition."""

    id: uuid.UUID
    set_id: uuid.UUID
    version: int
    message: str | None
    author: AuthorOut | None
    at: datetime
    branch: str | None
    """The branch it was pushed on; null for a version the whole project uses."""
    in_use: bool
    """Whether new scans on ``main`` use it."""
    diff: list[CodeHunk]
    """Changed lines against the version before."""
    used_by: list[ScanRefOut]
    """The scans worked out with it, the oldest first."""
    delta_usd: Decimal | None
    """What it did to the newest scan's month; null when there was no scan to try it on."""
    holds_before: float | None
    holds_after: float | None


class LoadKeyChange(BaseModel):
    """One setting of the definition that differs."""

    key: str
    """Such as ``images_per_user`` or ``actions.upload.rate``."""
    before: str | None
    after: str | None


class LoadChangeOut(BaseModel):
    """What differs between two load versions, and what that does to one scan."""

    before: int
    after: int
    diff: list[CodeHunk]
    keys: list[LoadKeyChange]
    scan: ScanRefOut | None
    """The scan both were tried on; null in a project without one."""
    before_usd: Decimal | None
    after_usd: Decimal | None
    delta_usd: Decimal | None
    holds_before: float | None
    holds_after: float | None


class LoadVersionService:
    """Load version endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        self.history = HistoryService(ctx)
        services = ctx.services
        self.runner = Evaluations(
            ctx.db,
            services.evaluator,
            services.eval_executor,
            cache=OutputCache(services.redis, services.settings.evaluation_cache_minutes * 60),
        )

    async def _all(self, project: Project) -> tuple[list[DefinitionSetVersion], uuid.UUID | None]:
        """Return the versions of the set the project uses, the oldest first, and the one in use."""
        current = await definition_version(self.ctx.db, project, None)
        if current is None:
            return [], None
        rows = await self.ctx.db.execute(
            select(DefinitionSetVersion)
            .where(DefinitionSetVersion.set_id == current.set_id)
            .order_by(DefinitionSetVersion.version.desc())
            .limit(MOST_VERSIONS)
        )
        return list(reversed(rows.scalars().all())), current.id

    async def versions(self, project_id: uuid.UUID) -> list[LoadVersionOut]:
        """Return the versions of the definition set the project uses, the newest first."""
        project = await self.history.require(project_id, Permission.SCAN_READ)
        found, current = await self._all(project)
        if not found:
            return []
        ids = [v.id for v in found]
        used = await self._used_by(project_id, ids)
        moved = await self._moved(project_id, ids)
        who = await authors(self.ctx.db, ((v.created_by, v.created_by_agent_key_id) for v in found))
        branches = {b.id: b.name for b in await self.history.repo.branches(project_id)}
        out: list[LoadVersionOut] = []
        for i, version in enumerate(found):
            before = _before(found[:i], version)
            lines, _ = hunks_of(
                before.source_yaml.splitlines() if before is not None else [],
                version.source_yaml.splitlines(),
            )
            event = moved.get(version.id)
            out.append(
                LoadVersionOut(
                    id=version.id,
                    set_id=version.set_id,
                    version=version.version,
                    message=version.message,
                    author=who.get((version.created_by, version.created_by_agent_key_id)),
                    at=version.created_at,
                    branch=branches.get(version.branch_id) if version.branch_id else None,
                    in_use=version.id == current,
                    diff=lines,
                    used_by=used.get(version.id, []),
                    delta_usd=event.after_usd - event.before_usd if event else None,
                    holds_before=event.holds_before if event else None,
                    holds_after=event.holds_after if event else None,
                )
            )
        return out[::-1]

    async def _used_by(
        self, project_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[ScanRefOut]]:
        """Return the scans worked out with each version.

        A version with the text of an earlier one shares its evaluations; the event of the day
        it was saved says which scan it took over.
        """
        evaluated = (
            select(EvaluationRecord.definition_set_version_id, Scan.id, Scan.number)
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .join(Scan, Scan.id == ScenarioRecord.scan_id)
            .where(
                Scan.project_id == project_id,
                ScenarioRecord.is_baseline.is_(True),
                EvaluationRecord.definition_set_version_id.in_(ids),
            )
        )
        told = (
            select(HistoryEvent.definition_set_version_id, Scan.id, Scan.number)
            .join(Scan, Scan.id == HistoryEvent.scan_id)
            .where(
                HistoryEvent.project_id == project_id,
                HistoryEvent.definition_set_version_id.in_(ids),
            )
        )
        both = evaluated.union(told).subquery()
        rows = await self.ctx.db.execute(select(both).order_by(both.c.number))
        out: dict[uuid.UUID, list[ScanRefOut]] = {}
        for version_id, scan_id, number in rows.all():
            if version_id is not None:
                out.setdefault(version_id, []).append(ScanRefOut(id=scan_id, number=number))
        return out

    async def _moved(
        self, project_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, HistoryEvent]:
        """Return, per version, what it did to the newest scan when it was saved."""
        main = await self.history.repo.main(project_id)
        rows = await self.ctx.db.execute(
            select(HistoryEvent)
            .where(
                HistoryEvent.project_id == project_id,
                HistoryEvent.branch_id == main.id,
                HistoryEvent.definition_set_version_id.in_(ids),
            )
            .order_by(HistoryEvent.at.desc())
        )
        return {
            e.definition_set_version_id: e
            for e in rows.scalars()
            if e.definition_set_version_id is not None
        }

    async def _named(self, project: Project, ref: str) -> DefinitionSetVersion:
        found, _ = await self._all(project)
        text = ref.strip().lower().removeprefix("v")
        for version in found:
            if text == str(version.version) or ref == str(version.id):
                return version
        raise NotFoundProblem(
            f"There is no load version {ref}.", extra={"code": "load_version_not_found"}
        )

    async def compare(self, project_id: uuid.UUID, before: str, after: str) -> LoadChangeOut:
        """Return what differs between two versions and what that does to the newest scan.

        Raises:
            NotFoundProblem: There is no such version.
            ConflictProblem: A version does not fit the newest scan.
            TooManyRequestsProblem: The caller asked for too many comparisons.
        """
        project = await self.history.require(project_id, Permission.SCAN_READ)
        old, new = await self._named(project, before), await self._named(project, after)
        lines, _ = hunks_of(old.source_yaml.splitlines(), new.source_yaml.splitlines())
        out = LoadChangeOut(
            before=old.version,
            after=new.version,
            diff=lines,
            keys=await asyncio.to_thread(_keys, old, new),
            scan=None,
            before_usd=None,
            after_usd=None,
            delta_usd=None,
            holds_before=None,
            holds_after=None,
        )
        main = await self.history.repo.main(project_id)
        scan = await self.ctx.db.get(Scan, main.head_scan_id) if main.head_scan_id else None
        baseline = (
            await ScenarioRepository(self.ctx.db).baseline_for_scan(scan.id)
            if scan is not None
            else None
        )
        if scan is None or baseline is None:
            return out
        await limit_comparisons(self.ctx)
        spec = spec_of(baseline)
        one = await self._figures(scan, spec, old)
        two = await self._figures(scan, spec, new)
        return out.model_copy(
            update={
                "scan": ScanRefOut(id=scan.id, number=scan.number),
                "before_usd": one.total_usd,
                "after_usd": two.total_usd,
                "delta_usd": difference(two.total_usd, one.total_usd),
                "holds_before": one.holds_users,
                "holds_after": two.holds_users,
            }
        )

    async def _figures(
        self, scan: Scan, spec: ScenarioSpec, version: DefinitionSetVersion
    ) -> Figures:
        with_it = spec.model_copy(update={"definition_set_version_id": version.id})
        try:
            done = await self.runner.evaluate(scan, with_it, scenario_id=None)
        except EvaluationInputError as exc:
            raise ConflictProblem(
                f"Version {version.version} cannot be tried on scan #{scan.number}: {exc}.",
                extra={"code": "not_estimated"},
            ) from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(
                "The estimate stopped before it was finished. Try again."
            ) from exc
        return await asyncio.to_thread(figures_of, done.output, spec, version.source_yaml)


def _before(
    earlier: list[DefinitionSetVersion], version: DefinitionSetVersion
) -> DefinitionSetVersion | None:
    """Return the version a version changed: the one before it on its branch or in the project."""
    return next(
        (
            v
            for v in reversed(earlier)
            if v.shared or (not version.shared and v.branch_id == version.branch_id)
        ),
        None,
    )


def _text(value: JSONValue) -> str | None:
    return shown(value) if value is not None else None


def _keys(old: DefinitionSetVersion, new: DefinitionSetVersion) -> list[LoadKeyChange]:
    """Return the settings two versions give in different ways, without spelling and order."""
    one, two = ((v.compiled or {}).get("doc") or {} for v in (old, new))
    return [
        LoadKeyChange(key=c.name, before=_text(c.before), after=_text(c.after))
        for c in yaml_changes(one, two)
    ]
