"""Prices people entered: per project, and all of them in the price library."""

from __future__ import annotations

import uuid
from typing import Any, Final

from fastapi import APIRouter, Response

from stackweight_server.api.v1.deps import Context
from stackweight_server.services.own_prices import (
    LibraryOwnPriceOut,
    OwnPriceIn,
    OwnPriceOut,
    OwnPriceService,
)

router = APIRouter(tags=["pricing"])

_TAKEN: Final[dict[int | str, dict[str, Any]]] = {
    409: {"description": "There is an own price for this charge and region already"}
}


@router.get("/projects/{project_id}/own-prices", summary="List a project's own prices")
async def list_own_prices(project_id: uuid.UUID, ctx: Context) -> list[OwnPriceOut]:
    """Return the prices people entered for the project."""
    return await OwnPriceService(ctx).list_for_project(project_id)


@router.post(
    "/projects/{project_id}/own-prices",
    status_code=201,
    summary="Enter an own price",
    responses=_TAKEN,
)
async def add_own_price(project_id: uuid.UUID, body: OwnPriceIn, ctx: Context) -> OwnPriceOut:
    """Enter a price for a charge or a whole resource. It fills in what has no price."""
    return await OwnPriceService(ctx).add(project_id, body)


@router.put(
    "/projects/{project_id}/own-prices/{price_id}",
    summary="Change an own price",
    responses=_TAKEN,
)
async def change_own_price(
    project_id: uuid.UUID, price_id: uuid.UUID, body: OwnPriceIn, ctx: Context
) -> OwnPriceOut:
    """Replace what was entered."""
    return await OwnPriceService(ctx).change(project_id, price_id, body)


@router.delete(
    "/projects/{project_id}/own-prices/{price_id}",
    status_code=204,
    summary="Remove an own price",
)
async def remove_own_price(project_id: uuid.UUID, price_id: uuid.UUID, ctx: Context) -> Response:
    """Remove it; the next estimate goes back to the price list."""
    await OwnPriceService(ctx).remove(project_id, price_id)
    return Response(status_code=204)


@router.get("/pricing/own", summary="Price library: the own prices of every project")
async def library_own_prices(ctx: Context) -> list[LibraryOwnPriceOut]:
    """Return the prices people entered in any project, for instance administrators."""
    return await OwnPriceService(ctx).list_all()


@router.put(
    "/pricing/own/{project_id}/{price_id}",
    summary="Price library: change an own price",
    responses=_TAKEN,
)
async def library_change_own_price(
    project_id: uuid.UUID, price_id: uuid.UUID, body: OwnPriceIn, ctx: Context
) -> OwnPriceOut:
    """Replace what was entered in any project, for instance administrators."""
    return await OwnPriceService(ctx, library=True).change(project_id, price_id, body)


@router.delete(
    "/pricing/own/{project_id}/{price_id}",
    status_code=204,
    summary="Price library: remove an own price",
)
async def library_remove_own_price(
    project_id: uuid.UUID, price_id: uuid.UUID, ctx: Context
) -> Response:
    """Remove a price of any project, for instance administrators."""
    await OwnPriceService(ctx, library=True).remove(project_id, price_id)
    return Response(status_code=204)
