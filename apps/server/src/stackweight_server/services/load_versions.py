"""Versions of the load definition a project uses, and what each one did."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from stackweight_server.history.views import AuthorOut, CodeHunk
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext


class ScanRefOut(BaseModel):
    """A scan, for a link to it."""

    id: uuid.UUID
    number: int


class LoadVersionOut(BaseModel):
    """One version of the load definition."""

    id: uuid.UUID
    set_id: uuid.UUID
    version: int
    message: str | None
    author: AuthorOut | None
    at: datetime
    branch: str | None
    """The branch it was pushed on; null for a version the whole project uses."""
    in_use: bool
    """Whether new scans on ``main`` use it."""
    diff: list[CodeHunk]
    """Changed lines against the version before."""
    used_by: list[ScanRefOut]
    """The scans worked out with it, the oldest first."""
    delta_usd: Decimal | None
    """What it did to the newest scan's month; null when there was no scan to try it on."""
    holds_before: float | None
    holds_after: float | None


class LoadKeyChange(BaseModel):
    """One setting of the definition that differs."""

    key: str
    """Such as ``drivers.images_per_user.value``."""
    before: str | None
    after: str | None


class LoadChangeOut(BaseModel):
    """What differs between two load versions, and what that does to one scan."""

    before: int
    after: int
    diff: list[CodeHunk]
    keys: list[LoadKeyChange]
    scan: ScanRefOut | None
    """The scan both were tried on; null in a project without one."""
    before_usd: Decimal | None
    after_usd: Decimal | None
    delta_usd: Decimal | None
    holds_before: float | None
    holds_after: float | None


class LoadVersionService:
    """Load version endpoints. Every method checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def versions(self, project_id: uuid.UUID) -> list[LoadVersionOut]:
        """Return the versions."""
        raise Problem(status=501)

    async def compare(self, project_id: uuid.UUID, before: str, after: str) -> LoadChangeOut:
        """Compare two versions."""
        raise Problem(status=501)
