"""Scans: zip uploads, agent submissions, progress events and scan rows."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from stackweight.access import AccessMap
from stackweight.models.parsed_stack import Deployment, Environment, Framework
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.projects import TopBottleneckOut
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.db.models import Scan
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.history.extras import ScanExtras, scan_extras
from stackweight_server.history.views import AuthorOut, ScanCounts
from stackweight_server.ingest.sources import EDITABLE_FILE_BYTES, MAX_PATH_CHARS
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.repositories.summaries import ScanFigures
from stackweight_server.services.evaluation import EvaluationService, GraphView, UnknownsView
from stackweight_server.services.pushes import PushTarget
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
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "branch": {"type": "string"},
                        "message": {"type": "string"},
                        "parent": {"type": "string"},
                        "new_history": {"type": "boolean"},
                        "environment": {"type": "string"},
                    },
                }
            },
        },
    }
}
_ZIP_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
    }
}
_AGENT_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "description": (
            "Gzip-compressed JSON: a ParsedStack document, or a push in bundle format 2: "
            "`format` (2), `stack` (the assembled ParsedStack), and optionally `branch`, "
            "`parent` (a short id), `new_history`, `message`, `load_yaml` and `files` "
            "(path to text, only when the project accepts code from the agent)."
        ),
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
    number: int
    """The scan's number within its project, from 1; kept when other scans are deleted."""
    name: str | None
    """The display name given to the scan, or ``None``."""
    display_name: str
    """The name, or ``Scan #<number>`` without one."""
    parent_scan_id: uuid.UUID | None
    """The scan whose files were edited to make this one, while it still exists."""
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
    web_url: str | None = None
    """The scan's page in the web app; set when one scan is returned, not in the list."""
    short_id: str | None
    """The first 7 digits of a hash of what the scan holds; null until it is read."""
    environment: str | None = None
    """The environment its code was read for, such as ``prod``; null when nobody picked one."""
    message: str | None
    """What changed, in the words of who made it."""
    branch: str | None
    """The branch it was made on; null once that branch is deleted."""
    parents: list[uuid.UUID]
    """The scan before it, and for a merge the scan merged in; empty for a first scan."""
    tags: list[str]
    """Its names, without ``live``."""
    live: bool
    """Whether it is marked as the one running for real."""
    author: AuthorOut | None
    """Who made it; null when that person or key is gone."""
    deployments: list[Deployment]
    """The parts of the system it holds, the base first; empty until it is read."""
    base_framework: Framework | None
    total_usd: Decimal | None
    """The monthly total as it was worked out for this scan; null until then."""
    unpriced: int = 0
    """Resources without a price in ``total_usd``; it is partial when there are some."""
    holds_users: float | None
    """Users it can hold before the first limit is reached; null without a load definition."""
    needs_users: float | None = None
    """Users its load definition asked for; compare ``holds_users`` with this."""
    counts: ScanCounts

    @classmethod
    def of(
        cls,
        scan: Scan,
        figures: ScanFigures | None = None,
        web_url: str | None = None,
        extras: ScanExtras | None = None,
    ) -> ScanOut:
        """Build from a row, what other rows say of it and, in the list, its latest figures."""
        extras = extras or ScanExtras()
        deployments = extras.deployments(scan)
        return cls(
            id=scan.id,
            project_id=scan.project_id,
            number=scan.number,
            name=scan.name,
            display_name=scan.display_name,
            parent_scan_id=scan.parent_scan_id,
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
            web_url=web_url,
            short_id=scan.short_id,
            environment=scan.environment,
            message=scan.message or scan.name,
            branch=extras.branch,
            parents=extras.parents,
            tags=extras.tags,
            live=extras.live,
            author=extras.author,
            deployments=deployments,
            base_framework=deployments[0].framework if deployments else None,
            total_usd=scan.total_usd,
            unpriced=extras.unpriced,
            holds_users=scan.holds_users,
            needs_users=scan.needs_users,
            counts=extras.counts(scan),
        )


