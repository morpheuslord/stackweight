"""Scans: zip uploads, agent submissions, progress events and scan rows."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.projects import TopBottleneckOut
from stackweight_server.db.models import Scan
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.repositories.summaries import ScanFigures
from stackweight_server.services.evaluation import EvaluationService, GraphView, UnknownsView
from stackweight_server.services.scans import ScanService

router = APIRouter(tags=["scans"])

SSE_HEADERS: Final = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
_UPLOAD_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/zip": {"schema": {"type": "string", "format": "binary"}},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            },
        },
    }
}
_AGENT_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "description": "A ParsedStack document as gzip-compressed JSON.",
        "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}}},
    }
}


class ScanSummaryOut(BaseModel):
    """Figures from the scan's latest baseline evaluation. Money is decimal text in USD."""

    evaluated_at: datetime
    monthly_usd: Decimal | None
    """The priced part of the monthly total; read it with ``unpriced``."""
    coverage_score: float | None
    top_bottleneck: TopBottleneckOut | None
    """The first bottleneck, with its peak utilisation and saturation scale."""
    unpriced: int = 0
    """Resources left unpriced, so the total is partial (some priced) or unknown (none)."""

    @classmethod
    def of(cls, row: ScanFigures | None) -> ScanSummaryOut | None:
        """Build from the figures the database extracted, or ``None`` without them."""
        if row is None:
            return None

        def number(text: str | None) -> float | None:
            return float(text) if text is not None else None

        top = None
        if row.top_address is not None:
            top = TopBottleneckOut(
                address=row.top_address,
                dimension=row.top_dimension,
                util_peak=number(row.top_util_peak),
                saturation_scale=number(row.top_saturation_scale),
            )
        return cls(
            evaluated_at=row.evaluated_at,
            monthly_usd=Decimal(row.monthly_usd) if row.monthly_usd is not None else None,
            coverage_score=number(row.coverage_score),
            top_bottleneck=top,
            unpriced=int(row.unpriced) if row.unpriced is not None else 0,
        )


class ScanOut(BaseModel):
    """A scan as the API shows it."""

    id: uuid.UUID
    project_id: uuid.UUID
    source: ScanSource
    status: ScanStatus
    error: str | None
    tool_version: str | None
    schema_version: str | None
    stack_kind: str | None
    stats: dict[str, int]
    created_at: datetime
    created_by_user_id: uuid.UUID | None
    created_by_agent_key_id: uuid.UUID | None
    summary: ScanSummaryOut | None = None
    """The latest baseline evaluation's figures; set in the scan list once evaluated."""

    @classmethod
    def of(cls, scan: Scan, figures: ScanFigures | None = None) -> ScanOut:
        """Build from a row and, in the list, the scan's latest baseline figures."""
        return cls(
            id=scan.id,
            project_id=scan.project_id,
            source=scan.source,
            status=scan.status,
            error=scan.error,
            tool_version=scan.tool_version,
            schema_version=scan.schema_version,
            stack_kind=scan.stack_kind,
            stats={k: v for k, v in (scan.stats or {}).items() if isinstance(v, int)},
            created_at=scan.created_at,
            created_by_user_id=scan.created_by_user_id,
            created_by_agent_key_id=scan.created_by_agent_key_id,
            summary=ScanSummaryOut.of(figures),
        )


@router.post(
    "/projects/{project_id}/scans/upload",
    status_code=202,
    summary="Upload a zip archive",
    openapi_extra=_UPLOAD_BODY,
    responses={413: {"description": "The archive is too large"}, 415: {"description": "Not a zip"}},
)
async def upload(project_id: uuid.UUID, request: Request, ctx: Context) -> ScanOut:
    """Store the archive and queue its parse. Follow progress on ``/scans/{id}/events``."""
    scan = await ScanService(ctx).upload(
        project_id,
        request.stream(),
        request.headers.get("content-type", ""),
        request.headers.get("content-length"),
    )
    return ScanOut.of(scan)


@router.post(
    "/projects/{project_id}/scans/agent",
    status_code=202,
    summary="Submit a parsed stack from the agent",
    openapi_extra=_AGENT_BODY,
    responses={
        413: {"description": "The payload is too large"},
        429: {"description": "Too many submissions"},
    },
)
async def submit(project_id: uuid.UUID, request: Request, ctx: Context) -> ScanOut:
    """Accept a gzip ``ParsedStack`` from an agent key of this project."""
    scan = await ScanService(ctx).submit(
        project_id, request.stream(), request.headers.get("content-length")
    )
    return ScanOut.of(scan)


@router.get("/projects/{project_id}/scans", summary="List scans")
async def list_scans(project_id: uuid.UUID, ctx: Context) -> list[ScanOut]:
    """Return the project's scans, newest first, with each one's latest baseline figures.

    The whole list takes a fixed number of queries, however many scans it holds.
    """
    rows = await ScanService(ctx).list_with_figures(project_id)
    return [ScanOut.of(s, f) for s, f in rows]


@router.get("/scans/{scan_id}", summary="Get a scan")
async def get_scan(scan_id: uuid.UUID, ctx: Context) -> ScanOut:
    """Return one scan with its status and counts."""
    return ScanOut.of(await ScanService(ctx).get(scan_id))


@router.delete("/scans/{scan_id}", status_code=204, summary="Delete a scan")
async def delete_scan(scan_id: uuid.UUID, ctx: Context) -> Response:
    """Delete a scan with its stack, scenarios and evaluations."""
    await ScanService(ctx).delete(scan_id)
    return Response(status_code=204)


def sse_body(source: AsyncIterator[ScanEvent]) -> AsyncIterator[bytes]:
    """Return progress events as server-sent event bytes, named by stage."""

    async def stream() -> AsyncIterator[bytes]:
        async for event in source:
            yield f"event: {event.stage}\ndata: {event.model_dump_json()}\n\n".encode()

    return stream()


@router.get(
    "/scans/{scan_id}/events",
    summary="Stream scan progress",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def events(scan_id: uuid.UUID, ctx: Context) -> StreamingResponse:
    """Server-sent events: the last stored event first, then each new one until done."""
    stream = await ScanService(ctx).events(scan_id)
    return StreamingResponse(sse_body(stream), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/scans/{scan_id}/graph", summary="Get the diagram view")
async def graph(scan_id: uuid.UUID, ctx: Context) -> GraphView:
    """Return resources with states and security groups, edges, groups and hulls."""
    return await EvaluationService(ctx).graph(scan_id)


@router.get("/scans/{scan_id}/unknowns", summary="List unknown values")
async def unknowns(scan_id: uuid.UUID, ctx: Context) -> UnknownsView:
    """Return the values the parser could not resolve, and its warnings."""
    return await EvaluationService(ctx).unknowns(scan_id)
