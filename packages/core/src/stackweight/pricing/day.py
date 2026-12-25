"""The day an estimate is priced for.

Some charges start on a date: a database version leaves standard support, and the extended
support that follows doubles in its third year. The catalog holds those dates and compares them
with the day the prices were read, so an estimate from the same snapshot never changes by itself
and one from new prices moves on.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from functools import lru_cache
from typing import Final

from stackweight.pricing.errors import PricingError
from stackweight.pricing.source import PriceSource

__all__ = ["pricing_day"]

_DAY: Final = re.compile(r"-(\d{4})(\d{2})(\d{2})T\d{6}Z-")


def pricing_day(prices: PriceSource, provider: str) -> str:
    """Return the day the provider's snapshot was made as ``YYYY-MM-DD``.

    A source whose snapshot id holds no day (prices written by hand) gives today.
    """
    try:
        day = _day_in(prices.snapshot_id(provider))
    except PricingError:  # no prices for this provider: nothing of it gets one either
        day = None
    return day or datetime.now(UTC).date().isoformat()


@lru_cache(maxsize=64)
def _day_in(snapshot_id: str) -> str | None:
    """Return the day in a snapshot id. Every resource asks for it, so it is read once."""
    found = _DAY.search(snapshot_id)
    return "-".join(found.groups()) if found is not None else None
