"""Price snapshots: status for signed-in users, refresh and import for instance admins."""

from __future__ import annotations

from typing import Annotated, Any, Final

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.services.pricing import (
    PROVIDERS,
    PricingService,
    Provider,
    ProviderStatusOut,
)

router = APIRouter(tags=["pricing"])

_IMPORT_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "description": "A snapshot file written by `stackweight pricing snapshot`.",
        "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}}},
    }
}


class RefreshIn(StrictModel):
    """Which providers to refresh. ``force`` skips the row count check."""

    providers: list[Provider] = Field(default_factory=lambda: list(PROVIDERS), min_length=1)
    force: bool = False


class QueuedOut(BaseModel):
    """Jobs sent to the pricing worker."""

    job_ids: list[str]


@router.get("/pricing/status", summary="Price snapshot status")
async def status(ctx: Context) -> list[ProviderStatusOut]:
    """Return the active and latest snapshot of each provider."""
    return await PricingService(ctx).status()


@router.post("/pricing/refresh", status_code=202, summary="Refresh prices")
async def refresh(body: RefreshIn, ctx: Context) -> QueuedOut:
    """Queue a download of each provider's prices on the pricing worker."""
    return QueuedOut(job_ids=await PricingService(ctx).refresh(body.providers, force=body.force))


@router.post(
    "/pricing/import",
    status_code=202,
    summary="Import a price snapshot file",
    openapi_extra=_IMPORT_BODY,
    responses={413: {"description": "The file is too large"}, 415: {"description": "Not gzip"}},
)
async def import_snapshot(
    request: Request,
    ctx: Context,
    force: Annotated[bool, Query(description="Skip the row count check.")] = False,
) -> QueuedOut:
    """Store the file and queue its import on the pricing worker."""
    job = await PricingService(ctx).import_upload(
        request.stream(), request.headers.get("content-length"), force=force
    )
    return QueuedOut(job_ids=[job])
