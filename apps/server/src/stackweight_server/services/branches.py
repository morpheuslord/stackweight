"""Changing the history: branches, merges, tags and bringing a version back."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from stackweight.history.model import Change
from stackweight_server.db.models import Scan
from stackweight_server.history.extras import ScanExtras
from stackweight_server.history.views import MergeConflictOut
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.history import BranchView, TagView

type Side = Literal["ours", "theirs"]


@dataclass(frozen=True, slots=True)
class MergeDone:
    """What a merge did, or would do."""

    conflicts: list[MergeConflictOut]
    change: Change | None = None
    scan: Scan | None = None
    extras: ScanExtras | None = None


class BranchService:
    """History endpoints that write. Every method checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def create(self, project_id: uuid.UUID, name: str, start: str) -> BranchView:
        """Start a branch."""
        raise Problem(status=501)

    async def patch(
        self, branch_id: uuid.UUID, name: str | None, state: Literal["open", "closed"] | None
    ) -> BranchView:
        """Change a branch."""
        raise Problem(status=501)

    async def delete(self, branch_id: uuid.UUID, *, force: bool) -> None:
        """Delete a branch."""
        raise Problem(status=501)

    async def merge(
        self,
        project_id: uuid.UUID,
        source: str,
        into: str,
        *,
        message: str,
        choices: dict[str, Side],
        dry_run: bool,
    ) -> MergeDone:
        """Merge a branch."""
        raise Problem(status=501)

    async def tag(self, project_id: uuid.UUID, name: str, ref: str) -> TagView:
        """Tag a scan."""
        raise Problem(status=501)

    async def untag(self, project_id: uuid.UUID, name: str) -> None:
        """Remove a tag."""
        raise Problem(status=501)

    async def restore(
        self, project_id: uuid.UUID, ref: str, branch: str, *, message: str
    ) -> tuple[Scan, ScanExtras]:
        """Bring a version back."""
        raise Problem(status=501)
