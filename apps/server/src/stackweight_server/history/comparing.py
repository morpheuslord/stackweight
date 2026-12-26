"""Working out what differs between two scans, and keeping the result for good.

A comparison is stored under a hash of everything it depends on: both versions' evaluations,
the mode, the project's decisions about its deployments and the engine. So a stored one is
never out of date and never has to be thrown away; a new price list or load definition simply
gives another key where it matters.

There are no permission checks here; the services and jobs that call this do them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.history.measure import minus
from stackweight.history.measure import total as exact_sum
from stackweight.history.model import Change, Step
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.engine import LoadResult
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.base import new_id
from stackweight_server.db.models import (
    ChangeRecord,
    DefinitionSetVersion,
    EvaluationRecord,
    ParsedStackRecord,
    Scan,
)
from stackweight_server.db.models.enums import ChangeStatus
from stackweight_server.evaluation.around import Around, inputs_of
from stackweight_server.evaluation.evaluator import (
    EvaluationInputError,
    EvaluationInputs,
    RecordedVersion,
    compiled_definitions,
    input_hash,
)
from stackweight_server.evaluation.inputs import evaluation_inputs, system_settings
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import Evaluations, output_of, spec_of
from stackweight_server.history import engine
from stackweight_server.jobs.events import JobEvents, ScanEvent
from stackweight_server.repositories.scans import ScenarioRepository

_FORMAT: Final = "change/1"
"""Raise it when stored comparisons must not be used any more."""
CHANGE_RETENTION_SECONDS: Final = 3600
"""How long the last event of a comparison is kept for replay."""
MOST_IN_HEADLINE: Final = 3
FIRST_SCAN: Final = "The starting point"
READY: Final = "The comparison is ready."
FAILED: Final = "The two versions could not be compared."

_COSTS: Final = text(
    """
    SELECT item.value ->> 'address', sum((item.value ->> 'monthly_usd')::numeric)
    FROM evaluations
    CROSS JOIN LATERAL jsonb_array_elements(evaluations.estimate -> 'line_items') AS item
    WHERE evaluations.id = :id AND item.value ->> 'monthly_usd' IS NOT NULL
    GROUP BY 1
    """
)

_HALF_A_CENT: Final = Decimal("0.005")
_FROM_CODE: Final = ("add", "remove", "change", "follow")

type Tick = Callable[[int, int], None]


def change_stream(key: str) -> str:
    """Return the event stream of a comparison."""
    return f"sw:change:{key}"


@dataclass(frozen=True, slots=True)
class Pair:
    """Two versions, ready to be compared."""

    before: RecordedVersion
    after: RecordedVersion


@dataclass(frozen=True, slots=True)
class _Setup:
    """What a scan is looked at with, without its stack."""

    scenario: ScenarioSpec
    adjustments: PricingAdjustments
    inputs: EvaluationInputs


def headline(change: Change, since_usd: Decimal | None = None) -> str:
    """Return the largest causes of a change in one line, such as ``api-3 added +$73``.

    What was edited comes with what it did; what only moved is named like the rest, and what
    moved by less than half a cent is left out. Parts without a price are named when there is
    nothing else to say.

    Args:
        change: The comparison with the scan before.
        since_usd: The total that the last event before the scan left. A new load, price list or
            release has a row of its own then; when the code explains what came after it, only
            the code is named.
    """
    sums: dict[str, tuple[Decimal, Step]] = {}
    steps = change.steps
    if since_usd is not None:
        coded = [s for s in steps if s.kind in _FROM_CODE]
        left = minus(change.after.total_usd, since_usd)
        if abs(minus(left, exact_sum(s.usd for s in coded if s.usd is not None))) < _HALF_A_CENT:
            steps = coded
    for step in steps:
        if step.usd:
            name = step.address or step.label
            usd, first = sums.get(name, (Decimal(0), step))
            sums[name] = (usd + step.usd, first)
    ranked = sorted(sums.values(), key=lambda s: -abs(s[0]))
    words = {"add": " added", "remove": " removed"}
    lost = [f"{s.label} has no known price now" for s in change.steps if s.lost_price]
    ranked = [(usd, s) for usd, s in ranked if not s.lost_price]
    out = lost + [
        f"{s.label}{words.get(s.kind, '')} {engine.money(usd, signed=True)}"
        for usd, s in ranked
        if abs(usd) >= _HALF_A_CENT
    ]
    if not out:
        out = [f"{s.title}, not priced" for s in change.steps if s.usd is None]
    if not out:
        out = [f"{name}, not priced" for name in change.not_known]
    if not out:
        return "Edited, same price" if change.steps else "Nothing changed"
    return ", ".join(out[:MOST_IN_HEADLINE])


def summary_of(change: Change, key: str, since_usd: Decimal | None) -> dict[str, Any]:
    """Return what the history list keeps of a comparison with the scan before.

    ``since_usd`` is the total that the last event in between left, if there was one.
    """
    counts = {s: 0 for s in ("added", "changed", "removed")}
    for resource in change.resources:
        if resource.status in counts:
            counts[resource.status] += 1
    return {"state": "ready", "key": key, "headline": headline(change, since_usd)[:500], **counts}


class Comparisons:
    """Finds, stores and computes comparisons on a database session.

    Args:
        db: The session; the caller commits unless a method says otherwise.
        runner: Runs evaluations and comparisons in the process's executor.
    """

    def __init__(self, db: AsyncSession, runner: Evaluations) -> None:
        """Keep the collaborators."""
        self.db = db
        self.runner = runner

    async def _spec(self, scan: Scan) -> ScenarioSpec:
        record = await ScenarioRepository(self.db).baseline_for_scan(scan.id)
        return spec_of(record) if record is not None else ScenarioSpec()

    async def _setup_then(self, scan: Scan, evaluation: EvaluationRecord) -> _Setup:
        """Return the load, prices and settings an evaluation was made with."""
        kept = await self.db.scalar(
            select(EvaluationRecord.made_with).where(EvaluationRecord.id == evaluation.id)
        )
        if kept is None:  # of an older release: the load version is known, the settings are not
            load = evaluation.definition_set_version_id
            return await self._setup(scan, load, no_load=load is None)
        around = Around.model_validate(kept)
        spec = await self._spec(scan)
        update = {"definition_set_version_id": around.load_version}
        spec = await self.runner.with_project_defaults(scan, spec.model_copy(update=update), around)
        adjustments = await self.runner.adjustments_for(scan, spec, around)
        return _Setup(spec, adjustments, await inputs_of(self.db, around))

    async def _setup(
        self, scan: Scan, load_version: uuid.UUID | None, *, no_load: bool = False
    ) -> _Setup:
        spec = await self._spec(scan)
        if load_version is not None:
            spec = spec.model_copy(update={"definition_set_version_id": load_version})
        spec = await self.runner.with_project_defaults(scan, spec)
        adjustments = await self.runner.adjustments_for(scan, spec)
        inputs = await evaluation_inputs(self.db, scan, spec)
        if no_load:
            inputs = replace(inputs, definitions_source=None, definition_set_version_id=None)
        return _Setup(spec, adjustments, inputs)

    async def _record(self, scan: Scan) -> EvaluationRecord:
        """Return the evaluation the history shows, without its documents.

        Raises:
            EvaluationInputError: The scan was never evaluated.
        """
        found = await self.db.execute(
            select(EvaluationRecord)
            .where(EvaluationRecord.id == scan.recorded_evaluation_id)
            .options(
                defer(EvaluationRecord.estimate),
                defer(EvaluationRecord.load),
                defer(EvaluationRecord.sweep),
            )
        )
        record = found.scalar_one_or_none()
        if record is None:
            raise EvaluationInputError(f"scan #{scan.number} has no estimate yet")
        return record

    async def _pushed_with(self, scan: Scan) -> uuid.UUID | None:
        """Return the load version a scan is tied to, when it was pushed on a branch."""
        record = await ScenarioRepository(self.db).baseline_for_scan(scan.id)
        return record.definition_set_version_id if record is not None else None

    async def pinned_load(self, scan: Scan) -> str | None:
        """Return the load definition a scan was pushed with on a branch, if it was."""
        version_id = await self._pushed_with(scan)
        version = (
            await self.db.get(DefinitionSetVersion, version_id) if version_id is not None else None
        )
        return version.source_yaml if version is not None else None

    async def compiled_load(self, scan: Scan, spec: ScenarioSpec) -> CompiledDefinitions | None:
        """Return the load definition a scan is looked at with today, compiled."""
        inputs = await evaluation_inputs(self.db, scan, spec)
        if inputs.definitions_source is None:
            return None
        return await asyncio.to_thread(compiled_definitions, inputs.definitions_source)

    async def _today(self, scan: Scan, load_version: uuid.UUID | None) -> str:
        """Return a hash of a scan under the present prices, load and settings."""
        setup = await self._setup(scan, load_version)
        stack_id = await self.db.scalar(
            select(ParsedStackRecord.id).where(ParsedStackRecord.scan_id == scan.id)
        )
        if stack_id is None:
            raise EvaluationInputError(f"scan #{scan.number} was not read")
        providers = (scan.system or {}).get("providers")
        if providers is None:  # a scan of an older release
            _, stack = await self.runner.stack_of(scan)
            providers = sorted({r.provider for r in stack.resources})
        snapshots = await asyncio.to_thread(self.runner.evaluator.snapshot_ids, providers)
        return input_hash(
            stack_id=stack_id,
            scenario=setup.scenario,
            adjustments=setup.adjustments,
            snapshot_ids=snapshots,
            engine_id=self.runner.evaluator.engine_id,
            inputs=setup.inputs,
        )

    async def key(self, before: Scan, after: Scan, *, same_inputs: bool) -> str:
        """Return the key of a comparison without reading a stack or an estimate.

        Raises:
            EvaluationInputError: One of the scans has no estimate yet.
        """
        if same_inputs:
            load = await self._pushed_with(after)
            sides = [await self._today(s, load) for s in (before, after)]
        else:
            sides = [(await self._record(s)).input_hash for s in (before, after)]
        system = await system_settings(self.db, after.project_id)
        payload = json.dumps(
            [_FORMAT, self.runner.evaluator.engine_id, *sides, same_inputs, system]
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    async def _loaded(self, scan: Scan, setup: _Setup) -> RecordedVersion:
        _, stack = await self.runner.stack_of(scan)
        stack = await self.runner.arranged(stack, setup.inputs)
        return RecordedVersion(stack, setup.scenario, setup.adjustments, setup.inputs)

    async def _recorded(self, scan: Scan) -> RecordedVersion:
        """Return a scan as it was worked out for the history."""
        record = await self._record(scan)
        # What it was worked out with, not what the project has now.
        setup = await self._setup_then(scan, record)
        version = await self._loaded(scan, setup)
        await self.db.refresh(record, ["estimate", "load", "sweep"])
        return replace(
            version,
            snapshots=tuple(sorted((record.snapshot_ids or {}).items())),
            engine_id=record.engine_id,
            output=await asyncio.to_thread(output_of, record),
        )

    async def pair(self, before: Scan, after: Scan, *, same_inputs: bool) -> Pair:
        """Return two scans ready to be compared.

        With ``same_inputs`` both are looked at with today's prices and the load version of the
        later one, so two scans of different branches differ only in their code.

        Raises:
            EvaluationInputError: One of them has no estimate yet.
        """
        if not same_inputs:
            return Pair(await self._recorded(before), await self._recorded(after))
        load = await self._pushed_with(after)
        return Pair(
            await self._loaded(before, await self._setup(before, load)),
            await self._loaded(after, await self._setup(after, load)),
        )

    async def what_if(self, scan: Scan, stack: ParsedStack, load_yaml: str | None) -> Pair:
        """Return a scan and another system in its place, both with today's prices.

        For showing what a merge would do before it is saved.
        """
        load = await self._pushed_with(scan)
        setup = await self._setup(scan, load)
        inputs = replace(setup.inputs, definitions_source=load_yaml)
        after = await self.runner.arranged(stack, inputs)
        return Pair(
            await self._loaded(scan, setup),
            RecordedVersion(after, setup.scenario, setup.adjustments, inputs),
        )

    async def find(self, key: str) -> ChangeRecord | None:
        """Return the stored comparison with this key."""
        found = await self.db.execute(select(ChangeRecord).where(ChangeRecord.key == key))
        return found.scalar_one_or_none()

    async def reserve(
        self, key: str, before: Scan, after: Scan, *, same_inputs: bool
    ) -> ChangeRecord:
        """Return the row of a comparison, made when it is not there yet."""
        await self.db.execute(
            insert(ChangeRecord)
            .values(
                id=new_id(),
                project_id=after.project_id,
                key=key,
                from_scan_id=before.id,
                to_scan_id=after.id,
                same_inputs=same_inputs,
                status=ChangeStatus.QUEUED,
            )
            .on_conflict_do_nothing(index_elements=[ChangeRecord.key])
        )
        found = await self.find(key)
        if found is None:  # pragma: no cover - inserted or found just above
            raise LookupError(key)
        return found

    async def costs(self, scan: Scan) -> dict[str, Decimal]:
        """Return the monthly cost per address, as it was worked out for the history."""
        rows = await self.db.execute(_COSTS, {"id": scan.recorded_evaluation_id})
        return {str(address): Decimal(usd) for address, usd in rows.all()}

    async def load_of(self, scan: Scan) -> LoadResult | None:
        """Return the load a scan was worked out with for the history; None without one."""
        found = await self.db.scalar(
            select(EvaluationRecord.load["result"]).where(
                EvaluationRecord.id == scan.recorded_evaluation_id
            )
        )
        return await asyncio.to_thread(LoadResult.model_validate, found) if found else None

    async def compute(self, pair: Pair, *, same_inputs: bool, progress: Tick | None) -> Change:
        """Compare two versions in the executor."""
        return await self.runner.explain(
            pair.before, pair.after, same_inputs=same_inputs, progress=progress
        )

    async def finish(self, record: ChangeRecord, change: Change, seconds: float) -> None:
        """Store a result."""
        record.status = ChangeStatus.DONE
        record.result = change.model_dump(mode="json")
        record.duration_ms = round(seconds * 1000)
        await self.db.flush()


def reporter(
    events: JobEvents, key: str, loop: asyncio.AbstractEventLoop
) -> Callable[[int, int], None]:
    """Return a progress callback that publishes on the comparison's stream."""
    last = 0.0

    def tick(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last < 0.25 and done < total:
            return
        last = now
        event = ScanEvent(
            stage="evaluating",
            message=f"Pricing version {done} of {total}",
            progress=min(done / total, 1.0) if total else 0.0,
        )
        asyncio.run_coroutine_threadsafe(
            events.publish_to(
                change_stream(key), event, retention_seconds=CHANGE_RETENTION_SECONDS
            ),
            loop,
        )

    return tick
