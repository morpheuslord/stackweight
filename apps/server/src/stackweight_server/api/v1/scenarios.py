"""Scenarios, evaluations, comparison and export."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, computed_field

from stackweight.access import PathCheck
from stackweight.estimate.model import Estimate
from stackweight.load.engine import LoadResult
from stackweight.load.sweep import Sweep
from stackweight.load.upsize import DEFAULT_TARGET, ClassSuggestion
from stackweight.timeline.result import Timeline
from stackweight.timeline.scales import Scales
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.scans import SSE_HEADERS, sse_body
from stackweight_server.api.v1.schemas import Name, StrictModel
from stackweight_server.db.models import EvaluationRecord, ScenarioRecord
from stackweight_server.evaluation.explain import UnpricedNote
from stackweight_server.evaluation.hidden import rule_titles
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.store import output_of
from stackweight_server.services.evaluation import (
    Comparison,
    EvaluationService,
    SweepStatus,
    evaluation_body,
)
from stackweight_server.services.scenarios import ScenarioService, parse_if_match, stored_spec

router = APIRouter(tags=["scenarios"])

PROGRESS_ID_PATTERN = r"^[A-Za-z0-9_-]{16,64}$"
"""A progress token: 16 to 64 letters, digits, ``-`` or ``_``, chosen by the caller."""


class ScenarioCreateIn(StrictModel):
    """A new scenario: empty, with the given content, or copied from another scenario."""

    name: Name
    spec: ScenarioSpec | None = None
    from_scenario_id: uuid.UUID | None = None


class ScenarioPatchIn(StrictModel):
    """Changes to a scenario. ``spec`` replaces the whole content when given."""

    name: Name | None = None
    spec: ScenarioSpec | None = None


class ClassSuggestionIn(StrictModel):
    """Which resource to resize, under which scenario, to what target."""

    address: str = Field(min_length=1, max_length=1024)
    scenario: ScenarioSpec = Field(default_factory=ScenarioSpec)
    """The scenario as the workspace holds it; empty for the baseline."""
    dimension: str | None = Field(default=None, max_length=100)
    """The dimension to relieve; the resource's busiest one when left out."""
    target: float = Field(default=DEFAULT_TARGET, ge=0.1, le=0.95)
    """The peak utilisation a suggested class must stay at or under."""


