"""The history of a project: its scans in order, what changed between two, one resource's life."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from stackweight.history.model import Change
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.scans import SSE_HEADERS, ScanOut, sse_body
from stackweight_server.db.models import Branch
from stackweight_server.db.models.enums import BranchState
from stackweight_server.history.views import (
    ChangeCode,
    ChangeDiagram,
    ComparisonState,
    EventKind,
    FlowOut,
    ResourceVersionOut,
)
from stackweight_server.services.changes import ChangeService, PendingChange
from stackweight_server.services.flow import FlowService
from stackweight_server.services.history import (
    BranchView,
    ChartData,
    EventEntry,
    HistoryPage,
    HistoryService,
    ScanEntry,
    TagView,
)

router = APIRouter(tags=["history"])

Ref = Annotated[
    str,
    Query(
        min_length=1,
        max_length=200,
        description="A scan's id, number or short id, a branch (its newest scan) or a tag.",
    ),
]
_NOT_FOUND_REF: Final[dict[int | str, dict[str, Any]]] = {
    404: {"description": "The project or a scan does not exist"},
}


class BranchOut(BaseModel):
    """A named line of scans. Differences are against ``main``."""

    id: uuid.UUID
    name: str
    head: ScanOut | None
    """Its newest scan; null while it has none."""
    from_scan_id: uuid.UUID | None
    """The scan it was started from; null for ``main``."""
    from_number: int | None
    scans: int
    """Scans made on it."""
    ahead: int
    """Scans it has that ``main`` does not."""
    behind: int
    """Scans ``main`` has that it does not."""
    delta_usd: Decimal | None
    """Its newest total minus that of ``main``; null for ``main`` or without a total."""
    holds_users: float | None
    state: BranchState
    merged_into: uuid.UUID | None
    """The merge that took it in."""
    merged_into_number: int | None
    protected: bool
    """Only maintainers may rename it, and it cannot be closed or deleted."""
    created_at: datetime

    @classmethod
    def of(cls, view: BranchView) -> BranchOut:
        """Build from a branch and what was counted for it."""
        branch: Branch = view.branch
        return cls(
            id=branch.id,
            name=branch.name,
            head=ScanOut.of(view.head, extras=view.head_extras) if view.head else None,
            from_scan_id=branch.from_scan_id,
            from_number=view.from_number,
            scans=view.scans,
            ahead=view.ahead,
            behind=view.behind,
            delta_usd=view.delta_usd,
            holds_users=view.head.holds_users if view.head else None,
            state=branch.state,
            merged_into=branch.merged_scan_id,
            merged_into_number=view.merged_number,
            protected=branch.protected,
            created_at=branch.created_at,
        )


class HistoryScanRow(BaseModel):
    """A scan in the history, against the scan before it."""

    kind: Literal["scan"] = "scan"
    scan: ScanOut
    delta_usd: Decimal | None
    """What it did to the month; null for a first scan and until both totals are known."""
    headline: str
    """The largest causes in one line, such as ``db primary smaller -$71``. Empty until worked
    out."""
    total_usd: Decimal | None
    comparison: ComparisonState
    """``working`` while the headline is being worked out; ``none`` for a first scan."""

    @classmethod
    def of(cls, entry: ScanEntry) -> HistoryScanRow:
        """Build from a scan and its comparison."""
        return cls(
            scan=ScanOut.of(entry.scan, extras=entry.extras),
            delta_usd=entry.delta_usd,
            headline=entry.headline,
            total_usd=entry.scan.total_usd,
            comparison=entry.state,
        )


class HistoryEventRow(BaseModel):
    """Something between two scans that moved the price while no code changed."""

    kind: EventKind
    """``load``: a load version. ``prices``: a price pull. ``update``: a new Stackweight.
    ``settings``: a change to the deployment settings."""
    id: uuid.UUID
    at: datetime
    title: str
    detail: str
    by: str
    """A name, ``schedule`` for a price pull or ``update`` for a new Stackweight."""
    delta_usd: Decimal
    holds_before: float | None
    holds_after: float | None
    scan_id: uuid.UUID
    """The newest scan at the time, whose total moved."""
    branch: str | None

    @classmethod
    def of(cls, entry: EventEntry) -> HistoryEventRow:
        """Build from an event row."""
        event = entry.event
        return cls(
            kind=event.kind.value,
            id=event.id,
            at=event.at,
            title=event.title,
            detail=event.detail,
            by=entry.by,
            delta_usd=event.after_usd - event.before_usd,
            holds_before=event.holds_before,
            holds_after=event.holds_after,
            scan_id=event.scan_id,
            branch=entry.branch,
        )


class HistoryOut(BaseModel):
    """One page of the history, newest first."""

    branches: list[BranchOut]
    rows: list[HistoryScanRow | HistoryEventRow]
    next: str | None
    """Pass it as ``cursor`` for the next page; null at the end."""

    @classmethod
    def of(cls, page: HistoryPage) -> HistoryOut:
        """Build from a page."""
        return cls(
            branches=[BranchOut.of(b) for b in page.branches],
            rows=[
                HistoryScanRow.of(e) if isinstance(e, ScanEntry) else HistoryEventRow.of(e)
                for e in page.entries
            ],
            next=page.next,
        )


class HistoryPointOut(BaseModel):
    """One point of the history chart."""

    ref: str
    """The scan's or event's id."""
    number: int | None
    """The scan's number; null for an event."""
    kind: Literal["scan", "load", "prices", "update", "settings"]
    at: datetime
    branch: str | None
    parents: list[uuid.UUID]
    value: float | None
    """US dollars a month, or users held; null when it is not known."""


