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

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.history.model import Change, Step
from stackweight_server.db.base import new_id
from stackweight_server.db.models import (
    ChangeRecord,
    EvaluationRecord,
    Scan,
)
from stackweight_server.db.models.enums import ChangeStatus
from stackweight_server.evaluation.evaluator import (
    EvaluationInputError,
    RecordedVersion,
    input_hash,
)
from stackweight_server.evaluation.inputs import evaluation_inputs
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import Evaluations, output_of, spec_of
from stackweight_server.history.figures import money
from stackweight_server.jobs.events import JobEvents, ScanEvent
from stackweight_server.repositories.scans import ScenarioRepository

CHANGE_RETENTION_SECONDS: Final = 3600
"""How long the last event of a comparison is kept for replay."""
MOST_IN_HEADLINE: Final = 3
FIRST_SCAN: Final = "The starting point"
READY: Final = "The comparison is ready."
FAILED: Final = "The two versions could not be compared."

type Tick = Callable[[int, int], None]


def change_stream(key: str) -> str:
    """Return the event stream of a comparison."""
    return f"sw:change:{key}"


@dataclass(frozen=True, slots=True)
class Pair:
    """Two versions, ready to be compared, and the key of the result."""

    key: str
    before: RecordedVersion
    after: RecordedVersion


def headline(change: Change) -> str:
    """Return the largest causes of a change in one line, such as ``api-3 added +$73``.

    What was edited comes with what it did; what only moved is named like the rest. Parts
    without a price are named when there is nothing else to say.
    """
    sums: dict[str, tuple[Decimal, Step]] = {}
    for step in change.steps:
        if step.usd:
            name = step.address or step.label
            usd, first = sums.get(name, (Decimal(0), step))
            sums[name] = (usd + step.usd, first)
    ranked = sorted(sums.values(), key=lambda s: -abs(s[0]))
    words = {"add": " added", "remove": " removed"}
    out = [f"{s.label}{words.get(s.kind, '')} {money(usd)}" for usd, s in ranked if usd]
    if not out:
        out = [f"{s.title}, not priced" for s in change.steps if s.usd is None]
    if not out:
        return "Edited, same price" if change.steps else "Nothing changed"
    return ", ".join(out[:MOST_IN_HEADLINE])


def summary_of(change: Change, key: str) -> dict[str, Any]:
    """Return what the history list keeps of a comparison with the scan before."""
    counts = {s: 0 for s in ("added", "changed", "removed")}
    for resource in change.resources:
        if resource.status in counts:
            counts[resource.status] += 1
    return {"state": "ready", "key": key, "headline": headline(change)[:500], **counts}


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

    async def _baseline(self, scan: Scan) -> ScenarioSpec:
        record = await ScenarioRepository(self.db).baseline_for_scan(scan.id)
        return spec_of(record) if record is not None else ScenarioSpec()

    async def recorded(self, scan: Scan) -> tuple[RecordedVersion, str]:
        """Return a scan as it was worked out for the history, and a hash of it.

        Raises:
            EvaluationInputError: The scan has no stack or was never evaluated.
        """
        found = scan.recorded_evaluation_id
        record = await self.db.get(EvaluationRecord, found) if found is not None else None
        if record is None:
            raise EvaluationInputError("it has no estimate yet")
        spec = await self._baseline(scan)
        if record.definition_set_version_id is not None:
            # The load version it was worked out with, not the one the project has now.
            spec = spec.model_copy(
                update={"definition_set_version_id": record.definition_set_version_id}
            )
        version, _, _ = await self._version(scan, spec)
        if record.definition_set_version_id is None:
            version = _without_load(version)
        output = await asyncio.to_thread(output_of, record)
        snapshots = tuple(sorted((record.snapshot_ids or {}).items()))
        version = replace(version, snapshots=snapshots, engine_id=record.engine_id, output=output)
        return version, f"{record.input_hash}:{version.inputs.system}"

    async def _version(
        self, scan: Scan, spec: ScenarioSpec
    ) -> tuple[RecordedVersion, uuid.UUID, dict[str, str]]:
        stack_id, stack = await self.runner.stack_of(scan)
        spec = await self.runner.with_project_defaults(scan, spec)
        adjustments = await self.runner.adjustments_for(scan, spec)
        inputs = await evaluation_inputs(self.db, scan, spec)
        stack = await self.runner.arranged(stack, inputs)
        providers = {r.provider for r in stack.resources}
        snapshots = await asyncio.to_thread(self.runner.evaluator.snapshot_ids, providers)
        return RecordedVersion(stack, spec, adjustments, inputs), stack_id, snapshots

    async def today(self, scan: Scan, like: Scan | None = None) -> tuple[RecordedVersion, str]:
        """Return a scan under the present prices, load and settings, and a hash of it.

        With ``like``, the load version pushed with that scan is used, so two scans of
        different branches are looked at under one load.
        """
        spec = await self._baseline(scan)
        if like is not None:
            spec = spec.model_copy(
                update={
                    "definition_set_version_id": (
                        await self._baseline(like)
                    ).definition_set_version_id
                }
            )
        version, stack_id, snapshots = await self._version(scan, spec)
        digest = input_hash(
            stack_id=stack_id,
            scenario=version.scenario,
            adjustments=version.adjustments,
            snapshot_ids=snapshots,
            engine_id=self.runner.evaluator.engine_id,
            inputs=version.inputs,
        )
        return version, digest

    async def pair(self, before: Scan, after: Scan, *, same_inputs: bool) -> Pair:
        """Return two scans ready to be compared.

        Raises:
            EvaluationInputError: One of them has no estimate yet.
        """
        if same_inputs:
            old, new = await self.today(before, like=after), await self.today(after)
        else:
            old, new = await self.recorded(before), await self.recorded(after)
        payload = json.dumps(
            [self.runner.evaluator.engine_id, old[1], new[1], same_inputs, "change/1"]
        )
        return Pair(hashlib.sha256(payload.encode()).hexdigest(), old[0], new[0])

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


def _without_load(version: RecordedVersion) -> RecordedVersion:
    """Return a version that was worked out before the project had a load definition."""
    inputs = replace(version.inputs, definitions_source=None, definition_set_version_id=None)
    return replace(version, inputs=inputs)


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
