"""Evaluation, comparison, export and the diagram view of a scan.

Interactive evaluations run the engine without a sweep in the evaluation executor. After a
saved scenario is evaluated, a sweep job is queued when the engine can compute one.
"""

from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import Any, Final, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from stackweight.access import AccessMap, access_map
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.model import Estimate, ResourceState
from stackweight.graph.build import StackGraph, build_graph
from stackweight.graph.grouping import GroupNode, group_tree, security_group_hulls
from stackweight.graph.services import with_services
from stackweight.history.system import live_stack
from stackweight.load.services_schema import ServiceDef
from stackweight.load.upsize import ClassSuggestion
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import ParsedStack, StackWarning
from stackweight.models.resource import Resource
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.model import ScenarioError
from stackweight.scenario.review import ReviewedUnknown, review
from stackweight.security.worth import Worth
from stackweight_server.auth.principal import Principal
from stackweight_server.db.models import EvaluationRecord, Project, Scan, ScenarioRecord
from stackweight_server.evaluation.cache import OutputCache
from stackweight_server.evaluation.evaluator import EvaluationInputs, compiled_definitions
from stackweight_server.evaluation.explain import PriceStatus, UnpricedNote, explain, price_status
from stackweight_server.evaluation.inputs import definition_version, system_settings
from stackweight_server.evaluation.progress import ProgressTarget
from stackweight_server.evaluation.scenario import ScenarioSpec, to_core_scenario
from stackweight_server.evaluation.store import (
    EngineStopped,
    Evaluated,
    EvaluationInputError,
    Evaluations,
)
from stackweight_server.evaluation.turns import CallerGone
from stackweight_server.jobs.events import (
    EVALUATION_RETENTION_SECONDS,
    EVALUATION_STREAM_SECONDS,
    ScanEvent,
    evaluation_stream,
)
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    Problem,
    ServiceUnavailableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import EvaluationRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.scans import ScanService
from stackweight_server.services.scenarios import ScenarioService, stored_spec

EVALUATION_NOT_FOUND = "The evaluation does not exist or you cannot see it."
VERSION_NOT_FOUND = "The definition set version does not exist or belongs to another project."
WAITING = "Waiting for an evaluation worker"
READY = "The estimate is ready."
FAILED = "The estimate could not be computed."
HUNG_UP = "Nobody waits for this evaluation any more, so it was not begun."
STOPPED = (
    "The calculation stopped unexpectedly. Try again; if it keeps happening, check the "
    "server's memory."
)
CSV_COLUMNS: Final = (
    "address",
    "type",
    "component",
    "category",
    "quantity",
    "unit",
    "unit_price_usd",
    "monthly_usd",
    "state",
    "reason",
    "sku",
    "why_unpriced",
)
type SweepStatus = Literal["pending", "ready", "unavailable", "not_requested"]


class ResourceView(Resource):
    """A resource on the diagram, with its estimate state and security groups."""

    state: ResourceState | None = None
    security_groups: list[str] = Field(default_factory=list)


class GraphView(BaseModel):
    """Everything the diagram draws for one scan."""

    resources: list[ResourceView]
    edges: list[Edge]
    groups: list[GroupNode]
    security_group_hulls: dict[str, list[str]]


class UnknownsView(BaseModel):
    """The scan's unknown values, each once with what it matters to, and the parser's warnings."""

    unknowns: list[ReviewedUnknown]
    fillable_count: int
    warnings: list[StackWarning]


class Delta(BaseModel):
    """Monthly cost of one key in two evaluations, and the change."""

    key: str
    base_usd: Decimal
    other_usd: Decimal
    delta_usd: Decimal


class Comparison(BaseModel):
    """Differences between two scenarios' estimates."""

    base_scenario_id: uuid.UUID
    other_scenario_id: uuid.UUID
    total: Delta
    by_category: list[Delta]
    by_resource: list[Delta]
    state_changes: dict[str, tuple[ResourceState | None, ResourceState | None]]
    base_unpriced: int = 0
    """Unpriced resources in the base estimate, so its total is partial or unknown."""
    other_unpriced: int = 0
    """Unpriced resources in the other estimate."""


