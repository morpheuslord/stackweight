"""Comparing two versions: worked out by a worker, kept for good."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from stackweight.history.model import Change
from stackweight_server.history.views import ChangeCode, ChangeDiagram
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext


@dataclass(frozen=True, slots=True)
class PendingChange:
    """A comparison a worker is still busy with."""

    key: str
    progress: float


@dataclass(frozen=True, slots=True)
class FoundChange:
    """A finished comparison."""

    key: str
    change: Change


class ChangeService:
    """Comparison endpoints. Every method checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def change(
        self, project_id: uuid.UUID, before: str, after: str, *, same_inputs: bool
    ) -> FoundChange | PendingChange:
        """Return a comparison."""
        raise Problem(status=501)

    async def events(self, project_id: uuid.UUID, job: str) -> AsyncIterator[ScanEvent]:
        """Return its progress."""
        raise Problem(status=501)

    async def code(self, project_id: uuid.UUID, before: str, after: str) -> ChangeCode:
        """Return the lines that differ."""
        raise Problem(status=501)

    async def diagram(self, project_id: uuid.UUID, before: str, after: str) -> ChangeDiagram:
        """Return both sides on one diagram."""
        raise Problem(status=501)
