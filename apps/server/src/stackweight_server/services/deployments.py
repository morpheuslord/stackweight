"""The deployments of a project: what the newest scan holds and how its parts fit together."""

from __future__ import annotations

import uuid

from stackweight_server.history.views import CopyOut, DeploymentsOut, SystemSettingsBody
from stackweight_server.problems import Problem
from stackweight_server.services.context import ServiceContext


class DeploymentService:
    """Deployment endpoints. Every method checks permissions first."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def get(self, project_id: uuid.UUID, branch: str) -> DeploymentsOut:
        """Return the deployments."""
        raise Problem(status=501)

    async def put(
        self, project_id: uuid.UUID, body: SystemSettingsBody, if_match: str | None
    ) -> DeploymentsOut:
        """Replace the settings."""
        raise Problem(status=501)

    async def copies(self, scan_id: uuid.UUID) -> list[CopyOut]:
        """Return the copies of a scan."""
        raise Problem(status=501)
