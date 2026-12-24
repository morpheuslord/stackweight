"""Prices from the pages of platforms that have no price list to download.

The catalog names each provider's pages and where on them each price stands
(``<provider>/prices.yaml``, see :mod:`stackweight.pricing.pages`). Every pull reads the
pages again, so the prices are as current as the provider's own page. A recipe that no longer
finds its price is skipped and listed in :attr:`PageFetcher.problems`; the other prices are
still used.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PoliteHttp, PriceRow
from stackweight.pricing.pages import PagePrice, PriceFound, PricePage, find_price

__all__ = ["MAX_PAGE_TEXT_BYTES", "PageFetcher", "UnreadPrice"]

MAX_PAGE_TEXT_BYTES = 8 * 1024 * 1024
"""The largest pricing page read (8 MiB)."""

_SLUG = re.compile(r"[^a-z0-9.]+")


def _today() -> date:
    return datetime.now(UTC).date()


@dataclass(frozen=True, slots=True)
class UnreadPrice:
    """A price its published page did not give this time.

    Attributes:
        service: The service the price belongs to.
        source: The page people read it on, as in the ``source`` attribute of its rows.
        sku: The price's name, as in the ``price`` attribute of its rows.
        region: The region it holds in.
    """

    service: str
    source: str
    sku: str
    region: str


class PageFetcher:
    """Reads one platform's published pricing pages.

    Args:
        provider: The provider the prices are stored under.
        pages: The provider's pages from the catalog.
        client: The HTTP client.
        http: Optional pre-built :class:`PoliteHttp`; built from ``client`` when omitted.
        today: Gives the date recorded as the day the price was read.
    """

    def __init__(
        self,
        provider: str,
        pages: Sequence[PricePage],
        client: httpx.Client,
        *,
        http: PoliteHttp | None = None,
        today: Callable[[], date] = _today,
    ) -> None:
        """Keep the pages; nothing is read until :meth:`fetch`."""
        self._provider = provider
        self._pages = list(pages)
        self._http = http or PoliteHttp(
            client, rate_limit_per_s=2, max_retries=3, max_bytes=MAX_PAGE_TEXT_BYTES
        )
        self._today = today
        self.problems: list[str] = []
        self.unread: list[UnreadPrice] = []

    @property
    def provider(self) -> str:
        """The provider name."""
        return self._provider

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield the prices of ``services``; ``regions`` limits pages that are per region.

        Raises:
            FetchError: When no page gave a price.
        """
        self.problems = []
        self.unread = []
        texts: dict[str, str | None] = {}
        found_any = False
        for page in self._pages:
            if page.service not in services:
                continue
            for region, url in page.addresses():
                if page.regions and regions is not None and region not in regions:
                    continue
                if url not in texts:
                    texts[url] = self._read(url)
                text = texts[url]
                for recipe in page.prices:
                    if text is None:
                        self._missed(page, recipe, region)
                        continue
                    found = find_price(text, recipe)
                    if isinstance(found, str):
                        self._missed(page, recipe, region)
                        self.problems.append(f"{page.reference} {recipe.sku}: {found}")
                        continue
                    found_any = True
                    for price in found:
                        yield self._row(page, recipe, region, price)
        if not found_any and texts:
            msg = f"no {self._provider} price could be read: " + "; ".join(self.problems[:3])
            raise FetchError(msg)

    def _missed(self, page: PricePage, recipe: PagePrice, region: str) -> None:
        self.unread.append(UnreadPrice(page.service, str(page.reference), recipe.sku, region))

    def _read(self, url: str) -> str | None:
        try:
            return self._http.get(url).text
        except FetchError as exc:
            self.problems.append(str(exc))
            return None

    def _row(self, page: PricePage, recipe: PagePrice, region: str, price: PriceFound) -> PriceRow:
        attributes = {**recipe.attributes, "price": recipe.sku, "source": str(page.reference)}
        if recipe.billing_step is not None:
            attributes["billing_step"] = str(recipe.billing_step)
        if page.base_region is not None:
            attributes["base_region"] = page.base_region
        sku = recipe.sku
        if recipe.each_row is not None and price.row is not None:
            attributes[recipe.each_row] = price.row
            sku = f"{sku}-{_SLUG.sub('-', price.row.casefold()).strip('-')}"
        return PriceRow(
            provider=self._provider,
            service=page.service,
            sku=sku if region == "global" else f"{sku}-{region}",
            region=region,
            unit=recipe.unit,
            usd_per_unit=price.usd,
            term="on_demand",
            attributes=attributes,
            effective_from=self._today(),
        )