ScanName = Annotated[str | None, Field(max_length=200)]
SourcePath = Annotated[str, Field(min_length=1, max_length=MAX_PATH_CHARS)]


class ScanUpdateIn(StrictModel):
    """A scan's new display name; ``null`` or blank goes back to ``Scan #<number>``."""

    name: ScanName


class SourceFileOut(BaseModel):
    """One source file of a scan, as the parser reads it."""

    path: str
    """Path inside the archive, with ``/`` separators."""
    size: int
    """Size in bytes."""
    editable: bool
    """Small enough and UTF-8 text, so it can be shown and edited."""


class ScanFilesOut(BaseModel):
    """A scan's source files, or why there are none."""

    scan_id: uuid.UUID
    available: bool
    """Whether the files can be read and edited."""
    unavailable_reason: Literal["agent", "not_kept"] | None
    """``agent``: the agent sent only the parsed result, never file contents; re-scan with
    the agent instead. ``not_kept``: the project does not keep uploaded files, or no longer
    has this scan's archive."""
    keeps_uploads: bool
    """Whether the project keeps uploaded files, so new uploads can be edited."""
    editable_limit_bytes: int
    """Largest file shown and edited as text."""
    files: list[SourceFileOut]


class SourceFileContentOut(BaseModel):
    """The text of one source file."""

    path: str
    content: str


class SourceFileIn(StrictModel):
    """A file's new text. A path the scan does not have adds the file."""

    path: SourcePath
    content: Annotated[str, Field(max_length=EDITABLE_FILE_BYTES)]


class ScanRevisionIn(StrictModel):
    """Edits that make a new scan from an uploaded scan's files."""

    changes: Annotated[list[SourceFileIn], Field(max_length=1000)] = Field(default_factory=list)
    """Files to change or add."""
    deleted: Annotated[list[SourcePath], Field(max_length=1000)] = Field(default_factory=list)
    """Paths of files to leave out."""
    name: ScanName = None
    """A display name for the new scan; ``Scan #<number>`` without one."""
    environment: Annotated[str | None, Field(max_length=100)] = None
    """The environment to read the files for; the scan's own when left out, none when empty."""


class FoundEnvironmentOut(BaseModel):
    """An environment the code of an upload can be read for."""

    name: str
    files: list[str]
    """The files behind it."""


class ScanEnvironmentsOut(BaseModel):
    """The environments the code of a scan has values for."""

    environment: str | None
    """The one it was read for; null when nobody picked one."""
    environments: list[Environment]
    """Each of them for each deployment, with what the unused ones change about its size."""


async def _shown(service: ScanService, scan: Scan) -> ScanOut:
    """Return one scan with its web address and what other rows say about it."""
    extras = await scan_extras(service.ctx.db, [scan])
    return ScanOut.of(scan, web_url=await service.web_url(scan), extras=extras[scan.id])


@router.post(
    "/projects/{project_id}/scans/upload",
    status_code=202,
    summary="Upload a zip archive",
    openapi_extra=_UPLOAD_BODY,
    responses={
        409: {"description": "``parent`` is not the branch's newest scan (``not_latest``)"},
        413: {"description": "The archive is too large"},
        415: {"description": "Not a zip"},
    },
)
async def upload(
    project_id: uuid.UUID,
    request: Request,
    ctx: Context,
    branch: Annotated[
        str | None, Query(max_length=100, description="The branch it goes on; ``main`` if unset.")
    ] = None,
    message: Annotated[str | None, Query(max_length=500, description="What changed.")] = None,
    parent: Annotated[
        str | None,
        Query(
            max_length=200, description="The scan it follows; refused when it is not the newest."
        ),
    ] = None,
    new_history: Annotated[
        bool, Query(description="Start a history of its own on a new ``branch``.")
    ] = False,
    environment: Annotated[
        str | None,
        Query(max_length=100, description="The environment to read the code for, such as prod."),
    ] = None,
) -> ScanOut:
    """Store the archive and queue its parse. Follow progress on ``/scans/{id}/events``.

    Once read, it is the next scan on its branch. ``environment`` picks the value files, overlay
    or parameters of one environment in every framework of the archive; the scan fails when it has
    none of that name. All of these can also be fields of the form.
    """
    service = ScanService(ctx)
    scan = await service.upload(
        project_id,
        request.stream(),
        request.headers.get("content-type", ""),
        request.headers.get("content-length"),
        PushTarget(branch, message, parent, new_history, environment),
    )
    return await _shown(service, scan)


