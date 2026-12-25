"""What the agent asks beside a push: figures before it, and what a scan holds after it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, replace

from stackweight.hiding.stack import without_secrets
from stackweight.history.figures import Figures, figures
from stackweight.history.model import Change
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.model import Scenario
from stackweight_server.db.models import Branch, DefinitionSetVersion, Project, Scan
from stackweight_server.db.models.enums import ScanSource
from stackweight_server.evaluation.evaluator import (
    EvaluationInputError,
    EvaluationOutput,
    RecordedVersion,
    compiled_definitions,
)
from stackweight_server.evaluation.inputs import evaluation_inputs
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import EngineStopped, Evaluations, output_of
from stackweight_server.history import engine
from stackweight_server.history.bundle import read_bundle
from stackweight_server.history.comparing import Comparisons
from stackweight_server.history.refs import resolve
from stackweight_server.ingest.bodies import check_declared_length, read_gzip_body
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.pricing.pg_source import NO_SNAPSHOT
from stackweight_server.problems import (
    ConflictProblem,
    ServiceUnavailableProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import EvaluationRepository, ScanRepository
from stackweight_server.services.changes import limit_comparisons
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.history import HistoryService
from stackweight_server.services.ingest import flag_unknown_types
from stackweight_server.services.pushes import load_on


@dataclass(frozen=True, slots=True)
class Content:
    """What a scan holds."""

    stack: ParsedStack
    load_yaml: str | None


@dataclass(frozen=True, slots=True)
class Preview:
    """A push that is not saved: the scan it would follow, itself, and why they differ."""

    before: Figures | None
    after: Figures
    change: Change | None


class PreviewService:
    """Endpoints that only the agent needs. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        self.history = HistoryService(ctx)
        services = ctx.services
        self.runner = Evaluations(ctx.db, services.evaluator, services.eval_executor)

    # -- what a scan holds ---------------------------------------------------------------------

    async def content(self, scan_id: uuid.UUID, scan: Scan) -> Content:
        """Return a scan's system and the load definition it was worked out with.

        Raises:
            ConflictProblem: The scan was not read.
        """
        record = await ScanRepository(self.ctx.db).get_parsed_stack(scan_id)
        if record is None:
            raise ConflictProblem(f"Scan #{scan.number} was not read.", extra={"code": "not_read"})
        stack = await asyncio.to_thread(ParsedStack.model_validate, record.document)
        # A scan stored before secrets were hidden may still hold some.
        stack = await asyncio.to_thread(without_secrets, stack)
        return Content(stack, await self._load_of(scan))

    async def _load_of(self, scan: Scan) -> str | None:
        version_id = None
        if scan.recorded_evaluation_id is not None:
            found = await EvaluationRepository(self.ctx.db).get(scan.recorded_evaluation_id)
            version_id = found.definition_set_version_id if found is not None else None
        if version_id is not None:
            version = await self.ctx.db.get(DefinitionSetVersion, version_id)
            return version.source_yaml if version is not None else None
        project = await self.ctx.db.get(Project, scan.project_id)
        branch = await self.ctx.db.get(Branch, scan.branch_id) if scan.branch_id else None
        if project is None or branch is None:
            return None
        version = await load_on(self.ctx, project, branch)
        return version.source_yaml if version is not None else None

    # -- before a push -------------------------------------------------------------------------

    async def preview(
        self,
        project_id: uuid.UUID,
        stream: AsyncIterator[bytes],
        content_length: str | None,
        *,
        explain: bool = False,
    ) -> Preview:
        """Return the figures of a push, and of the scan it would follow.

        That is its ``parent``, or else the newest scan of its branch. ``explain`` also works
        out why they differ. Nothing is stored.

        Raises:
            ForbiddenProblem: The key may not read results.
            TooManyRequestsProblem: The caller asked for too many comparisons this hour.
            ConflictProblem: The system cannot be evaluated.
        """
        project = await self.history.require(project_id, Permission.SCAN_READ)
        settings = self.ctx.services.settings
        await limit_comparisons(self.ctx)
        check_declared_length(content_length, settings.max_agent_payload_bytes, "payload")
        raw = await read_gzip_body(
            stream,
            settings.max_agent_payload_bytes,
            settings.max_agent_payload_decompressed_bytes,
        )
        bundle = await asyncio.to_thread(read_bundle, raw)
        repo = self.history.repo
        branch = await repo.branch(project_id, bundle.branch) or await repo.main(project_id)
        follows = (
            await resolve(self.ctx.db, project_id, bundle.parent)
            if bundle.parent is not None
            else await self.ctx.db.get(Scan, branch.head_scan_id)
            if branch.head_scan_id is not None
            else None
        )
        source = bundle.load_yaml
        if source is None:
            version = await load_on(self.ctx, project, branch)
            source = version.source_yaml if version is not None else None
        try:
            before = await self._recorded(follows) if follows is not None else None
            stack = await asyncio.to_thread(without_secrets, bundle.stack)
            stack = await asyncio.to_thread(flag_unknown_types, stack, builtin_catalog())
            after = await self._figures(await self._version(project_id, stack, source))
            change = None
            if explain and follows is not None:
                work = Comparisons(self.ctx.db, self.runner)
                pair = await work.what_if(follows, stack, source)
                change = await work.compute(pair, same_inputs=False, progress=None)
        except EvaluationInputError as exc:
            raise UnprocessableProblem(
                f"This cannot be worked out: {exc}.", extra={"code": "not_estimated"}
            ) from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(
                "The estimate stopped. Try again.", extra={"retryable": True}
            ) from exc
        return Preview(before, after, change)

    async def _version(
        self, project_id: uuid.UUID, stack: ParsedStack, load_yaml: str | None
    ) -> RecordedVersion:
        # Only the project of the scan is read; this one is never added to the session.
        scan = Scan(project_id=project_id, source=ScanSource.AGENT)
        spec = await self.runner.with_project_defaults(scan, ScenarioSpec())
        adjustments = await self.runner.adjustments_for(scan, spec)
        inputs = replace(
            await evaluation_inputs(self.ctx.db, scan, spec), definitions_source=load_yaml
        )
        return RecordedVersion(await self.runner.arranged(stack, inputs), spec, adjustments, inputs)

    async def _recorded(self, scan: Scan) -> Figures | None:
        """Return the figures of a scan, as the history shows them."""
        record = await ScanRepository(self.ctx.db).get_parsed_stack(scan.id)
        if record is None:
            return None
        stack = await asyncio.to_thread(ParsedStack.model_validate, record.document)
        version = await self._version(scan.project_id, stack, await self._load_of(scan))
        if scan.recorded_evaluation_id is not None:
            stored = await EvaluationRepository(self.ctx.db).get(scan.recorded_evaluation_id)
            if stored is not None:
                output = await asyncio.to_thread(output_of, stored)
                return await self._figures(version, output)
        return await self._figures(version)

    async def _figures(
        self, version: RecordedVersion, output: EvaluationOutput | None = None
    ) -> Figures:
        found = output or await self.runner.what_if(version)
        source = version.inputs.definitions_source
        lists = await asyncio.to_thread(
            self._price_lists, {r.provider for r in version.stack.resources}
        )
        return await asyncio.to_thread(
            lambda: figures(
                engine.stored(found.estimate, found.load),
                version.stack,
                compiled_definitions(source) if source is not None else None,
                Scenario(
                    name="baseline", is_baseline=True, load_inputs=version.scenario.load_inputs
                ),
                price_lists=lists,
            )
        )

    def _price_lists(self, providers: Iterable[str]) -> list[str]:
        """Return the clouds there is a price list for."""
        found = self.runner.evaluator.snapshot_ids(providers)
        return [name for name, snapshot in found.items() if snapshot != NO_SNAPSHOT]
