"""Evaluate scenarios and keep the results, shared by the API and the evaluation worker.

These functions do no permission checks; the services and jobs that call them do.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import logging
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Executor, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.history.model import Change
from stackweight.load.drivers import LoadInputs
from stackweight.load.upsize import ClassSuggestion
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import (
    EvaluationRecord,
    Organisation,
    Project,
    Scan,
    ScenarioRecord,
)
from stackweight_server.evaluation.around import Around, around_now, inputs_of
from stackweight_server.evaluation.cache import OutputCache
from stackweight_server.evaluation.evaluator import (
    EvaluationInputError,
    EvaluationInputs,
    EvaluationOutput,
    RecordedVersion,
    ScenarioEvaluator,
    input_hash,
)
from stackweight_server.evaluation.inputs import evaluation_inputs
from stackweight_server.evaluation.progress import ProgressTarget, ThreadReporter
from stackweight_server.evaluation.scenario import ScenarioSpec, default_adjustments
from stackweight_server.evaluation.worker import (
    EvaluationPool,
    evaluate_in_worker,
    explain_in_worker,
    suggest_in_worker,
)
from stackweight_server.history import engine
from stackweight_server.history.views import SystemSettingsBody
from stackweight_server.jobs.events import JobEvents
from stackweight_server.org_settings import OrgSettings
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.repositories.scans import EvaluationRepository, ScanRepository

__all__ = [
    "EngineStopped",
    "Evaluated",
    "EvaluationInputError",
    "Evaluations",
    "output_of",
    "spec_of",
    "store_spec",
]


_LOG = logging.getLogger(__name__)


class EngineStopped(RuntimeError):
    """The process running the engine died, and again after the pool was restarted."""


def uses_processes(executor: Executor | None) -> bool:
    """Return whether ``executor`` runs work in other processes."""
    return isinstance(executor, ProcessPoolExecutor | EvaluationPool)


def spec_of(record: ScenarioRecord) -> ScenarioSpec:
    """Return the scenario content stored in a row.

    Raises:
        EvaluationInputError: The stored content no longer validates.
    """
    fills = record.unknown_fills or {}
    try:
        return ScenarioSpec(
            overrides=record.overrides or {},
            toggles=record.toggles or {},
            added_resources=record.added_resources or [],
            attribute_fills=fills.get("attributes", {}),
            variable_fills=fills.get("variables", {}),
            usage=fills.get("usage", {}),
            load_inputs=LoadInputs.model_validate(record.load_inputs or {}),
            pricing=(
                PricingAdjustments.model_validate(record.pricing_adjustments)
                if record.pricing_adjustments
                else None
            ),
            definition_set_version_id=record.definition_set_version_id,
        )
    except ValidationError as exc:
        raise EvaluationInputError("the stored scenario is not valid") from exc


def store_spec(record: ScenarioRecord, spec: ScenarioSpec) -> None:
    """Write scenario content into a row."""
    data = spec.model_dump(mode="json")
    record.overrides = data["overrides"]
    record.toggles = data["toggles"]
    record.added_resources = data["added_resources"]
    record.unknown_fills = {
        "attributes": data["attribute_fills"],
        "variables": data["variable_fills"],
    }
    if data["usage"]:
        record.unknown_fills["usage"] = data["usage"]
    record.load_inputs = data["load_inputs"]
    record.pricing_adjustments = data["pricing"] or {}
    record.definition_set_version_id = spec.definition_set_version_id


@dataclass(frozen=True, slots=True)
class Evaluated:
    """An evaluation result with how it was obtained.

    Attributes:
        output: The estimate, load and notes.
        input_hash: Hash of the inputs.
        duration_ms: Time the engine took (0 for a cached result).
        record: The stored row, for saved scenarios and cache hits.
        cached: Whether the result came from a stored evaluation.
        sweepable: Whether the engine can compute a sweep with these inputs.
        load_version: The load version it was asked for. A stored row can be of an earlier
            version with the same text, when somebody brought that one back.
    """

    output: EvaluationOutput
    input_hash: str
    duration_ms: int
    record: EvaluationRecord | None
    cached: bool
    sweepable: bool = False
    load_version: uuid.UUID | None = None


def output_of(record: EvaluationRecord) -> EvaluationOutput:
    """Rebuild the evaluation output kept in a row."""
    load = record.load or {}
    return EvaluationOutput.model_validate(
        {
            "estimate": record.estimate,
            "load": load.get("result"),
            "sweep": record.sweep,
            "timeline": load.get("timeline"),
            "access": load.get("access", []),
            "scaling": load.get("scaling", []),
            "notes": load.get("notes", []),
        }
    )


def _snapshot_uuid(snapshots: dict[str, str]) -> uuid.UUID | None:
    ids = {s for s in snapshots.values() if s != "none"}
    if len(ids) != 1:
        return None
    try:
        return uuid.UUID(ids.pop())
    except ValueError:
        return None


class Evaluations:
    """Runs evaluations on a database session.

    Args:
        db: Database session; the caller commits.
        evaluator: The engine.
        executor: Where the synchronous engine runs; the loop's default executor when
            ``None``. With a :class:`~concurrent.futures.ProcessPoolExecutor` the engine runs
            in the pool's processes, each holding its own evaluator (see
            :mod:`stackweight_server.evaluation.worker`); ``evaluator`` then only answers
            snapshot ids and the engine id.
        observe: Called with the duration in seconds of each engine run.
        events: The event publisher, for progress reports of engines run in a thread. Pool
            processes publish with a client of their own.
        cache: Keeps the results of unsaved evaluations by input hash, so asking again (the
            charts reopened, an edit undone) answers without computing.
    """

    def __init__(
        self,
        db: AsyncSession,
        evaluator: ScenarioEvaluator,
        executor: Executor | None = None,
        observe: Callable[[float], None] | None = None,
        events: JobEvents | None = None,
        cache: OutputCache | None = None,
    ) -> None:
        """Keep the collaborators."""
        self.db = db
        self.evaluator = evaluator
        self.executor = executor
        self.observe = observe
        self.events = events
        self.cache = cache
        self.evaluations = EvaluationRepository(db)

    async def _engine(
        self,
        stack: ParsedStack,
        spec: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        with_sweep: bool,
        progress: ProgressTarget | None,
    ) -> EvaluationOutput:
        loop = asyncio.get_running_loop()
        reporter: ThreadReporter | None = None
        if uses_processes(self.executor):
            call = functools.partial(
                evaluate_in_worker, stack, spec, adjustments, inputs, with_sweep, progress
            )
        elif progress is not None and self.events is not None:
            reporter = ThreadReporter(loop, self.events, progress)
            call = functools.partial(
                self.evaluator.evaluate,
                stack,
                spec,
                adjustments,
                inputs,
                with_sweep=with_sweep,
                progress=reporter,
            )
        else:
            call = functools.partial(
                self.evaluator.evaluate, stack, spec, adjustments, inputs, with_sweep=with_sweep
            )
        try:
            return await self._call(call)
        finally:
            if reporter is not None:
                await reporter.drain()

    async def what_if(self, version: RecordedVersion) -> EvaluationOutput:
        """Evaluate a system that is not stored; neither is the result.

        Raises:
            EvaluationInputError: It does not fit its load definition.
            EngineStopped: The process running it died twice.
        """
        return await self._engine(
            version.stack, version.scenario, version.adjustments, version.inputs, False, None
        )

    async def _call[T](self, call: Callable[[], T]) -> T:
        """Run ``call`` in the executor; after a dead process, restart the pool and retry once.

        Raises:
            EngineStopped: A process died on both tries.
        """
        loop = asyncio.get_running_loop()
        pool = self.executor
        if not isinstance(pool, EvaluationPool):
            try:
                return await loop.run_in_executor(pool, call)
            except BrokenProcessPool as exc:
                raise EngineStopped(str(exc)) from exc
        for attempt in (1, 2):
            executor = pool.current
            try:
                return await loop.run_in_executor(executor, call)
            except BrokenProcessPool as exc:
                pool.recover(executor)
                if attempt == 2:
                    raise EngineStopped(str(exc)) from exc
                _LOG.warning("Retrying an evaluation after its process stopped: %s", exc)
        raise AssertionError("unreachable")  # pragma: no cover

    async def suggest_class(
        self,
        scan: Scan,
        spec: ScenarioSpec,
        address: str,
        *,
        dimension: str | None,
        target: float,
    ) -> ClassSuggestion:
        """Suggest a bigger class for ``address`` under ``spec``; nothing is stored.

        Raises:
            EvaluationInputError: The scan has no parsed stack, or the scenario or address
                does not fit it.
        """
        _, stack = await self.stack_of(scan)
        spec = await self.with_project_defaults(scan, spec)
        adjustments = await self.adjustments_for(scan, spec)
        inputs = await evaluation_inputs(self.db, scan, spec)
        stack = await self.arranged(stack, inputs)
        if uses_processes(self.executor):
            call = functools.partial(
                suggest_in_worker, stack, spec, adjustments, inputs, address, dimension, target
            )
        else:
            call = functools.partial(
                self.evaluator.suggest_class,
                stack,
                spec,
                adjustments,
                inputs,
                address,
                dimension=dimension,
                target=target,
            )
        return await self._call(call)

    async def stack_of(self, scan: Scan) -> tuple[uuid.UUID, ParsedStack]:
        """Return the parsed stack row id and document of a scan.

        Raises:
            EvaluationInputError: The scan has no parsed stack yet.
        """
        record = await ScanRepository(self.db).get_parsed_stack(scan.id)
        if record is None:
            raise EvaluationInputError("the scan has no parsed stack")
        return record.id, ParsedStack.model_validate(record.document)

    @staticmethod
    async def arranged(stack: ParsedStack, inputs: EvaluationInputs) -> ParsedStack:
        """Return a stack with the project's present decisions about its deployments applied.

        The stored stack is never rewritten: a recorded version keeps what it was made of.
        """
        if not inputs.system:
            return stack
        settings = SystemSettingsBody.model_validate_json(inputs.system)
        return await asyncio.to_thread(engine.arrange, stack, settings)

    async def explain(
        self,
        before: RecordedVersion,
        after: RecordedVersion,
        *,
        same_inputs: bool,
        progress: Callable[[int, int], None] | None = None,
    ) -> Change:
        """Compare two versions in the executor.

        ``progress`` is only called when the engine runs in a thread of this process.

        Raises:
            EvaluationInputError: A version no longer fits its scenario or definitions.
            EngineStopped: The process running it died twice.
        """
        if uses_processes(self.executor):
            return await self._call(
                functools.partial(explain_in_worker, before, after, same_inputs)
            )
        return await self._call(
            functools.partial(
                self.evaluator.explain,
                before,
                after,
                same_inputs=same_inputs,
                progress=progress,
            )
        )

    async def with_project_defaults(
        self, scan: Scan, spec: ScenarioSpec, around: Around | None = None
    ) -> ScenarioSpec:
        """Return ``spec`` with the project's month and viewers where the scenario sets none.

        The scenario's own values win; a project's viewers also come before the definition
        set's, as the project's view of where its users are. The project's settings are those of
        ``around`` when given, else the present ones.
        """
        inputs = spec.load_inputs
        if inputs.month is not None and inputs.viewers is not None:
            return spec
        if around is not None:
            settings = around.project
        else:
            project = await self.db.get(Project, scan.project_id)
            settings = ProjectSettings.of(project.settings if project else None)
        update: dict[str, object] = {}
        if inputs.month is None and settings.estimate_month != 1:
            update["month"] = settings.estimate_month
        if inputs.viewers is None and settings.viewers is not None:
            update["viewers"] = settings.viewers
        if not update:
            return spec
        return spec.model_copy(update={"load_inputs": inputs.model_copy(update=update)})

    async def adjustments_for(
        self, scan: Scan, spec: ScenarioSpec, around: Around | None = None
    ) -> PricingAdjustments:
        """Return the scenario's pricing adjustments, or the project's defaults.

        The prices people entered for the project count in a scenario that names none of its own.
        """
        if spec.pricing is not None and spec.pricing.own_prices:
            return spec.pricing
        if around is not None:
            defaults = default_adjustments(around.project, around.org)
        else:
            project = await self.db.get(Project, scan.project_id)
            org = await self.db.get(Organisation, project.org_id) if project else None
            defaults = default_adjustments(
                ProjectSettings.of(project.settings if project else None),
                OrgSettings.of(org.settings if org else None),
            )
        if spec.pricing is None:
            return defaults
        return spec.pricing.model_copy(update={"own_prices": defaults.own_prices})

    async def evaluate(
        self,
        scan: Scan,
        spec: ScenarioSpec,
        *,
        scenario_id: uuid.UUID | None,
        with_sweep: bool = False,
        progress: ProgressTarget | None = None,
        around: Around | None = None,
        turn: AbstractAsyncContextManager[None] | None = None,
    ) -> Evaluated:
        """Evaluate ``spec`` on ``scan``; store it when ``scenario_id`` is given.

        The load, prices and settings are those of ``around`` when given (what the scan was
        made with), else the present ones.

        A stored evaluation with the same input hash is returned instead of computing again,
        unless a sweep is asked for, the engine can compute one and the stored one has none.
        An unsaved evaluation with no stored row is looked up in, and kept in, the
        :class:`~stackweight_server.evaluation.cache.OutputCache` the same way. The engine's
        progress goes to ``progress`` when given; the caller publishes the final event. The engine
        runs in ``turn`` when given (:mod:`stackweight_server.evaluation.turns`); a result that is
        there already waits for nobody.
        """
        stack_id, stack = await self.stack_of(scan)
        spec = await self.with_project_defaults(scan, spec, around)
        adjustments = await self.adjustments_for(scan, spec, around)
        providers = {r.provider for r in stack.resources} | {
            r.provider for r in spec.added_resources
        }
        inputs = (
            await inputs_of(self.db, around)
            if around is not None
            else await evaluation_inputs(self.db, scan, spec)
        )
        stack = await self.arranged(stack, inputs)
        snapshots = await asyncio.to_thread(self.evaluator.snapshot_ids, providers)
        snapshots |= {p: s for p, s in inputs.snapshots if p in providers}
        digest = input_hash(
            stack_id=stack_id,
            scenario=spec,
            adjustments=adjustments,
            snapshot_ids=snapshots,
            engine_id=self.evaluator.engine_id,
            inputs=inputs,
        )
        load = inputs.definition_set_version_id
        existing = await self.evaluations.get_by_input_hash(digest)
        sweepable = self.evaluator.can_sweep(inputs)
        want_sweep = with_sweep and sweepable
        if existing is not None and (existing.sweep is not None or not want_sweep):
            if scenario_id is not None:
                await self._now_latest(existing)
            return Evaluated(output_of(existing), digest, 0, existing, True, sweepable, load)
        unsaved = scenario_id is None and existing is None
        if unsaved and self.cache is not None:
            kept = await self.cache.get(digest)
            if kept is not None and (kept.sweep is not None or not want_sweep):
                return Evaluated(kept, digest, 0, None, True, sweepable)
        async with turn if turn is not None else contextlib.nullcontext():
            start = time.perf_counter()
            output = await self._engine(stack, spec, adjustments, inputs, want_sweep, progress)
            elapsed = time.perf_counter() - start
        if self.observe is not None:
            self.observe(elapsed)
        duration_ms = round(elapsed * 1000)
        if unsaved:
            if self.cache is not None:
                await self.cache.put(digest, output)
            return Evaluated(output, digest, duration_ms, None, False, sweepable)
        record = await self._store(
            existing, scenario_id, digest, output, snapshots, duration_ms, inputs
        )
        if around is None:
            around = await self._around(scan, inputs)
        record.made_with = around.model_copy(update={"snapshots": snapshots}).document()
        return Evaluated(output, digest, duration_ms, record, False, sweepable, load)

    async def _around(self, scan: Scan, inputs: EvaluationInputs) -> Around:
        project = await self.db.get(Project, scan.project_id)
        if project is None:  # pragma: no cover - the scan's project cascades on delete
            raise EvaluationInputError("the scan's project does not exist")
        return await around_now(self.db, project, inputs.definition_set_version_id)

    async def _now_latest(self, record: EvaluationRecord) -> None:
        """Make a stored evaluation its scenario's newest one again.

        The newest one is what a scan costs now. Going back to an earlier load, setting or price
        list finds the evaluation of that time, which is older than the one it takes over from.
        """
        newest = await self.db.scalar(
            select(func.max(EvaluationRecord.computed_at)).where(
                EvaluationRecord.scenario_id == record.scenario_id
            )
        )
        if newest is not None and record.computed_at < newest:
            record.computed_at = datetime.now(UTC)
            await self.db.flush()

    async def evaluate_copies(
        self, scan: Scan, spec: ScenarioSpec
    ) -> dict[str, tuple[ParsedStack, EvaluationOutput]]:
        """Evaluate each test or staging copy of a scan as a system of its own.

        Copies are not in the scan's own estimate. Their results are kept in the cache like
        those of unsaved evaluations, never in the database.
        """
        stack_id, stack = await self.stack_of(scan)
        spec = await self.with_project_defaults(scan, spec)
        inputs = await evaluation_inputs(self.db, scan, spec)
        stack = await self.arranged(stack, inputs)
        names = engine.copies(stack)
        if not names:
            return {}
        adjustments = await self.adjustments_for(scan, spec)
        providers = {r.provider for r in stack.resources}
        digest = input_hash(
            stack_id=stack_id,
            scenario=spec,
            adjustments=adjustments,
            snapshot_ids=await asyncio.to_thread(self.evaluator.snapshot_ids, providers),
            engine_id=self.evaluator.engine_id,
            inputs=inputs,
        )
        out: dict[str, tuple[ParsedStack, EvaluationOutput]] = {}
        for name in names:
            system = await asyncio.to_thread(engine.copy_stack, stack, name)
            key = hashlib.sha256(f"{digest}|copy/2|{name}".encode()).hexdigest()
            output = await self.cache.get(key) if self.cache is not None else None
            if output is None:
                asked = replace(inputs, copy_name=name)
                output = await self._engine(stack, spec, adjustments, asked, False, None)
                if self.cache is not None:
                    await self.cache.put(key, output)
            out[name] = system, output
        return out

    async def _store(
        self,
        existing: EvaluationRecord | None,
        scenario_id: uuid.UUID | None,
        digest: str,
        output: EvaluationOutput,
        snapshots: dict[str, str],
        duration_ms: int,
        inputs: EvaluationInputs,
    ) -> EvaluationRecord:
        estimate: dict[str, Any] = output.estimate.model_dump(mode="json")
        load: dict[str, Any] = {
            "result": output.load.model_dump(mode="json") if output.load is not None else None,
            "timeline": (
                output.timeline.model_dump(mode="json") if output.timeline is not None else None
            ),
            "access": [c.model_dump(mode="json") for c in output.access],
            "scaling": [s.model_dump(mode="json") for s in output.scaling],
            "notes": output.notes,
        }
        sweep = output.sweep.model_dump(mode="json") if output.sweep is not None else None
        now = datetime.now(UTC)
        if existing is not None:
            existing.estimate = estimate
            existing.load = load
            existing.sweep = sweep
            existing.computed_at = now
            existing.duration_ms = duration_ms
            existing.snapshot_ids = dict(snapshots)
            existing.engine_id = self.evaluator.engine_id
            await self.db.flush()
            return existing
        if scenario_id is None:  # pragma: no cover - callers store only saved scenarios
            raise ValueError("an evaluation can only be stored for a saved scenario")
        try:
            async with self.db.begin_nested():
                record = await self.evaluations.add(
                    scenario_id=scenario_id,
                    input_hash=digest,
                    estimate=estimate,
                    load=load,
                    computed_at=now,
                    duration_ms=duration_ms,
                    price_snapshot_id=_snapshot_uuid(snapshots),
                    definition_set_version_id=inputs.definition_set_version_id,
                    snapshot_ids=dict(snapshots),
                    engine_id=self.evaluator.engine_id,
                )
                record.sweep = sweep
        except IntegrityError:
            # Another request stored the same inputs first; use its row.
            found = await self.evaluations.get_by_input_hash(digest)
            if found is None:  # pragma: no cover - the conflicting row was deleted
                raise
            return found
        return record
