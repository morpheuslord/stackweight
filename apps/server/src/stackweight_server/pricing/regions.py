"""Which regions a price download is limited to."""

from __future__ import annotations

from stackweight.providers import PLATFORMS
from stackweight_server.settings import Settings

__all__ = ["regions_limit"]


def regions_limit(settings: Settings, provider: str) -> list[str] | None:
    """Return the regions to keep for ``provider``, or ``None`` for every region.

    ``PRICING_REGIONS`` keeps the clouds' price lists small. Platforms that publish their
    prices as a few pages name their regions differently (Vercel's ``bom1``) and are always
    read whole, so a list of AWS regions never hides their prices.
    """
    platform = PLATFORMS.get(provider)
    if not settings.pricing_regions or (platform is not None and platform.prices == "pages"):
        return None
    return list(settings.pricing_regions)
