"""Following one action of the load definition through every deployment."""

from __future__ import annotations

import uuid

from stackweight_server.history.views import FlowOut
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext


class FlowService:
    """The request flow endpoint. It checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def flow(
        self, scan_id: uuid.UUID, action: str | None, scale: float, changes: list[str]
    ) -> FlowOut:
        """Return the flow."""
        raise Problem(status=501)
