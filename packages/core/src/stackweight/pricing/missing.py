"""Which services a price file lacks, so that a total or a comparison can say what to fetch."""

from __future__ import annotations

import shlex
from collections import Counter
from collections.abc import Iterable
from typing import Final

from pydantic import BaseModel, ConfigDict

from stackweight.estimate.model import UnpricedReason
from stackweight.pricing.source import PriceSource, ServiceLister
from stackweight.providers import PRICED_PROVIDERS

__all__ = ["MissingPrices", "missing_prices"]

_NOT_FOUND: Final = f"{UnpricedReason.PRICE_NOT_FOUND.value}: "


class MissingPrices(BaseModel):
    """A service that the price file of its provider does not hold.

    Attributes:
        provider: The provider.
        service: The service, as the provider's price list names it; ``None`` when there is no
            price file of the provider at all.
        charges: How many charges have no price because of it.
        fetch: The command that gets the prices.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    service: str | None
    charges: int
    fetch: str

    @property
    def said(self) -> str:
        """What is missing and what to do about it, in one sentence."""
        what = "1 charge is" if self.charges == 1 else f"{self.charges} charges are"
        if self.service is None:
            return f"there is no price file for {self.provider}, so {what} not in the total"
        return (
            f"the {self.provider} price file has no prices of {self.service}, so {what} not in "
            f"the total; add --service {shlex.quote(self.service)} to stackweight prices fetch "
            f"{self.provider}"
        )


def missing_prices(
    reasons: Iterable[tuple[str, str | None]], prices: PriceSource
) -> list[MissingPrices]:
    """Return the services that charges ask for and no price file holds.

    Args:
        reasons: The provider of each charge without a price, and the reason it has none.
        prices: Where the prices came from.
    """
    if not isinstance(prices, ServiceLister):
        return []
    asked: Counter[tuple[str, str]] = Counter()
    for provider, reason in reasons:
        detail = (reason or "").removeprefix(_NOT_FOUND)
        service, found, _ = detail.partition(" {")
        if found and detail != reason and provider in PRICED_PROVIDERS:
            asked[provider, service] += 1
    out: Counter[tuple[str, str | None]] = Counter()
    for (provider, service), count in sorted(asked.items()):
        if not prices.has_service(provider, None):
            out[provider, None] += count
        elif not prices.has_service(provider, service):
            out[provider, service] += count
    return [
        MissingPrices(
            provider=provider,
            service=name,
            charges=count,
            fetch=f"stackweight prices fetch {provider}"
            + (f" --service {shlex.quote(name)}" if name is not None else ""),
        )
        for (provider, name), count in out.items()
    ]
