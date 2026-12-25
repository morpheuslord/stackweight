"""Reading the history: pages of scans and events, the chart, branches and one resource's life."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from stackweight_server.db.models import Branch, HistoryEvent, Scan, ScanTag
from stackweight_server.history.extras import ScanExtras
from stackweight_server.history.views import ComparisonState, ResourceVersionOut
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext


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


class HistoryService:
    """History endpoints that read. Every method checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def page(
        self,
        project_id: uuid.UUID,
        *,
        branch: str | None,
        events: bool,
        cursor: str | None,
        limit: int,
    ) -> HistoryPage:
        """Return a page."""
        raise Problem(status=501)

    async def chart(self, project_id: uuid.UUID, metric: Literal["price", "load"]) -> ChartData:
        """Return the chart."""
        raise Problem(status=501)

    async def branches(self, project_id: uuid.UUID) -> list[BranchView]:
        """Return the branches."""
        raise Problem(status=501)

    async def tags(self, project_id: uuid.UUID) -> list[TagView]:
        """Return the tags."""
        raise Problem(status=501)

    async def resource_history(
        self, project_id: uuid.UUID, address: str, branch: str
    ) -> list[ResourceVersionOut]:
        """Return the life of a resource."""
        raise Problem(status=501)
