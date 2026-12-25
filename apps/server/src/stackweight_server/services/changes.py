"""Comparing two versions: worked out by a worker, kept for good."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from stackweight.history.model import Change
from stackweight.ingest.archive import ArchiveRejected
from stackweight_server.db.models import ChangeRecord, Scan
from stackweight_server.db.models.enums import ChangeStatus
from stackweight_server.evaluation.store import EvaluationInputError, Evaluations
from stackweight_server.history.code import lines_of_files, lines_of_settings
from stackweight_server.history.comparing import FAILED, Comparisons, change_stream
from stackweight_server.history.diagram import change_diagram
from stackweight_server.history.refs import resolve
from stackweight_server.history.views import ChangeCode, ChangeDiagram
from stackweight_server.ingest.sources import read_sources
from stackweight_server.jobs.events import EVALUATION_STREAM_SECONDS, ScanEvent
from stackweight_server.jobs.runtime import upload_path
from stackweight_server.problems import ConflictProblem, NotFoundProblem, TooManyRequestsProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.evaluation import EvaluationService, progress_owner

_HOUR: Final = 3600
_STUCK: Final = timedelta(minutes=30)
"""A comparison that has not finished after this long is asked for again."""
_RETRY: Final = timedelta(minutes=10)
"""A comparison that failed can be asked for again after this long."""


@dataclass(frozen=True, slots=True)
class PendingChange:
    """A comparison a worker is still busy with."""

    key: str
    progress: float


@dataclass(frozen=True, slots=True)
class FoundChange:
    """A finished comparison."""

    key: str
    change: Change


async def limit_comparisons(ctx: ServiceContext) -> None:
    """Count one comparison against the caller's hour.

    Raises:
        TooManyRequestsProblem: The caller asked for more than ``CHANGES_PER_HOUR``.
    """
    limiter = ctx.services.rate_limiter
    key = f"changes:{progress_owner(ctx.principal)}"
    if not await limiter.hit(key, ctx.services.settings.changes_per_hour, _HOUR):
        raise TooManyRequestsProblem(
            "You have asked for many comparisons. Try again later.",
            headers={"Retry-After": str(await limiter.retry_after(key))},
        )


class ChangeService:
    """Comparison endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        self.runner = Evaluations(ctx.db, ctx.services.evaluator, ctx.services.eval_executor)
        self.work = Comparisons(ctx.db, self.runner)

    async def _sides(self, project_id: uuid.UUID, before: str, after: str) -> tuple[Scan, Scan]:
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_READ
        )
        old = await resolve(self.ctx.db, project_id, before)
        return old, await resolve(self.ctx.db, project_id, after)

    async def change(
        self, project_id: uuid.UUID, before: str, after: str, *, same_inputs: bool
    ) -> FoundChange | PendingChange:
        """Return a comparison, or queue it when nobody asked for it before.

        Raises:
            NotFoundProblem: The project or a version does not exist.
            ConflictProblem: A version has no estimate yet, or they could not be compared.
            TooManyRequestsProblem: The caller asked for too many new comparisons.
        """
        old, new = await self._sides(project_id, before, after)
        try:
            key = await self.work.key(old, new, same_inputs=same_inputs)
        except EvaluationInputError as exc:
            raise ConflictProblem(
                f"These versions cannot be compared yet: {exc}.", extra={"code": "not_estimated"}
            ) from exc
        record = await self.work.find(key)
        if record is not None and record.status is ChangeStatus.DONE and record.result is not None:
            change = await asyncio.to_thread(Change.model_validate, record.result)
            return FoundChange(key, change)
        if record is not None and not self._again(record):
            if record.status is ChangeStatus.FAILED:
                raise ConflictProblem(FAILED, extra={"code": "change_failed"})
            last = await self.ctx.services.events.last_of(change_stream(key))
            progress = last.progress if last is not None and last.progress is not None else 0.0
            return PendingChange(key, progress)
        await limit_comparisons(self.ctx)
        record = await self.work.reserve(key, old, new, same_inputs=same_inputs)
        record.status = ChangeStatus.QUEUED
        record.updated_at = datetime.now(UTC)
        await self.ctx.commit()
        await self.ctx.services.events.publish_to(
            change_stream(key), ScanEvent(stage="queued", message="Waiting for a worker")
        )
        await asyncio.to_thread(self.ctx.services.jobs.compute_change, record.id)
        return PendingChange(key, 0.0)

    @staticmethod
    def _again(record: ChangeRecord) -> bool:
        age = datetime.now(UTC) - record.updated_at
        return age > (_RETRY if record.status is ChangeStatus.FAILED else _STUCK)

    async def events(self, project_id: uuid.UUID, job: str) -> AsyncIterator[ScanEvent]:
        """Return a comparison's progress, the last event first.

        Raises:
            NotFoundProblem: The project has no such comparison.
        """
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.SCAN_READ
        )
        record = await self.work.find(job)
        if record is None or record.project_id != project_id:
            raise NotFoundProblem("There is no such comparison in this project.")
        if record.status in (ChangeStatus.DONE, ChangeStatus.FAILED):
            done = record.status is ChangeStatus.DONE
            final = ScanEvent(
                stage="done" if done else "failed",
                message="The comparison is ready." if done else FAILED,
                progress=1.0 if done else None,
            )

            async def once() -> AsyncIterator[ScanEvent]:
                yield final

            return once()
        return self.ctx.services.events.subscribe_to(
            change_stream(job), max_seconds=EVALUATION_STREAM_SECONDS
        )

    async def _known(self, before: Scan, after: Scan) -> Change | None:
        """Return the comparison when it is worked out already; the views do without it."""
        try:
            key = await self.work.key(before, after, same_inputs=False)
        except EvaluationInputError:
            return None
        record = await self.work.find(key)
        if record is None or record.result is None:
            return None
        return await asyncio.to_thread(Change.model_validate, record.result)

    async def _files(self, scan: Scan) -> dict[str, str] | None:
        archive = upload_path(self.ctx.services.settings, scan.id)
        if not await asyncio.to_thread(archive.is_file):
            return None
        try:
            return await asyncio.to_thread(read_sources, archive)
        except (ArchiveRejected, OSError):
            return None

    async def code(self, project_id: uuid.UUID, before: str, after: str) -> ChangeCode:
        """Return the lines that differ, from the files when both kept them.

        The files can hold values the results do not show, so only callers who may upload see
        them; others get the lines rebuilt from the settings.
        """
        old, new = await self._sides(project_id, before, after)
        change = await self._known(old, new)
        perms = await self.ctx.authorizer.project_permissions(self.ctx.principal, project_id)
        if Permission.SCAN_CREATE in perms:
            files = await self._files(old), await self._files(new)
            if files[0] is not None and files[1] is not None:
                return await asyncio.to_thread(lines_of_files, files[0], files[1], change)
        try:
            _, a = await self.runner.stack_of(old)
            _, b = await self.runner.stack_of(new)
        except EvaluationInputError as exc:
            raise ConflictProblem(
                "One of these versions was not read.", extra={"code": "not_read"}
            ) from exc
        return await asyncio.to_thread(lines_of_settings, a, b, change)

    async def diagram(self, project_id: uuid.UUID, before: str, after: str) -> ChangeDiagram:
        """Return both versions on one diagram, each part marked with what happened to it."""
        old, new = await self._sides(project_id, before, after)
        change = await self._known(old, new)
        views = EvaluationService(self.ctx)
        graphs = (
            await views.drawn(old, None, live=True),
            await views.drawn(new, None, live=True),
        )
        costs = await self.work.costs(old), await self.work.costs(new)
        loads = await self.work.load_of(old), await self.work.load_of(new)
        return await asyncio.to_thread(change_diagram, graphs[0], graphs[1], change, costs, loads)