def _deltas(base: dict[str, Decimal], other: dict[str, Decimal]) -> list[Delta]:
    out = []
    for key in sorted(set(base) | set(other)):
        a, b = base.get(key, Decimal(0)), other.get(key, Decimal(0))
        if a != b:
            out.append(Delta(key=key, base_usd=a, other_usd=b, delta_usd=b - a))
    return out


def _by_resource(estimate: Estimate) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for item in estimate.line_items:
        if item.monthly_usd is not None:
            totals[item.address] = totals.get(item.address, Decimal(0)) + item.monthly_usd
    return totals


def compare_estimates(
    base_id: uuid.UUID, base: Estimate, other_id: uuid.UUID, other: Estimate
) -> Comparison:
    """Return the cost and state differences between two estimates."""
    states = {}
    for address in sorted(set(base.resource_states) | set(other.resource_states)):
        a, b = base.resource_states.get(address), other.resource_states.get(address)
        if a != b:
            states[address] = (a, b)
    a_total, b_total = base.totals.total_usd, other.totals.total_usd
    return Comparison(
        base_scenario_id=base_id,
        other_scenario_id=other_id,
        total=Delta(key="total", base_usd=a_total, other_usd=b_total, delta_usd=b_total - a_total),
        by_category=_deltas(base.totals.by_category, other.totals.by_category),
        by_resource=_deltas(_by_resource(base), _by_resource(other)),
        state_changes=states,
        base_unpriced=_incomplete(base),
        other_unpriced=_incomplete(other),
    )


def _incomplete(estimate: Estimate) -> int:
    """Return how many resources have no price, or a charge that has none."""
    coverage = estimate.coverage
    return coverage.counts.get(ResourceState.UNPRICED, 0) + coverage.partly_priced


def _text(value: object) -> str:
    return "" if value is None else str(value)


_NUMERIC: Final = frozenset({4, 6, 7})
_FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")


def _defuse(cell: str) -> str:
    """Prefix text that spreadsheet programs would run as a formula."""
    return f"'{cell}" if cell.startswith(_FORMULA_START) else cell


def estimate_csv(
    estimate: Estimate, types: dict[str, str], unpriced: list[UnpricedNote] | None = None
) -> str:
    """Return the line items as CSV with :data:`CSV_COLUMNS`.

    ``why_unpriced`` holds the plain sentence of the item's note in ``unpriced``.
    """
    why = {(n.address, n.component_id): n.message for n in unpriced or []}
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for item in estimate.line_items:
        state = estimate.resource_states.get(item.address)
        row = [
            item.address,
            types.get(item.address, ""),
            item.component_id,
            item.category,
            _text(item.quantity),
            item.unit,
            _text(item.unit_price_usd),
            _text(item.monthly_usd),
            _text(state.value if state else None),
            _text(item.reason),
            " ".join(item.price_skus),
            why.get((item.address, item.component_id), ""),
        ]
        writer.writerow([c if i in _NUMERIC else _defuse(c) for i, c in enumerate(row)])
    return buffer.getvalue()


def _types(stack: ParsedStack, spec: ScenarioSpec, definitions: str | None) -> dict[str, str]:
    core, _ = to_core_scenario(stack, spec, PricingAdjustments())
    try:
        graph, _ = apply_scenario(stack, core, builtin_catalog(), _services(definitions))
    except ScenarioError:
        graph = drawn_graph(stack, definitions)
    return {address: r.type for address, r in graph.resources.items()}


def _services(definitions: str | None) -> dict[str, ServiceDef]:
    """Return the services a definition set names; none when it no longer compiles."""
    if definitions is None:
        return {}
    try:
        return dict(compiled_definitions(definitions).doc.services)
    except EvaluationInputError:
        return {}


def drawn_graph(stack: ParsedStack, definitions: str | None) -> StackGraph:
    """Return the graph of a stack with the services its load definitions name.

    Definitions that no longer compile add nothing: the evaluation reports them.
    """
    catalog = builtin_catalog()
    return with_services(build_graph(stack, catalog), _services(definitions), catalog)


