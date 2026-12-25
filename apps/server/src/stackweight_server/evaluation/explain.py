"""Why each unpriced part of an estimate has no price, in a code and one plain sentence.

The estimate engine records a technical reason on every unpriced line item
(``price_not_found: AmazonEC2 {...} in ap-south-1``). That reason cannot tell apart prices
that are not downloaded yet from a price the provider does not publish, because the engine
only sees the price source. This module adds what the server knows: which providers have an
active price snapshot, which are still downloading, which regions this server keeps and
whether GCP has its API key.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from typing import Final, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.estimate.model import Estimate, UnpricedReason
from stackweight.load.services_schema import SERVICE_PREFIX
from stackweight.providers import (
    GLOBAL_REGION,
    OUTSIDE,
    PLATFORMS,
    Platform,
    provider_label,
    provider_of_type,
)
from stackweight_server.db.models import PriceSnapshot
from stackweight_server.db.models.enums import SnapshotStatus
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.settings import Settings

type UnpricedCode = Literal[
    "prices_not_downloaded",
    "price_not_published",
    "price_download_running",
    "region_not_downloaded",
    "no_price_in_region",
    "usage_not_set",
    "value_unknown",
    "region_unknown",
    "not_in_catalog",
    "provider_needs_key",
    "cannot_compute",
]

_USAGE: Final = re.compile(r"usage figure ([A-Za-z0-9_]+) is not set")
_REGION: Final = re.compile(r" in ([A-Za-z0-9-]+)$")
_PRICE_REASONS: Final = (
    UnpricedReason.PRICE_NOT_FOUND.value,
    UnpricedReason.COMMITMENT_PRICE_NOT_FOUND.value,
)
_NOT_COVERED: Final = (UnpricedReason.NO_COST_MODEL.value, "unknown_type")


class UnpricedNote(BaseModel):
    """Why one unpriced line item, or one unpriced resource without items, has no price.

    Attributes:
        address: The resource address.
        component_id: The line item's component; ``None`` for a resource the catalog does
            not price at all.
        code: What kind of gap it is.
        message: One plain sentence for the person reading the estimate.
        usage_keys: The usage figures to set, for ``usage_not_set``.
    """

    address: str
    component_id: str | None
    code: UnpricedCode
    message: str
    usage_keys: list[str] = []


@dataclass(frozen=True, slots=True)
class PriceStatus:
    """What the server knows about its prices.

    Attributes:
        active: Providers with an active snapshot.
        downloading: Providers without one whose download is running.
        regions: The regions of the clouds' price lists that are downloaded, or ``None`` for
            every region.
        gcp_key: Whether GCP prices can be downloaded.
    """

    active: frozenset[str] = field(default_factory=frozenset)
    downloading: frozenset[str] = field(default_factory=frozenset)
    regions: frozenset[str] | None = None
    gcp_key: bool = False


async def price_status(db: AsyncSession, settings: Settings) -> PriceStatus:
    """Read which providers have prices and which are downloading."""
    rows = await db.execute(
        select(PriceSnapshot.provider, PriceSnapshot.status).where(
            PriceSnapshot.status.in_([SnapshotStatus.ACTIVE, SnapshotStatus.BUILDING])
        )
    )
    active: set[str] = set()
    building: set[str] = set()
    for provider, status in rows.all():
        (active if status is SnapshotStatus.ACTIVE else building).add(str(provider))
    return PriceStatus(
        active=frozenset(active),
        downloading=frozenset(building - active),
        regions=frozenset(settings.pricing_regions) if settings.pricing_regions else None,
        gcp_key=settings.gcp_pricing_api_key is not None,
    )


def provider_of(address: str) -> str | None:
    """Return the provider of a resource address from its type, or ``None``.

    Services that the load definitions name have addresses such as ``service.payments``;
    without a type of their own they belong to ``outside``.
    """
    if address.startswith(SERVICE_PREFIX):
        return OUTSIDE
    # The place of a root comes before a colon: "infra/network.yaml:aws_vpc.Main".
    for part in re.split(r"[.:]", address):
        provider = provider_of_type(part)
        if provider is not None:
            return provider
    if address.startswith("adjustment."):
        return address.removeprefix("adjustment.") or None
    return None


@functools.lru_cache(maxsize=1)
def _priced_by() -> dict[str, str]:
    """Return the provider whose prices each price list service belongs to."""
    return {
        component.price.service: model.provider
        for model in builtin_catalog().cost_models()
        for component in model.components
    }


def _words(key: str) -> str:
    return key.replace("_", " ")


def _listing(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _no_published_price(platform: Platform) -> str:
    if platform.kind == "outside":
        return (
            "Nobody's price list covers this service. Give its monthly fee or its price per "
            "call in the load definitions."
        )
    return (
        f"{platform.label} publishes no price that can be read. Give what you pay in the load "
        "definitions."
    )


def _price_gap(
    provider: str | None, region: str | None, status: PriceStatus
) -> tuple[UnpricedCode, str]:
    name = provider_label(provider) if provider is not None else "this provider"
    platform = PLATFORMS.get(provider or "")
    if platform is not None and platform.prices == "none":
        return "price_not_published", _no_published_price(platform)
    if provider is not None and provider not in status.active:
        if provider == "gcp" and not status.gcp_key:
            return (
                "provider_needs_key",
                "Google Cloud prices need a free Cloud Billing API key, which this server "
                "does not have yet.",
            )
        if provider in status.downloading:
            return (
                "price_download_running",
                f"{name} prices are still downloading. This updates by itself when they finish.",
            )
        return "prices_not_downloaded", f"{name} prices have not been downloaded yet."
    if region == GLOBAL_REGION:
        region = None
    # Platforms that publish prices as pages are read whole, whatever the regions chosen.
    limited = status.regions is not None and (platform is None or platform.prices != "pages")
    if region is not None and limited and region not in (status.regions or ()):
        return (
            "region_not_downloaded",
            f"This server does not download prices for {region}.",
        )
    where = f" in {region}" if region else ""
    return "no_price_in_region", f"{name} lists no price for this{where}."


def explain_reason(reason: str, address: str, status: PriceStatus) -> UnpricedNote | None:
    """Return the note for one unpriced reason, or ``None`` when ``reason`` is empty."""
    if not reason:
        return None
    code, _, detail = reason.partition(":")
    detail = detail.strip()
    if code in _PRICE_REASONS:
        found = _REGION.search(detail)
        provider = provider_of(address)
        if provider == OUTSIDE:
            # A service in the definitions can stand for a platform's resource.
            provider = _priced_by().get(detail.partition(" ")[0], provider)
        kind, message = _price_gap(provider, found.group(1) if found else None, status)
        return UnpricedNote(address=address, component_id=None, code=kind, message=message)
    if code == UnpricedReason.NOT_PUBLISHED.value:
        platform = PLATFORMS.get(provider_of(address) or "")
        return UnpricedNote(
            address=address,
            component_id=None,
            code="price_not_published",
            message=(
                _no_published_price(platform)
                if platform is not None and platform.prices == "none"
                else "The provider gives this price only on request. Give what you pay in the "
                "load definitions."
            ),
        )
    if code == UnpricedReason.UNKNOWN_INPUT.value:
        keys = sorted(set(_USAGE.findall(detail)))
        if keys:
            names = _listing([_words(k) for k in keys])
            return UnpricedNote(
                address=address,
                component_id=None,
                code="usage_not_set",
                message=f"Needs a usage figure to be priced: {names}.",
                usage_keys=keys,
            )
        after_apply = "known after apply" in detail
        return UnpricedNote(
            address=address,
            component_id=None,
            code="value_unknown",
            message=(
                "A value it depends on is only known after deploy."
                if after_apply
                else "A value it depends on has no value in the code, such as a variable "
                "without a default."
            ),
        )
    if code == UnpricedReason.REGION_UNKNOWN.value:
        return UnpricedNote(
            address=address,
            component_id=None,
            code="region_unknown",
            message="The stack does not say which region this runs in.",
        )
    if code in _NOT_COVERED:
        return UnpricedNote(
            address=address,
            component_id=None,
            code="not_in_catalog",
            message="Stackweight does not price this kind of resource yet.",
        )
    return UnpricedNote(
        address=address,
        component_id=None,
        code="cannot_compute",
        message="The price could not be worked out from the values in the code.",
    )


def explain(estimate: Estimate, status: PriceStatus) -> list[UnpricedNote]:
    """Return a note for each unpriced line item and each unpriced resource without items."""
    notes: list[UnpricedNote] = []
    with_items: set[str] = set()
    for item in estimate.line_items:
        with_items.add(item.address)
        if item.priced:
            continue
        note = explain_reason(item.reason or "", item.address, status)
        if note is not None:
            notes.append(note.model_copy(update={"component_id": item.component_id}))
    for address, reason in sorted(estimate.resource_reasons.items()):
        state = estimate.resource_states.get(address)
        if state is None or state.value != "unpriced":
            continue
        if address in with_items and not reason.startswith("unknown_type"):
            continue
        note = explain_reason(reason, address, status)
        if note is not None:
            notes.append(note)
    return notes