class ScenarioOut(BaseModel):
    """A scenario with its content and version."""

    id: uuid.UUID
    scan_id: uuid.UUID
    name: str
    is_baseline: bool
    version: int
    spec: ScenarioSpec
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, record: ScenarioRecord) -> ScenarioOut:
        """Build from a row."""
        return cls(
            id=record.id,
            scan_id=record.scan_id,
            name=record.name,
            is_baseline=record.is_baseline,
            version=record.version,
            spec=stored_spec(record),
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class EvaluationOut(BaseModel):
    """An evaluation result. ``evaluation_id`` is set when the result is stored."""

    evaluation_id: uuid.UUID | None
    input_hash: str
    cached: bool
    duration_ms: int
    estimate: Estimate
    load: LoadResult | None
    sweep: Sweep | None
    timeline: Timeline | None = None
    """The load over time, when the scenario or the load definition has a load profile."""
    access: list[PathCheck] = []
    """Whether the stack's rules allow each step the load takes, where a rule decides."""
    scaling: list[Scales] = []
    """Every part that can scale, with its bounds and what makes its count change."""
    notes: list[str]
    sweep_status: SweepStatus = "not_requested"
    unpriced: list[UnpricedNote] = []
    """Why each unpriced line item (or resource without items) has no price."""

    @computed_field  # type: ignore[prop-decorator]  # pydantic's own way to write one
    @property
    def rule_titles(self) -> dict[str, str]:
        """What each rule is called that added a cost the code does not name, by its id."""
        return rule_titles(item.rule_id for item in self.estimate.line_items)


class StoredEvaluationOut(BaseModel):
    """A stored evaluation, including the sweep once it is computed."""

    id: uuid.UUID
    scenario_id: uuid.UUID
    input_hash: str
    computed_at: datetime
    duration_ms: int
    estimate: Estimate
    load: LoadResult | None
    sweep: Sweep | None
    timeline: Timeline | None = None
    """The load over time, when the scenario or the load definition has a load profile."""
    access: list[PathCheck] = []
    """Whether the stack's rules allow each step the load takes, where a rule decides."""
    scaling: list[Scales] = []
    """Every part that can scale, with its bounds and what makes its count change."""
    notes: list[str]
    unpriced: list[UnpricedNote] = []
    """Why each unpriced line item (or resource without items) has no price."""

    @computed_field  # type: ignore[prop-decorator]  # pydantic's own way to write one
    @property
    def rule_titles(self) -> dict[str, str]:
        """What each rule is called that added a cost the code does not name, by its id."""
        return rule_titles(item.rule_id for item in self.estimate.line_items)

    @classmethod
    def of(cls, record: EvaluationRecord) -> StoredEvaluationOut:
        """Build from a row."""
        output = output_of(record)
        return cls(
            id=record.id,
            scenario_id=record.scenario_id,
            input_hash=record.input_hash,
            computed_at=record.computed_at,
            duration_ms=record.duration_ms,
            estimate=output.estimate,
            load=output.load,
            sweep=output.sweep,
            timeline=output.timeline,
            access=output.access,
            notes=output.notes,
        )


class ExportOut(BaseModel):
    """A scenario with its evaluation, for download."""

    scenario: ScenarioOut
    evaluation: EvaluationOut


def _etag(record: ScenarioRecord) -> dict[str, str]:
    return {"ETag": f'"{record.version}"'}


def _current(record: ScenarioRecord) -> dict[str, Any]:
    return ScenarioOut.of(record).model_dump(mode="json")


@router.get("/scans/{scan_id}/scenarios", summary="List scenarios")
async def list_scenarios(scan_id: uuid.UUID, ctx: Context) -> list[ScenarioOut]:
    """Return the scan's scenarios, the baseline first."""
    return [ScenarioOut.of(r) for r in await ScenarioService(ctx).list_for_scan(scan_id)]


@router.post("/scans/{scan_id}/scenarios", status_code=201, summary="Create a scenario")
async def create_scenario(
    scan_id: uuid.UUID, body: ScenarioCreateIn, response: Response, ctx: Context
) -> ScenarioOut:
    """Create a scenario on the scan."""
    record = await ScenarioService(ctx).create(scan_id, body.name, body.spec, body.from_scenario_id)
    response.headers.update(_etag(record))
    return ScenarioOut.of(record)


@router.get("/scenarios/{scenario_id}", summary="Get a scenario")
async def get_scenario(scenario_id: uuid.UUID, response: Response, ctx: Context) -> ScenarioOut:
    """Return a scenario. The ``ETag`` header holds its version for ``If-Match``."""
    record = await ScenarioService(ctx).get(scenario_id)
    response.headers.update(_etag(record))
    return ScenarioOut.of(record)


@router.patch(
    "/scenarios/{scenario_id}",
    summary="Change a scenario",
    responses={409: {"description": "The version moved on"}, 428: {"description": "No If-Match"}},
)
async def patch_scenario(
    scenario_id: uuid.UUID,
    body: ScenarioPatchIn,
    response: Response,
    ctx: Context,
    if_match: Annotated[str | None, Header(description='The version from ETag, as "3".')] = None,
) -> ScenarioOut:
    """Change a scenario when ``If-Match`` still names its version."""
    record = await ScenarioService(ctx).patch(
        scenario_id,
        parse_if_match(if_match),
        name=body.name,
        spec=body.spec,
        current=_current,
    )
    response.headers.update(_etag(record))
    return ScenarioOut.of(record)


@router.delete("/scenarios/{scenario_id}", status_code=204, summary="Delete a scenario")
async def delete_scenario(scenario_id: uuid.UUID, ctx: Context) -> Response:
    """Delete a scenario and its stored evaluations."""
    await ScenarioService(ctx).delete(scenario_id)
    return Response(status_code=204)


@router.post("/scenarios/{scenario_id}/evaluate", summary="Evaluate a saved scenario")
async def evaluate_saved(scenario_id: uuid.UUID, ctx: Context) -> EvaluationOut:
    """Evaluate and store the result; the sweep follows in the background when supported."""
    service = EvaluationService(ctx)
    result, sweep_status = await service.evaluate_saved(scenario_id)
    notes = await service.unpriced_notes(result.output.estimate)
    return EvaluationOut(**evaluation_body(result, notes), sweep_status=sweep_status)


@router.post("/scans/{scan_id}/evaluate", summary="Evaluate an unsaved scenario")
async def evaluate_inline(
    scan_id: uuid.UUID,
    body: ScenarioSpec,
    ctx: Context,
    request: Request,
    sweep: Annotated[
        bool, Query(description="Also compute the load sweep (cost and use at 20 scales).")
    ] = False,
    progress: Annotated[
        str | None,
        Query(
            pattern=PROGRESS_ID_PATTERN,
            description=(
                "A token you choose for this evaluation. Its progress is then published on "
                "/evaluation-progress/{token}/events, readable only by you."
            ),
        ),
    ] = None,
) -> EvaluationOut:
    """Evaluate the scenario in the body without storing it."""
    service = EvaluationService(ctx)
    result, sweep_status = await service.evaluate_inline(
        scan_id, body, sweep=sweep, progress_token=progress, gone=request.is_disconnected
    )
    notes = await service.unpriced_notes(result.output.estimate)
    return EvaluationOut(**evaluation_body(result, notes), sweep_status=sweep_status)


@router.get(
    "/evaluation-progress/{token}/events",
    summary="Stream an evaluation's progress",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def evaluation_progress(
    token: Annotated[str, Path(pattern=PROGRESS_ID_PATTERN)], ctx: Context
) -> StreamingResponse:
    """Server-sent events for an inline evaluation started with ``?progress=<token>``.

    The last event is sent first, then each new one: ``queued``, ``evaluating`` with the
    engine's step, counts, fraction and time left, and finally ``done`` or ``failed``.
    """
    stream = await EvaluationService(ctx).progress_events(token)
    return StreamingResponse(sse_body(stream), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post(
    "/scans/{scan_id}/class-suggestion",
    summary="Suggest a bigger instance class",
    responses={409: {"description": "The scenario or address does not fit the scan"}},
)
async def class_suggestion(
    scan_id: uuid.UUID, body: ClassSuggestionIn, ctx: Context
) -> ClassSuggestion:
    """Compare bigger classes for one resource and suggest the cheapest under the target.

    Capacity comes from the benchmarks and published sizes, cost from the active prices.
    Classes without a known capacity are listed without a utilisation, and classes without
    a price have no cost; neither is guessed. Nothing is stored.
    """
    return await EvaluationService(ctx).suggest_class(
        scan_id, body.scenario, body.address, dimension=body.dimension, target=body.target
    )


@router.get("/evaluations/{evaluation_id}", summary="Get a stored evaluation")
async def get_evaluation(evaluation_id: uuid.UUID, ctx: Context) -> StoredEvaluationOut:
    """Return a stored evaluation, including the sweep once computed."""
    service = EvaluationService(ctx)
    record = await service.get(evaluation_id)
    out = StoredEvaluationOut.of(record)
    return out.model_copy(update={"unpriced": await service.unpriced_notes(out.estimate)})


@router.get("/scenarios/{scenario_id}/compare", summary="Compare two scenarios")
async def compare(
    scenario_id: uuid.UUID,
    ctx: Context,
    other: Annotated[uuid.UUID, Query(alias="with", description="The scenario to compare with.")],
) -> Comparison:
    """Return the cost and state differences from this scenario to the other one."""
    return await EvaluationService(ctx).compare(scenario_id, other)


@router.get(
    "/scenarios/{scenario_id}/export",
    summary="Export a scenario's estimate",
    response_model=ExportOut,
    responses={200: {"content": {"text/csv": {}}}},
)
async def export(
    scenario_id: uuid.UUID,
    ctx: Context,
    format: Annotated[Literal["json", "csv"], Query()] = "json",
) -> Response | ExportOut:
    """Return the line items as CSV, or the scenario and its evaluation as JSON."""
    service = EvaluationService(ctx)
    record, result, text = await service.export(scenario_id, format)
    if text is not None:
        filename = f"scenario-{record.id}.csv"
        return Response(
            content=text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    notes = await service.unpriced_notes(result.output.estimate)
    return ExportOut(
        scenario=ScenarioOut.of(record), evaluation=EvaluationOut(**evaluation_body(result, notes))
    )
