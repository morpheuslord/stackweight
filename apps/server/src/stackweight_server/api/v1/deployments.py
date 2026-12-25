"""The deployments of a project: what they are, how they fit together and their test copies."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from stackweight_server.api.v1.deps import Context
from stackweight_server.history.views import CopyOut, DeploymentsOut, SystemSettingsBody
from stackweight_server.services.deployments import DeploymentService

router = APIRouter(tags=["deployments"])


@router.get("/projects/{project_id}/deployments", summary="Get the deployments")
async def get_deployments(
    project_id: uuid.UUID,
    response: Response,
    ctx: Context,
    branch: Annotated[str, Query(min_length=1, max_length=100)] = "main",
) -> DeploymentsOut:
    """Return the deployments of a branch's newest scan, their overlaps and their settings."""
    found = await DeploymentService(ctx).get(project_id, branch)
    response.headers["ETag"] = f'"{found.version}"'
    return found


@router.put(
    "/projects/{project_id}/deployments",
    summary="Change how deployments fit together",
    responses={
        409: {"description": "The settings moved on"},
        428: {"description": "No If-Match"},
    },
)
async def put_deployments(
    project_id: uuid.UUID,
    body: SystemSettingsBody,
    response: Response,
    ctx: Context,
    if_match: Annotated[str | None, Header(description='The version from ETag, as "3".')] = None,
) -> DeploymentsOut:
    """Replace the settings when ``If-Match`` still names their version.

    Needs ``project.settings.update``. They apply to every scan; the newest scan of each open
    branch and the live scan are worked out again.
    """
    found = await DeploymentService(ctx).put(project_id, body, if_match)
    response.headers["ETag"] = f'"{found.version}"'
    return found


@router.get("/scans/{scan_id}/copies", summary="Get the totals of test copies")
async def copies(scan_id: uuid.UUID, ctx: Context) -> list[CopyOut]:
    """Return the total and load of each copy in a scan; empty when it has none."""
    return await DeploymentService(ctx).copies(scan_id)
