"""Azure prices from the Retail Prices API.

Format source (field names, ``NextPageLink``, the ``savingsPlan`` entries and the API version
were checked against this page on 2026-12-19; the recorded test responses under
``tests/fixtures/pricing/recorded/azure/`` follow it and have not been checked against a live
call):
https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices

Requests go to ``https://prices.azure.com/api/retail/prices`` with API version
``2023-01-01-preview`` (the version that returns savings plan prices) and an OData
``$filter`` on ``serviceName`` and ``armRegionName``. Each answer holds ``Items`` and a
``NextPageLink``; the fetcher follows the link until it is empty, at no more than
``rate_limit_per_s`` requests a second, retrying 5xx answers with backoff and 429 with long
pauses. Some services file prices under no region or under a billing zone (Front Door, DNS,
internet egress), so those are read as well when only some regions are asked for.

Item fields read: ``currencyCode``, ``retailPrice``, ``unitOfMeasure``, ``tierMinimumUnits``,
``armRegionName``, ``meterId``, ``type`` (``Consumption`` becomes on-demand, ``Reservation``
becomes reserved; other types such as ``DevTestConsumption`` are skipped),
``reservationTerm``, ``effectiveStartDate`` and the optional ``savingsPlan`` list (each entry
becomes a ``savings_plan`` row). Reservation prices are what Azure publishes for the whole
reservation term, as the API returns them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import (
    PoliteHttp,
    PriceRow,
    require_https,
    require_same_origin,
)
from stackweight.pricing.fetchers.jsonpages import decode_json_object, text
from stackweight.pricing.source import Term

DEFAULT_URL: Final = "https://prices.azure.com/api/retail/prices"
API_VERSION: Final = "2023-01-01-preview"
_TERMS: Final[dict[str, Term]] = {"Consumption": "on_demand", "Reservation": "reserved"}
PLACELESS_REGIONS: Final = ("", "Global", "Intercontinental", *(f"Zone {n}" for n in range(1, 9)))
"""``armRegionName`` values that are no region: prices that hold everywhere, between continents
or per billing zone."""
_ATTRIBUTES: Final = (
    "armSkuName",
    "skuName",
    "productName",
    "meterName",
    "serviceFamily",
    "productId",
    "skuId",
    "meterId",
    "location",
    "type",
    "reservationTerm",
    "isPrimaryMeterRegion",
)


def odata_string(value: str) -> str:
    """Quote ``value`` as an OData string literal."""
    return "'" + value.replace("'", "''") + "'"


class AzureRetailFetcher:
    """Pages through the Azure Retail Prices API.

    Args:
        client: The HTTP client.
        rate_limit_per_s: The most requests a second.
        url: The API endpoint; tests and mirrors may change it.
        http: Optional pre-built :class:`PoliteHttp`; built from ``client`` when omitted.

    Raises:
        FetchError: When ``url`` is not HTTPS.
    """

    provider: Final = "azure"  # pylint: disable=invalid-name  # PriceFetcher protocol name

    def __init__(
        self,
        client: httpx.Client,
        rate_limit_per_s: float = 5,
        *,
        url: str = DEFAULT_URL,
        http: PoliteHttp | None = None,
    ) -> None:
        """Keep the client and limiter; nothing is fetched until :meth:`fetch`."""
        self._url = require_https(url)
        self._http = http or PoliteHttp(client, rate_limit_per_s=rate_limit_per_s)

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield every USD price row of ``services`` in ``regions`` (all when ``None``).

        Raises:
            FetchError: When a page fails after retries; ``resume_from`` holds that page's
                URL for :meth:`resume`.
        """
        for service in sorted(services):
            by_service = f"serviceName eq {odata_string(service)}"
            clauses = [by_service]
            if regions is not None:
                named = sorted(regions - set(PLACELESS_REGIONS))
                clauses = [
                    f"{by_service} and armRegionName eq {odata_string(region)}" for region in named
                ]
                placeless = (f"armRegionName eq {odata_string(r)}" for r in PLACELESS_REGIONS)
                clauses.append(f"{by_service} and ({' or '.join(placeless)})")
            for clause in clauses:
                first = str(
                    httpx.URL(self._url, params={"api-version": API_VERSION, "$filter": clause})
                )
                yield from self.resume(first, service)

    def resume(self, page_url: str, service: str) -> Iterator[PriceRow]:
        """Yield rows from ``page_url`` and every page after it.

        Args:
            page_url: A first-page URL or a ``resume_from`` value from a failed run.
            service: The service name the pages are for.

        Raises:
            FetchError: When a page fails, a paging link leaves the API's host, or the pages
                loop.
        """
        seen: set[str] = set()
        url: str | None = require_same_origin(page_url, self._url)
        while url:
            if url in seen:
                msg = "the Azure price list returned a paging link it had already returned"
                raise FetchError(msg)
            seen.add(url)
            try:
                page = decode_json_object(self._http.get(url), "Azure price page")
            except FetchError as exc:
                raise FetchError(str(exc), resume_from=url) from exc
            items = page.get("Items", [])
            if not isinstance(items, list):
                msg = "Azure price page has no Items list"
                raise FetchError(msg, resume_from=url)
            for item in items:
                if isinstance(item, dict):
                    yield from _rows(item, service)
            link = page.get("NextPageLink")
            url = require_same_origin(link, self._url) if isinstance(link, str) and link else None


def _rows(item: dict[str, Any], service: str) -> Iterator[PriceRow]:
    term = _TERMS.get(text(item.get("type")))
    if term is None or item.get("currencyCode") != "USD":
        return
    attributes = {k: text(item[k]) for k in _ATTRIBUTES if item.get(k) not in (None, "")}
    meter = text(item.get("meterId"))
    sku = meter if term == "on_demand" else f"{meter}/{text(item.get('reservationTerm'))}"
    try:
        effective = date.fromisoformat(text(item.get("effectiveStartDate"))[:10])
        tier_start = _money(item.get("tierMinimumUnits") or 0)
        region = text(item.get("armRegionName")) or "global"
        unit = text(item.get("unitOfMeasure"))

        def row(sku: str, price: object, term: Term, attributes: dict[str, str]) -> PriceRow:
            return PriceRow(
                provider="azure",
                service=service,
                sku=sku,
                region=region,
                unit=unit,
                usd_per_unit=_money(price),
                tier_start=tier_start,
                term=term,
                attributes=attributes,
                effective_from=effective,
            )

        rows = [row(sku, item.get("retailPrice"), term, attributes)]
        plans = item.get("savingsPlan") or []
        for plan in plans if isinstance(plans, list) else []:
            plan_term = text(plan.get("term"))
            rows.append(
                row(
                    f"{meter}/SavingsPlan/{plan_term}",
                    plan.get("retailPrice"),
                    "savings_plan",
                    {**attributes, "savingsPlanTerm": plan_term},
                )
            )
    except (InvalidOperation, ValueError, TypeError, AttributeError) as exc:
        msg = f"Azure price item for meter {meter!r} cannot be read"
        raise FetchError(msg) from exc
    yield from rows


def _money(value: object) -> Decimal:
    if isinstance(value, Decimal | int) and not isinstance(value, bool):
        return Decimal(value)
    msg = f"price is not a number: {value!r}"
    raise ValueError(msg)
