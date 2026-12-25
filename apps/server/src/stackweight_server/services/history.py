"""Reading the history: pages of scans and events, the chart, branches and one resource's life."""

from __future__ import annotations

import asyncio
import base64
import binascii
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import select

from stackweight_server.db.models import Branch, HistoryEvent, Project, Scan, ScanTag
from stackweight_server.db.models.enums import HistoryEventKind, ScanStatus
from stackweight_server.history.extras import ScanExtras, authors, scan_extras
from stackweight_server.history.figures import difference
from stackweight_server.history.graph import ancestors, first_line
from stackweight_server.history.life import resource_life
from stackweight_server.history.views import ComparisonState, ResourceVersionOut
from stackweight_server.problems import BadRequestProblem, NotFoundProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.services.context import ServiceContext

BRANCH_NOT_FOUND: Final = "The branch does not exist or you cannot see it."
MOST_CHART_POINTS: Final = 1000
MOST_VERSIONS: Final = 200
"""Most scans read for the life of one resource."""
_CATCH_UP: Final = 20
"""Most missing comparisons one page of the history asks for."""
_CATCH_UP_SECONDS: Final = 600
_UNREAD: Final = (ScanStatus.QUEUED, ScanStatus.PARSING, ScanStatus.FAILED)
_WHO: Final = {
    HistoryEventKind.LOAD: "somebody",
    HistoryEventKind.PRICES: "schedule",
    HistoryEventKind.UPDATE: "update",
    HistoryEventKind.SETTINGS: "somebody",
}


@dataclass(frozen=True, slots=True)
class BranchView:
    """A branch with its newest scan and how it stands against ``main``."""

    branch: Branch
    head: Scan | None
    head_extras: ScanExtras | None
    from_number: int | None
    merged_number: int | None
    scans: int
    ahead: int
    behind: int
    delta_usd: Decimal | None


@dataclass(frozen=True, slots=True)
class ScanEntry:
    """A scan in the history, with its comparison against the scan before."""

    scan: Scan
    extras: ScanExtras
    delta_usd: Decimal | None
    headline: str
    state: ComparisonState


@dataclass(frozen=True, slots=True)
class EventEntry:
    """Something that moved the price while no code changed."""

    event: HistoryEvent
    by: str
    branch: str | None


@dataclass(frozen=True, slots=True)
class HistoryPage:
    """One page of the history, newest first."""

    branches: list[BranchView]
    entries: list[ScanEntry | EventEntry]
    next: str | None


@dataclass(frozen=True, slots=True)
class ChartPoint:
    """One point of the chart."""

    ref: str
    number: int | None
    kind: Literal["scan", "load", "prices", "update", "settings"]
    at: datetime
    branch: str | None
    parents: list[uuid.UUID]
    value: float | None


@dataclass(frozen=True, slots=True)
class ChartData:
    """The points of the chart, oldest first."""

    metric: Literal["price", "load"]
    points: list[ChartPoint]
    needs: float | None


@dataclass(frozen=True, slots=True)
class TagView:
    """A tag and the number of its scan."""

    tag: ScanTag
    number: int


type Cursor = tuple[datetime, uuid.UUID]


def encode_cursor(at: datetime, row_id: uuid.UUID) -> str:
    """Return a page cursor for the row a page ended with."""
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{row_id}".encode()).decode().rstrip("=")


def decode_cursor(text: str) -> Cursor:
    """Read a page cursor.

    Raises:
        BadRequestProblem: It is not one this server made.
    """
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode()
        at, _, row_id = raw.partition("|")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None:
            raise ValueError("no time zone")
        return moment, uuid.UUID(row_id)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise BadRequestProblem("The cursor is not valid.", extra={"code": "bad_cursor"}) from exc


def comparison_state(scan: Scan, parents: Sequence[uuid.UUID]) -> ComparisonState:
    """Return where a scan's comparison with the one before stands."""
    if scan.status is ScanStatus.FAILED or (scan.status is ScanStatus.DONE and not parents):
        return "none"
    state = (scan.comparison or {}).get("state")
    if state == "ready":
        return "ready"
    return "failed" if state == "failed" else "working"