def graph_view(
    stack: ParsedStack, states: dict[str, ResourceState], definitions: str | None = None
) -> GraphView:
    """Build the diagram view of a parsed stack and the services its definitions name."""
    graph = drawn_graph(stack, definitions)
    hulls = security_group_hulls(graph)
    groups_of: dict[str, list[str]] = {}
    for group, members in hulls.items():
        for member in members:
            groups_of.setdefault(member, []).append(group)
    # The resources were validated with the stack; doing it again for the view took half the
    # time of this answer.
    resources = [
        ResourceView.model_construct(
            **dict(resource),
            state=states.get(address),
            security_groups=sorted(groups_of.get(address, [])),
        )
        for address, resource in graph.resources.items()
    ]
    return GraphView(
        resources=resources,
        edges=graph.edges,
        groups=group_tree(graph),
        security_group_hulls=hulls,
    )


def progress_owner(principal: Principal) -> str:
    """Name the caller in an evaluation's progress stream, so only they can read it."""
    if principal.kind == "user":
        return f"user:{principal.user_id}"
    return f"agent:{principal.agent_key_id}"


class EvaluationService:
    """Evaluation endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        services = ctx.services
        self.runner = Evaluations(
            ctx.db,
            services.evaluator,
            services.eval_executor,
            services.metrics.evaluation_seconds.labels("interactive").observe,
            events=services.events,
            cache=OutputCache(services.redis, services.settings.evaluation_cache_minutes * 60),
        )
        self.scans = ScanService(ctx)
        self.scenarios = ScenarioService(ctx)
        self._status: PriceStatus | None = None

    async def unpriced_notes(self, estimate: Estimate) -> list[UnpricedNote]:
        """Return why each unpriced part of ``estimate`` has no price."""
        if self._status is None:
            self._status = await price_status(self.ctx.db, self.ctx.services.settings)
        return explain(estimate, self._status)

    async def _run(
        self,
        scan: Scan,
        spec: ScenarioSpec,
        scenario_id: uuid.UUID | None,
        *,
        with_sweep: bool = False,
        progress: ProgressTarget | None = None,
        turn: AbstractAsyncContextManager[None] | None = None,
    ) -> Evaluated:
        try:
            return await self.runner.evaluate(
                scan,
                spec,
                scenario_id=scenario_id,
                with_sweep=with_sweep,
                progress=progress,
                turn=turn,
            )
        except EvaluationInputError as exc:
            raise ConflictProblem(f"This scan cannot be evaluated: {exc}.") from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(STOPPED, extra={"retryable": True}) from exc

    def _progress_target(self, token: str) -> ProgressTarget:
        stream = evaluation_stream(progress_owner(self.ctx.principal), token)
        return ProgressTarget(stream, EVALUATION_RETENTION_SECONDS)

    async def _report(self, target: ProgressTarget | None, event: ScanEvent) -> None:
        """Publish an evaluation event; progress is best effort, so a failure is ignored."""
        if target is None:
            return
        with contextlib.suppress(Exception):
            await self.ctx.services.events.publish_to(
                target.stream, event, retention_seconds=target.retention_seconds
            )

    async def evaluate_saved(self, scenario_id: uuid.UUID) -> tuple[Evaluated, SweepStatus]:
        """Evaluate a saved scenario, store the result and queue its sweep."""
        record, scan = await self.scenarios.require(scenario_id, Permission.SCAN_READ)
        result = await self._run(scan, stored_spec(record), record.id)
        await self.ctx.commit()
        if result.output.sweep is not None:
            return result, "ready"
        if not result.sweepable:
            return result, "unavailable"
        jobs = self.ctx.services.jobs
        await asyncio.to_thread(jobs.evaluate_scenario, record.id, with_sweep=True)
        return result, "pending"

    async def evaluate_inline(
        self,
        scan_id: uuid.UUID,
        spec: ScenarioSpec,
        *,
        sweep: bool = False,
        progress_token: str | None = None,
        gone: Callable[[], Awaitable[bool]] | None = None,
    ) -> tuple[Evaluated, SweepStatus]:
        """Evaluate an unsaved scenario; nothing is stored.

        Args:
            scan_id: The scan.
            spec: The scenario.
            sweep: Also compute the load sweep, when the engine can.
            progress_token: The caller's token for this evaluation: its progress is
                published on a stream only the caller can read (:meth:`progress_events`).
            gone: Whether the caller has hung up, as the editor does when an edit is followed by
                another one; an evaluation that has not begun by then never does.
        """
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        target = self._progress_target(progress_token) if progress_token else None
        await self._report(target, ScanEvent(stage="queued", message=WAITING))
        turn = self.ctx.services.eval_turns.turn(progress_owner(self.ctx.principal), gone)
        try:
            result = await self._run(scan, spec, None, with_sweep=sweep, progress=target, turn=turn)
        except CallerGone as exc:
            await self._report(target, ScanEvent(stage="failed", message=HUNG_UP))
            raise ServiceUnavailableProblem(HUNG_UP, extra={"retryable": True}) from exc
        except BaseException as exc:
            message = exc.detail if isinstance(exc, Problem) and exc.detail else FAILED
            await self._report(target, ScanEvent(stage="failed", message=message))
            raise
        await self._report(target, ScanEvent(stage="done", message=READY, progress=1.0))
        if not sweep:
            return result, "not_requested"
        return result, "ready" if result.output.sweep is not None else "unavailable"

    async def progress_events(self, token: str) -> AsyncIterator[ScanEvent]:
        """Return the progress events of the caller's evaluation with ``token``.

        The last event is replayed first; the stream ends at ``done`` or ``failed``, or after
        a few minutes.
        """
        stream = self._progress_target(token).stream
        return self.ctx.services.events.subscribe_to(stream, max_seconds=EVALUATION_STREAM_SECONDS)

    async def suggest_class(
        self,
        scan_id: uuid.UUID,
        spec: ScenarioSpec,
        address: str,
        *,
        dimension: str | None,
        target: float,
    ) -> ClassSuggestion:
        """Suggest a bigger instance class for one resource under an unsaved scenario."""
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        try:
            return await self.runner.suggest_class(
                scan, spec, address, dimension=dimension, target=target
            )
        except EvaluationInputError as exc:
            raise ConflictProblem(f"No class can be suggested: {exc}.") from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(STOPPED, extra={"retryable": True}) from exc

    async def get(self, evaluation_id: uuid.UUID) -> EvaluationRecord:
        """Return a stored evaluation the caller can read."""
        record = await EvaluationRepository(self.ctx.db).get(evaluation_id)
        if record is None:
            raise NotFoundProblem(EVALUATION_NOT_FOUND)
        try:
            await self.scenarios.require(record.scenario_id, Permission.SCAN_READ)
        except NotFoundProblem as exc:
            raise NotFoundProblem(EVALUATION_NOT_FOUND) from exc
        return record

    async def compare(self, base_id: uuid.UUID, other_id: uuid.UUID) -> Comparison:
        """Evaluate two scenarios (stored results are reused) and compare them."""
        estimates = []
        for scenario_id in (base_id, other_id):
            record, scan = await self.scenarios.require(scenario_id, Permission.SCAN_READ)
            estimates.append((await self._run(scan, stored_spec(record), record.id)).output)
        await self.ctx.commit()
        return compare_estimates(base_id, estimates[0].estimate, other_id, estimates[1].estimate)

    async def export(
        self, scenario_id: uuid.UUID, fmt: Literal["json", "csv"]
    ) -> tuple[ScenarioRecord, Evaluated, str | None]:
        """Evaluate a scenario and return it with the CSV text when ``fmt`` is ``csv``."""
        record, scan = await self.scenarios.require(scenario_id, Permission.SCAN_READ)
        spec = stored_spec(record)
        result = await self._run(scan, spec, record.id)
        await self.ctx.commit()
        if fmt == "json":
            return record, result, None
        _, stack = await self.runner.stack_of(scan)
        source = await self._definitions(scan, spec.definition_set_version_id)
        types = await asyncio.to_thread(_types, stack, spec, source)
        notes = await self.unpriced_notes(result.output.estimate)
        return record, result, estimate_csv(result.output.estimate, types, notes)

    async def _stack(self, scan: Scan) -> ParsedStack:
        try:
            _, stack = await self.runner.stack_of(scan)
        except EvaluationInputError as exc:
            raise ConflictProblem("The scan has no parsed stack yet.") from exc
        system = await system_settings(self.ctx.db, scan.project_id)
        return await self.runner.arranged(stack, EvaluationInputs(system=system))

    async def graph(self, scan_id: uuid.UUID, version_id: uuid.UUID | None = None) -> GraphView:
        """Return the diagram view, with states from the baseline's stored evaluation.

        ``version_id`` names the definition set version whose services are drawn; the
        project's own definitions are used without it.
        """
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        stack = await self._stack(scan)
        states = await self._baseline_states(scan)
        source = await self._definitions(scan, version_id)
        return await asyncio.to_thread(graph_view, stack, states, source)

    async def access(self, scan_id: uuid.UUID, version_id: uuid.UUID | None = None) -> AccessMap:
        """Return who can reach each resource and what each role may do."""
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        graph = await self.drawn(scan, version_id)
        return await asyncio.to_thread(lambda: access_map(graph)[0])

    async def drawn(
        self, scan: Scan, version_id: uuid.UUID | None, *, live: bool = False
    ) -> StackGraph:
        """Return the scan's graph with the services its load definitions name.

        With ``live`` without test and staging copies, as a comparison counts it.
        """
        stack = await self._stack(scan)
        if live:
            stack = await asyncio.to_thread(live_stack, stack)
        source = await self._definitions(scan, version_id)
        return await asyncio.to_thread(drawn_graph, stack, source)

    async def _definitions(self, scan: Scan, version_id: uuid.UUID | None) -> str | None:
        project = await self.ctx.db.get(Project, scan.project_id)
        if project is None:  # pragma: no cover - the scan's project cascades on delete
            return None
        try:
            version = await definition_version(self.ctx.db, project, version_id)
        except EvaluationInputError as exc:
            raise NotFoundProblem(VERSION_NOT_FOUND) from exc
        return version.source_yaml if version is not None else None

    async def _baseline_states(self, scan: Scan) -> dict[str, ResourceState]:
        query = (
            select(EvaluationRecord.estimate["resource_states"])
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .where(ScenarioRecord.scan_id == scan.id, ScenarioRecord.is_baseline.is_(True))
            .order_by(EvaluationRecord.computed_at.desc())
            .limit(1)
        )
        found = (await self.ctx.db.execute(query)).scalar_one_or_none() or {}
        return {address: ResourceState(state) for address, state in found.items()}

    async def worth(self, scan: Scan) -> dict[str, Worth]:
        """Return what each resource of a scan costs and carries, as its baseline says."""
        query = (
            select(
                EvaluationRecord.estimate["line_items"],
                EvaluationRecord.load["result"]["division"],
            )
            .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
            .where(ScenarioRecord.scan_id == scan.id, ScenarioRecord.is_baseline.is_(True))
            .order_by(EvaluationRecord.computed_at.desc())
            .limit(1)
        )
        found = (await self.ctx.db.execute(query)).one_or_none()
        return _worth(*found) if found is not None else {}

    async def unknowns(self, scan_id: uuid.UUID) -> UnknownsView:
        """Return the scan's unknowns and warnings."""
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        stack = await self._stack(scan)
        unknowns = await asyncio.to_thread(review, stack, builtin_catalog())
        return UnknownsView(
            unknowns=unknowns,
            fillable_count=sum(1 for u in unknowns if u.fillable and u.read_by is not None),
            warnings=stack.warnings,
        )