@router.post(
    "/projects/{project_id}/scans/environments",
    summary="List the environments of a zip archive",
    openapi_extra=_ZIP_BODY,
    responses={
        413: {"description": "The archive is too large"},
        415: {"description": "Not a zip"},
        422: {"description": "The archive cannot be read"},
    },
)
async def upload_environments(
    project_id: uuid.UUID, request: Request, ctx: Context
) -> list[FoundEnvironmentOut]:
    """Return the environments the archive has values for, production first (``scan.create``).

    Nothing is stored. Send the archive to ``/scans/upload`` with one of the names to read it for
    that environment.
    """
    found = await ScanService(ctx).environments_of_upload(
        project_id,
        request.stream(),
        request.headers.get("content-type", ""),
        request.headers.get("content-length"),
    )
    return [FoundEnvironmentOut(name=f.name, files=f.files) for f in found]


@router.post(
    "/projects/{project_id}/scans/agent",
    status_code=202,
    summary="Submit a parsed stack from the agent",
    openapi_extra=_AGENT_BODY,
    responses={
        409: {
            "description": (
                "``parent`` is not the branch's newest scan (code ``not_latest``, with ``head``)"
            )
        },
        413: {"description": "The payload is too large"},
        429: {"description": "Too many submissions"},
    },
)
async def submit(project_id: uuid.UUID, request: Request, ctx: Context) -> ScanOut:
    """Accept a push from an agent key: every deployment of the system as one scan, or nothing.

    Sending the same push again returns the scan it made the first time.

    ``web_url`` in the answer is the scan's page in the web app, for people to open.
    """
    service = ScanService(ctx)
    scan = await service.submit(project_id, request.stream(), request.headers.get("content-length"))
    return await _shown(service, scan)


@router.get("/projects/{project_id}/scans", summary="List scans")
async def list_scans(project_id: uuid.UUID, ctx: Context) -> list[ScanOut]:
    """Return the project's scans, newest first, with each one's latest baseline figures.

    The whole list takes a fixed number of queries, however many scans it holds.
    """
    rows = await ScanService(ctx).list_with_figures(project_id)
    extras = await scan_extras(ctx.db, [s for s, _ in rows])
    return [ScanOut.of(s, f, extras=extras[s.id]) for s, f in rows]


@router.get("/scans/{scan_id}", summary="Get a scan")
async def get_scan(scan_id: uuid.UUID, ctx: Context) -> ScanOut:
    """Return one scan with its status and counts."""
    service = ScanService(ctx)
    scan = await service.get(scan_id)
    return await _shown(service, scan)


@router.get("/scans/{scan_id}/environments", summary="List a scan's environments")
async def scan_environments(scan_id: uuid.UUID, ctx: Context) -> ScanEnvironmentsOut:
    """Return which environments the scan's code has values for, and which one is in use.

    For one that is not in use, ``sets`` lists the counts and scaling settings its values change.
    No other value of a file is ever shown.
    """
    scan = await ScanService(ctx).get(scan_id)
    return ScanEnvironmentsOut(
        environment=scan.environment, environments=ScanExtras.environments(scan)
    )


@router.patch("/scans/{scan_id}", summary="Rename a scan")
async def rename_scan(scan_id: uuid.UUID, body: ScanUpdateIn, ctx: Context) -> ScanOut:
    """Set the scan's display name (``scan.update``). The change is audited."""
    service = ScanService(ctx)
    scan = await service.rename(scan_id, body.name)
    return await _shown(service, scan)


