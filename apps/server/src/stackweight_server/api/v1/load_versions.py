"""Versions of the load definition: what changed, who used it and what it did."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from stackweight_server.api.v1.deps import Context
from stackweight_server.services.load_versions import (
    LoadChangeOut,
    LoadVersionOut,
    LoadVersionService,
)

router = APIRouter(tags=["definitions"])


@router.get("/projects/{project_id}/load/versions", summary="List load versions")
async def list_load_versions(project_id: uuid.UUID, ctx: Context) -> list[LoadVersionOut]:
    """Return every version of the load definition the project uses, the newest first.

    Each has its message, its changed lines, the scans that used it and what it did to the
    price and to the users held.
    """
    return await LoadVersionService(ctx).versions(project_id)


@router.get("/projects/{project_id}/load/changes", summary="Compare two load versions")
async def load_changes(
    project_id: uuid.UUID,
    ctx: Context,
    before: Annotated[str, Query(alias="from", min_length=1, max_length=100)],
    after: Annotated[str, Query(alias="to", min_length=1, max_length=100)],
) -> LoadChangeOut:
    """Return the changed lines and the effect on the newest scan of ``main``.

    ``from`` and ``to`` are a version number or id. Both versions are evaluated on the same
    scan with today's prices, so only the load differs.
    """
    return await LoadVersionService(ctx).compare(project_id, before, after)
