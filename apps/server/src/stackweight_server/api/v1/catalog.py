"""Catalog lookups for the web app's attribute pickers."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from stackweight.providers import ProviderName
from stackweight_server.api.v1.deps import Context
from stackweight_server.services.catalog import CatalogService

router = APIRouter(tags=["catalog"])


class AttributeOptionsOut(BaseModel):
    """The allowed values of one attribute, and where they come from."""

    provider: str
    type: str
    attribute: str
    region: str | None
    values: list[str]
    snapshot_id: str | None
    reason: str | None
    truncated: bool


@router.get("/catalog/options", summary="Allowed values for an attribute")
async def catalog_options(
    ctx: Context,
    provider: Annotated[ProviderName, Query()],
    type_: Annotated[str, Query(alias="type", min_length=1, max_length=200)],
    attribute: Annotated[str, Query(min_length=1, max_length=200)],
    region: Annotated[str | None, Query(max_length=100)] = None,
) -> AttributeOptionsOut:
    """Return the values the active price snapshot holds for an attribute.

    For example the instance types offered in a region. ``reason`` says why a list is empty.
    """
    found = await CatalogService(ctx).options(provider, type_, attribute, region)
    return AttributeOptionsOut(
        provider=provider,
        type=type_,
        attribute=attribute,
        region=region,
        values=found.values,
        snapshot_id=found.snapshot_id,
        reason=found.reason,
        truncated=found.truncated,
    )
