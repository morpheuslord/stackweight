"""Price snapshots: status for signed-in users, refresh and import for instance admins.

The price library (``/pricing/library``, ``/pricing/coverage``, ``/pricing/search``) is for
instance admins; ``/pricing/rows/{provider}/{sku}`` is for every signed-in user, so a line
item can show the price row it was priced with.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Final

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel, Field

from stackweight.providers import PRICED_PROVIDERS, PricedProvider
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.db.models.enums import PriceTerm
from stackweight_server.services.price_library import (
    MAX_LIMIT,
    CoverageOut,
    LibraryOut,
    PriceLibraryService,
    PriceRowsOut,
    PriceSearchOut,
)
from stackweight_server.services.pricing import (
    PricingService,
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

    providers: list[PricedProvider] = Field(
        default_factory=lambda: list(PRICED_PROVIDERS), min_length=1
    )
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


@router.get("/pricing/library", summary="Price library: every kept snapshot")
async def library(ctx: Context) -> LibraryOut:
    """Return each provider's kept snapshots, the refresh schedule and the disk used."""
    return await PriceLibraryService(ctx).library()


@router.get("/pricing/coverage", summary="Price library: what a snapshot covers")
async def coverage(
    ctx: Context,
    provider: PricedProvider,
    snapshot_id: Annotated[
        uuid.UUID | None, Query(description="Defaults to the active snapshot.")
    ] = None,
) -> CoverageOut:
    """Return a snapshot's rows by service and by region."""
    return await PriceLibraryService(ctx).coverage(provider, snapshot_id)


@router.get(
    "/pricing/search",
    summary="Price library: search price rows",
    responses={422: {"description": "Too broad, or it ran longer than five seconds"}},
)
async def search(
    ctx: Context,
    provider: PricedProvider,
    snapshot_id: Annotated[
        uuid.UUID | None, Query(description="Defaults to the active snapshot.")
    ] = None,
    service: Annotated[str | None, Query(max_length=128)] = None,
    region: Annotated[str | None, Query(max_length=64)] = None,
    sku: Annotated[str | None, Query(max_length=255)] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Text in the SKU or any attribute."),
    ] = None,
    term: PriceTerm | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
    cursor: Annotated[str | None, Query(max_length=600)] = None,
) -> PriceSearchOut:
    """Return a page of price rows, ordered by SKU. Needs a service, a region or a SKU."""
    return await PriceLibraryService(ctx).search(
        provider=provider,
        snapshot_id=snapshot_id,
        service=service,
        region=region,
        sku=sku,
        q=q,
        term=term,
        limit=limit,
        cursor=cursor,
    )


@router.get("/pricing/rows/{provider}/{sku}", summary="The price rows of one SKU")
async def rows(
    ctx: Context,
    provider: PricedProvider,
    sku: Annotated[str, Path(max_length=255)],
    snapshot_id: Annotated[
        uuid.UUID | None, Query(description="Defaults to the active snapshot.")
    ] = None,
) -> PriceRowsOut:
    """Return each tier of one SKU in a snapshot; for every signed-in user."""
    return await PriceLibraryService(ctx).rows(provider, sku, snapshot_id)