@router.delete("/scans/{scan_id}", status_code=204, summary="Delete a scan")
async def delete_scan(scan_id: uuid.UUID, ctx: Context) -> Response:
    """Delete a scan with its stack, scenarios, evaluations and kept upload.

    Needs ``scan.delete``, or being the user who uploaded the scan while still holding
    ``scan.create``. Scans edited from this one are kept. The change is audited.
    """
    await ScanService(ctx).delete(scan_id)
    return Response(status_code=204)


@router.get("/scans/{scan_id}/files", summary="List a scan's source files")
async def list_files(scan_id: uuid.UUID, ctx: Context) -> ScanFilesOut:
    """Return the files of an uploaded scan the parser reads (``scan.create``).

    Files come from the scan's kept archive, read with the same safe extractor as the
    parser. A scan from the agent has none: the agent never sends file contents.
    """
    service = ScanService(ctx)
    found = await service.sources(scan_id)
    return ScanFilesOut(
        scan_id=found.scan.id,
        available=found.unavailable is None,
        unavailable_reason=found.unavailable,
        keeps_uploads=await service.keeps_uploads(found.scan.project_id),
        editable_limit_bytes=EDITABLE_FILE_BYTES,
        files=[SourceFileOut(path=f.path, size=f.size, editable=f.editable) for f in found.files],
    )


@router.get(
    "/scans/{scan_id}/files/content",
    summary="Read a scan's source file",
    responses={404: {"description": "No such file"}, 422: {"description": "Not editable"}},
)
async def file_content(
    scan_id: uuid.UUID,
    ctx: Context,
    path: Annotated[str, Query(min_length=1, max_length=MAX_PATH_CHARS)],
) -> SourceFileContentOut:
    """Return one editable source file of an uploaded scan as text (``scan.create``)."""
    return SourceFileContentOut(
        path=path, content=await ScanService(ctx).source_file(scan_id, path)
    )


@router.post(
    "/scans/{scan_id}/revisions",
    status_code=202,
    summary="Save edited files as a new scan",
    responses={
        409: {"description": "The scan's files are not kept, or it came from the agent"},
        413: {"description": "The edited archive is too large"},
    },
)
async def revise(scan_id: uuid.UUID, body: ScanRevisionIn, ctx: Context) -> ScanOut:
    """Make a new scan from this scan's files with the edits applied (``scan.create``).

    The new scan records this one as its parent and is parsed and evaluated through the
    normal upload pipeline, so both results stay and can be compared. Follow progress on
    ``/scans/{id}/events``.
    """
    service = ScanService(ctx)
    scan = await service.revise(
        scan_id,
        {c.path: c.content for c in body.changes},
        body.deleted,
        body.name,
        body.environment,
    )
    return await _shown(service, scan)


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
async def graph(
    scan_id: uuid.UUID,
    ctx: Context,
    definition_set_version_id: Annotated[uuid.UUID | None, Query()] = None,
) -> GraphView:
    """Return resources with states and security groups, edges, groups and hulls.

    Services that the load definitions name are drawn too: those of
    ``definition_set_version_id``, or of the project's definitions without it.
    """
    return await EvaluationService(ctx).graph(scan_id, definition_set_version_id)


@router.get("/scans/{scan_id}/access", summary="Get the access map")
async def access(
    scan_id: uuid.UUID,
    ctx: Context,
    definition_set_version_id: Annotated[uuid.UUID | None, Query()] = None,
) -> AccessMap:
    """Return who can reach each resource, what each role may do and what is worth a look."""
    return await EvaluationService(ctx).access(scan_id, definition_set_version_id)


@router.get("/scans/{scan_id}/unknowns", summary="List unknown values")
async def unknowns(scan_id: uuid.UUID, ctx: Context) -> UnknownsView:
    """Return the values the parser could not resolve, and its warnings."""
    return await EvaluationService(ctx).unknowns(scan_id)