def _worth(items: list[dict[str, Any]] | None, load: dict[str, Any] | None) -> dict[str, Worth]:
    """Return the monthly cost and the requests a second by address, from a stored evaluation."""
    monthly: dict[str, Decimal] = {}
    for item in items or []:
        if item.get("monthly_usd") is not None:
            address = item["address"]
            monthly[address] = monthly.get(address, Decimal(0)) + Decimal(str(item["monthly_usd"]))
    requests: dict[str, float] = {}
    if load is not None:
        for row in load["ops_per_s"]:
            for address, rate in zip(load["resources"], row, strict=True):
                requests[address] = requests.get(address, 0.0) + rate
    return {a: Worth(monthly.get(a), requests.get(a)) for a in monthly.keys() | requests.keys()}


def evaluation_body(result: Evaluated, unpriced: list[UnpricedNote]) -> dict[str, Any]:
    """Return the JSON parts shared by every evaluation response."""
    output = result.output
    return {
        "unpriced": unpriced,
        "evaluation_id": result.record.id if result.record is not None else None,
        "input_hash": result.input_hash,
        "cached": result.cached,
        "duration_ms": result.duration_ms,
        "estimate": output.estimate,
        "load": output.load,
        "sweep": output.sweep,
        "timeline": output.timeline,
        "access": output.access,
        "scaling": output.scaling,
        "notes": output.notes,
    }
