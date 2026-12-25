"""Look a component's price up where the provider files it.

Google Cloud lists what costs the same everywhere (Cloud DNS, Cloud NAT, static addresses, the
requests of Cloud Run) under the region ``global`` and everything else under the region it is
sold in. Which of the two a price has is not written anywhere but in the price list, and
Google moves prices from one to the other, so a Google price missing from the resource's own
region is looked up under ``global`` before it counts as missing.
"""

from __future__ import annotations

from typing import Final

from stackweight.pricing.matcher import select_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PriceQuery, PriceSelection, PriceSource
from stackweight.providers import GLOBAL_REGION

__all__ = ["GLOBAL_FALLBACK", "find_price"]

GLOBAL_FALLBACK: Final = frozenset({"gcp"})
"""Providers whose price lists file placeless prices apart from the regions."""

_LOAD_BALANCERS: Final = "Load Balancer"


def find_price(
    prices: PriceSource, query: PriceQuery, selector: PriceSelector
) -> tuple[PriceSelection, str] | None:
    """Return the price for ``query`` and the region it is filed under.

    Args:
        prices: The price source.
        query: What to look for, in the resource's region.
        selector: The component's selector with its filter templates filled.

    Returns:
        The price and its region, or ``None`` when neither the region nor, for a provider in
        :data:`GLOBAL_FALLBACK`, the global list has one.
    """
    found = select_price(prices.find(query), selector)
    if found is None and _filed_apart(query):
        found = select_price(prices.find(query.model_copy(update={"service": "AWSELB"})), selector)
    if found is not None:
        return found, query.region
    if query.provider not in GLOBAL_FALLBACK or selector.region is not None:
        return None
    found = select_price(prices.find(query.model_copy(update={"region": GLOBAL_REGION})), selector)
    return None if found is None else (found, GLOBAL_REGION)


def _filed_apart(query: PriceQuery) -> bool:
    """Whether ``query`` asks the EC2 price list for a load balancer's price."""
    family = query.filters.get("productFamily", "")
    return query.service == "AmazonEC2" and family.startswith(_LOAD_BALANCERS)