class HistoryService:
    """History endpoints that read. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repository."""
        self.ctx = ctx
        self.repo = HistoryRepository(ctx.db)

    async def require(self, project_id: uuid.UUID, permission: Permission) -> Project:
        """Return a project the caller holds ``permission`` on."""
        await self.ctx.authorizer.require_project(self.ctx.principal, project_id, permission)
        project = await self.ctx.db.get(Project, project_id)
        if project is None:  # pragma: no cover - the authoriser already answered 404
            raise NotFoundProblem("The project does not exist or you cannot see it.")
        return project

    async def branch(self, project_id: uuid.UUID, name: str) -> Branch:
        """Return a branch by name; the caller's access is checked before.

        Raises:
            NotFoundProblem: The project has no such branch.
        """
        found = await self.repo.branch(project_id, name)
        if found is None:
            raise NotFoundProblem(BRANCH_NOT_FOUND, extra={"code": "branch_not_found"})
        return found

    async def page(
        self,
        project_id: uuid.UUID,
        *,
        branch: str | None,
        events: bool,
        cursor: str | None,
        limit: int,
    ) -> HistoryPage:
        """Return scans and the events between them, newest first.

        Without ``branch`` every scan is listed, with the events of the first branch. With one,
        the scans it holds and its own events.
        """
        await self.require(project_id, Permission.SCAN_READ)
        before = decode_cursor(cursor) if cursor else None
        only: set[uuid.UUID] | None = None
        shown = await self.repo.main(project_id)
        if branch is not None:
            shown = await self.branch(project_id, branch)
            only = ancestors(await self.repo.links(project_id), shown.head_scan_id)
            unread = await self.ctx.db.execute(
                select(Scan.id).where(Scan.branch_id == shown.id, Scan.status.in_(_UNREAD))
            )
            only |= set(unread.scalars())
        scans = await self.repo.scans_before(project_id, before, limit + 1, only)
        moved = (
            await self.repo.events_before(project_id, before, limit + 1, shown.id) if events else []
        )
        rows: list[tuple[datetime, uuid.UUID, Scan | HistoryEvent]] = [
            *((s.created_at, s.id, s) for s in scans),
            *((e.at, e.id, e) for e in moved),
        ]
        rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
        kept = rows[:limit]
        entries = await self._entries([r[2] for r in kept], shown, told=events)
        more = len(rows) > limit
        return HistoryPage(
            branches=await self._branches(project_id),
            entries=entries,
            next=encode_cursor(kept[-1][0], kept[-1][1]) if more else None,
        )

    async def _entries(
        self, rows: Sequence[Scan | HistoryEvent], branch: Branch, *, told: bool
    ) -> list[ScanEntry | EventEntry]:
        """Return the rows with what each did to the month.

        With ``told`` the events between two scans have rows of their own, so a scan's
        difference starts where the last of them left the total. The rows then add up, and
        nothing is counted twice.
        """
        scans = [r for r in rows if isinstance(r, Scan)]
        extras = await scan_extras(self.ctx.db, scans)
        firsts = {e.parents[0] for e in extras.values() if e.parents}
        totals = await self.ctx.db.execute(
            select(Scan.id, Scan.total_usd, Scan.recorded_evaluation_id).where(Scan.id.in_(firsts))
        )
        before = {i: (total, recorded) for i, total, recorded in totals.all()}
        moved = await self.repo.events_on(firsts, branch.id) if told else {}
        found = [r for r in rows if isinstance(r, HistoryEvent)]
        keys = await self.repo.load_keys(e for e in found if e.by_user_id is None)
        who = await authors(self.ctx.db, ((e.by_user_id, keys.get(e.id)) for e in found))
        out: list[ScanEntry | EventEntry] = []
        late: list[Scan] = []
        for row in rows:
            if isinstance(row, HistoryEvent):
                author = who.get((row.by_user_id, keys.get(row.id)))
                name = author.name if author is not None else _WHO[row.kind]
                out.append(EventEntry(row, name, branch.name))
                continue
            seen = extras[row.id]
            was = before.get(seen.parents[0], (None, None)) if seen.parents else (None, None)
            told_usd = [
                e.after_usd
                for e in moved.get(seen.parents[0] if seen.parents else row.id, ())
                if e.at < row.created_at
            ]
            delta = difference(row.total_usd, told_usd[-1] if told_usd else was[0])
            headline = str((row.comparison or {}).get("headline", ""))
            state = comparison_state(row, seen.parents)
            out.append(ScanEntry(row, seen, delta, headline, state))
            if row.comparison is None and row.recorded_evaluation_id and was[1]:
                late.append(row)
        await self._catch_up(late[:_CATCH_UP])
        return out

    async def _catch_up(self, scans: Sequence[Scan]) -> None:
        """Queue comparisons that are missing, at most once in a while for each scan."""
        for scan in scans:
            if await self.ctx.services.rate_limiter.hit(
                f"catch-up:{scan.id}", 1, _CATCH_UP_SECONDS
            ):
                await asyncio.to_thread(self.ctx.services.jobs.compare_scan, scan.id)

    async def _branches(self, project_id: uuid.UUID) -> list[BranchView]:
        rows = await self.repo.branches(project_id)
        links = await self.repo.links(project_id)
        counts = await self.repo.scan_counts(project_id)
        wanted = {i for b in rows for i in (b.head_scan_id, b.from_scan_id, b.merged_scan_id) if i}
        scans = await self.repo.scans(wanted)
        heads = [scans[b.head_scan_id] for b in rows if b.head_scan_id in scans]
        extras = await scan_extras(self.ctx.db, heads)
        main = rows[0] if rows else None
        held = ancestors(links, main.head_scan_id if main is not None else None)
        base = scans.get(main.head_scan_id) if main and main.head_scan_id else None
        out: list[BranchView] = []
        for branch in rows:
            head = scans.get(branch.head_scan_id) if branch.head_scan_id else None
            own = held if branch is main else ancestors(links, branch.head_scan_id)
            delta = None
            if branch is not main and head is not None and base is not None:
                delta = difference(head.total_usd, base.total_usd)
            start = scans.get(branch.from_scan_id) if branch.from_scan_id else None
            merged = scans.get(branch.merged_scan_id) if branch.merged_scan_id else None
            out.append(
                BranchView(
                    branch=branch,
                    head=head,
                    head_extras=extras.get(head.id) if head is not None else None,
                    from_number=start.number if start is not None else None,
                    merged_number=merged.number if merged is not None else None,
                    scans=counts.get(branch.id, 0),
                    ahead=len(own - held),
                    behind=len(held - own),
                    delta_usd=delta,
                )
            )
        return out

    async def branches(self, project_id: uuid.UUID) -> list[BranchView]:
        """Return every branch, the first one first, with how it stands against that one."""
        await self.require(project_id, Permission.SCAN_READ)
        return await self._branches(project_id)

    async def view_of(self, branch: Branch) -> BranchView:
        """Return one branch as the list shows it."""
        views = await self._branches(branch.project_id)
        return next(v for v in views if v.branch.id == branch.id)

    async def chart(self, project_id: uuid.UUID, metric: Literal["price", "load"]) -> ChartData:
        """Return a point per read scan and per event of the first branch, the oldest first."""
        await self.require(project_id, Permission.SCAN_READ)
        value = Scan.total_usd if metric == "price" else Scan.holds_users
        found = await self.ctx.db.execute(
            select(Scan.id, Scan.number, Scan.created_at, Branch.name, value, Scan.needs_users)
            .outerjoin(Branch, Branch.id == Scan.branch_id)
            .where(Scan.project_id == project_id, Scan.content_id.is_not(None))
            .order_by(Scan.created_at.desc(), Scan.id.desc())
            .limit(MOST_CHART_POINTS)
        )
        rows = list(found.all())
        links = await self.repo.links(project_id)
        points = [
            ChartPoint(
                ref=str(scan_id),
                number=number,
                kind="scan",
                at=at,
                branch=name,
                parents=links.get(scan_id, []),
                value=float(figure) if figure is not None else None,
            )
            for scan_id, number, at, name, figure, _ in rows
        ]
        main = await self.repo.main(project_id)
        for event in await self.repo.events_before(project_id, None, MOST_CHART_POINTS, main.id):
            figure = float(event.after_usd) if metric == "price" else event.holds_after
            points.append(
                ChartPoint(
                    ref=str(event.id),
                    number=None,
                    kind=event.kind.value,
                    at=event.at,
                    branch=main.name,
                    parents=[],
                    value=figure,
                )
            )
        points.sort(key=lambda p: (p.at, p.ref))  # ids are in the order they were made
        needs = next((n for *_, name, _, n in rows if name == main.name and n is not None), None)
        return ChartData(metric, points[-MOST_CHART_POINTS:], needs if metric == "load" else None)

    async def tags(self, project_id: uuid.UUID) -> list[TagView]:
        """Return every tag, ``live`` first."""
        await self.require(project_id, Permission.SCAN_READ)
        return [TagView(tag, number) for tag, number in await self.repo.tags(project_id)]

    async def resource_history(
        self, project_id: uuid.UUID, address: str, branch: str
    ) -> list[ResourceVersionOut]:
        """Return what each scan of a branch did to one resource, the oldest first.

        Raises:
            NotFoundProblem: None of the scans read has the resource.
        """
        await self.require(project_id, Permission.SCAN_READ)
        found = await self.branch(project_id, branch)
        line = first_line(await self.repo.links(project_id), found.head_scan_id)[:MOST_VERSIONS]
        versions = await resource_life(self.ctx.db, line, address, found)
        if not versions:
            raise NotFoundProblem(
                "No scan on this branch has the resource.", extra={"code": "resource_not_found"}
            )
        return versions