class HistoryChartOut(BaseModel):
    """Price or users held, scan by scan, the oldest first."""

    metric: Literal["price", "load"]
    points: list[HistoryPointOut]
    needs: float | None
    """Users the load definition asks for; only with ``metric=load``."""

    @classmethod
    def of(cls, data: ChartData) -> HistoryChartOut:
        """Build from the points."""
        return cls(
            metric=data.metric,
            points=[HistoryPointOut.model_validate(p, from_attributes=True) for p in data.points],
            needs=data.needs,
        )


class ChangePendingOut(BaseModel):
    """The comparison is being worked out; ask again, or follow its events."""

    job: str
    """Follow ``/projects/{id}/changes/{job}/events``."""
    progress: float
    """0 to 1."""


class TagOut(BaseModel):
    """A name for one scan. ``live`` marks the one running for real."""

    name: str
    scan_id: uuid.UUID
    number: int
    created_at: datetime

    @classmethod
    def of(cls, view: TagView) -> TagOut:
        """Build from a tag and its scan's number."""
        return cls(
            name=view.tag.name,
            scan_id=view.tag.scan_id,
            number=view.number,
            created_at=view.tag.created_at,
        )


@router.get("/projects/{project_id}/history", summary="Get the scan history")
async def history(
    project_id: uuid.UUID,
    ctx: Context,
    branch: Annotated[
        str | None, Query(max_length=100, description="Only scans this branch holds.")
    ] = None,
    events: Annotated[
        bool, Query(description="Include load versions, price pulls and updates.")
    ] = True,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> HistoryOut:
    """Return scans and what happened between them, newest first, a page at a time.

    Each scan carries the monthly total as it was worked out for it, the difference to the
    scan before and the largest causes. A page takes a fixed number of queries.
    """
    page = await HistoryService(ctx).page(
        project_id, branch=branch, events=events, cursor=cursor, limit=limit
    )
    return HistoryOut.of(page)


@router.get("/projects/{project_id}/history/chart", summary="Get price or load, scan by scan")
async def history_chart(
    project_id: uuid.UUID,
    ctx: Context,
    metric: Annotated[Literal["price", "load"], Query()] = "price",
) -> HistoryChartOut:
    """Return a point per scan and event, the oldest first; the newest 1,000 of them."""
    return HistoryChartOut.of(await HistoryService(ctx).chart(project_id, metric))


@router.get(
    "/projects/{project_id}/changes",
    summary="Compare two versions",
    responses={
        202: {"model": ChangePendingOut, "description": "Being worked out; ask again"},
        304: {"description": "``If-None-Match`` names this comparison"},
        409: {"description": "A version has no estimate yet, or could not be compared"},
        429: {"description": "Too many comparisons asked for"},
        **_NOT_FOUND_REF,
    },
)
async def changes(
    project_id: uuid.UUID,
    response: Response,
    ctx: Context,
    before: Annotated[str, Query(alias="from", min_length=1, max_length=200)],
    after: Annotated[str, Query(alias="to", min_length=1, max_length=200)],
    same_inputs: Annotated[
        bool, Query(description="Use today's prices and load for both, so only code is left.")
    ] = False,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Change:
    """Return every cause of the difference between two versions, in dollars and in load.

    ``from`` and ``to`` are a scan's id, number or short id, a branch (its newest scan) or a
    tag. The steps add up to the difference exactly. A comparison nobody asked for before is
    worked out by a worker: the answer is then 202 with the job to follow. Results are kept.
    """
    found = await ChangeService(ctx).change(project_id, before, after, same_inputs=same_inputs)
    if isinstance(found, PendingChange):
        return _pending(found)  # type: ignore[return-value]
    etag = f'"{found.key}"'
    if if_none_match is not None and etag in {t.strip() for t in if_none_match.split(",")}:
        return Response(status_code=304, headers={"ETag": etag})  # type: ignore[return-value]
    response.headers["ETag"] = etag
    return found.change


def _pending(found: PendingChange) -> Response:
    body = ChangePendingOut(job=found.key, progress=found.progress).model_dump_json()
    return Response(
        body, status_code=202, media_type="application/json", headers={"Retry-After": "1"}
    )


@router.get(
    "/projects/{project_id}/changes/code",
    summary="Compare the code of two versions",
    responses=_NOT_FOUND_REF,
)
async def changes_code(
    project_id: uuid.UUID,
    ctx: Context,
    before: Annotated[str, Query(alias="from", min_length=1, max_length=200)],
    after: Annotated[str, Query(alias="to", min_length=1, max_length=200)],
) -> ChangeCode:
    """Return the changed lines, with what each edit costs once the comparison is worked out.

    ``source`` is ``files`` when both versions kept their files. Reading those needs
    ``scan.create``, as they can hold values the results do not show; otherwise, and without
    kept files, the lines are rebuilt from the settings that were read.
    """
    return await ChangeService(ctx).code(project_id, before, after)


@router.get(
    "/projects/{project_id}/changes/diagram",
    summary="Draw two versions on one diagram",
    responses=_NOT_FOUND_REF,
)
async def changes_diagram(
    project_id: uuid.UUID,
    ctx: Context,
    before: Annotated[str, Query(alias="from", min_length=1, max_length=200)],
    after: Annotated[str, Query(alias="to", min_length=1, max_length=200)],
) -> ChangeDiagram:
    """Return the resources and links of both versions, each marked with what happened to it."""
    return await ChangeService(ctx).diagram(project_id, before, after)


@router.get(
    "/projects/{project_id}/changes/{job}/events",
    summary="Follow a comparison",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def changes_events(project_id: uuid.UUID, job: str, ctx: Context) -> StreamingResponse:
    """Server-sent events: the last one first, then each new one until ``done`` or ``failed``."""
    stream = await ChangeService(ctx).events(project_id, job)
    return StreamingResponse(sse_body(stream), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get(
    "/projects/{project_id}/resources/history",
    summary="Get the life of one resource",
    responses=_NOT_FOUND_REF,
)
async def resource_history(
    project_id: uuid.UUID,
    ctx: Context,
    address: Annotated[str, Query(min_length=1, max_length=1000)],
    branch: Annotated[str, Query(min_length=1, max_length=100)] = "main",
) -> list[ResourceVersionOut]:
    """Return what each scan of a branch did to one resource, the oldest first.

    The newest 200 scans are read. Versions in which nothing about it changed are listed with
    the status ``same``.
    """
    return await HistoryService(ctx).resource_history(project_id, address, branch)


@router.get("/projects/{project_id}/branches", summary="List branches")
async def list_branches(project_id: uuid.UUID, ctx: Context) -> list[BranchOut]:
    """Return every branch, ``main`` first, then open ones, the newest first."""
    return [BranchOut.of(b) for b in await HistoryService(ctx).branches(project_id)]


@router.get("/projects/{project_id}/tags", summary="List tags")
async def list_tags(project_id: uuid.UUID, ctx: Context) -> list[TagOut]:
    """Return every tag by name, ``live`` first."""
    return [TagOut.of(t) for t in await HistoryService(ctx).tags(project_id)]


@router.get("/scans/{scan_id}/flow", summary="Follow one action through the system")
async def flow(
    scan_id: uuid.UUID,
    ctx: Context,
    action: Annotated[str | None, Query(max_length=100)] = None,
    scale: Annotated[float, Query(gt=0, le=1000)] = 1.0,
    change: Annotated[
        list[str] | None,
        Query(
            alias="set",
            max_length=50,
            description="A number of the load definition to change, as ``name=value``.",
        ),
    ] = None,
) -> FlowOut:
    """Return everything one action sets off, hop by hop, in every deployment and cloud.

    Without ``action`` the busiest one is followed. ``scale`` multiplies how often it happens,
    at today's price per unit; ``set`` works everything out again with other numbers. A project
    without load definitions answers 409.
    """
    return await FlowService(ctx).flow(scan_id, action, scale, change or [])
