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

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import (
    PoliteHttp,
    PricePart,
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
PLACELESS: Final = "outside any region"
"""The name of the piece that holds the prices of ``PLACELESS_REGIONS``."""
ALSO_FILED_AS: Final[dict[str, tuple[str, ...]]] = {
    # The list gave nothing under this name on 2026-12-28; Azure sells the service under the
    # other one since Azure Active Directory became Microsoft Entra ID.
    "Azure Active Directory Domain Services": ("Microsoft Entra Domain Services",),
}
"""Other names the price list may file a service under, by the name the catalog uses."""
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
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Keep the client and limiter; nothing is fetched until :meth:`fetch`."""
        self._now = now
        self._url = require_https(url)
        self._http = http or PoliteHttp(client, rate_limit_per_s=rate_limit_per_s)

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield every USD price row of ``services`` in ``regions`` (all when ``None``).

        Raises:
            FetchError: When a page fails after retries; ``resume_from`` holds that page's
                URL for :meth:`resume`.
        """
        for service in sorted(services):
            for part in self.parts(service, regions):
                yield from part.read(None)

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        """Return one piece for each region of ``service``, or one in all for every region.

        A read that breaks off names the page it stopped at, and goes on from there.
        """
        filed_as = (service, *ALSO_FILED_AS.get(service, ()))
        by_service = " or ".join(f"serviceName eq {odata_string(name)}" for name in filed_as)
        if len(filed_as) > 1:
            by_service = f"({by_service})"

        def part(region: str | None, clause: str) -> PricePart:
            first = str(
                httpx.URL(self._url, params={"api-version": API_VERSION, "$filter": clause})
            )
            return PricePart(
                service, region, lambda at: self.resume(at or first, service), resumable=True
            )

        if regions is None:
            return [part(None, by_service)]
        named = sorted(regions - set(PLACELESS_REGIONS))
        placeless = (f"armRegionName eq {odata_string(r)}" for r in PLACELESS_REGIONS)
        return [
            *(part(r, f"{by_service} and armRegionName eq {odata_string(r)}") for r in named),
            part(PLACELESS, f"{by_service} and ({' or '.join(placeless)})"),
        ]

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
        now = self._now()
        url: str | None = require_same_origin(page_url, self._url)
        while url:
            if url in seen:
                msg = "the Azure price list returned a paging link it had already returned"
                raise FetchError(msg)
            seen.add(url)
            try:
                page = decode_json_object(self._http.get(url), "Azure price page")
            except FetchError as exc:
                raise FetchError(str(exc), resume_from=url, final=exc.final) from exc
            items = page.get("Items", [])
            if not isinstance(items, list):
                msg = "Azure price page has no Items list"
                raise FetchError(msg, resume_from=url)
            for item in items:
                if isinstance(item, dict):
                    yield from _rows(item, service, now)
            link = page.get("NextPageLink")
            url = require_same_origin(link, self._url) if isinstance(link, str) and link else None


def _in_force(item: dict[str, Any], now: datetime) -> bool:
    """Say whether a price holds at ``now``.

    When a price changes, the list holds the old one and the new one side by side, the old one
    with the minute it ended. Both would fit a filter, and then neither is taken.
    """
    start, end = (text(item.get(key)) for key in ("effectiveStartDate", "effectiveEndDate"))
    ended = end and _moment(end) + timedelta(minutes=1) <= now
    return not ended and not (start and _moment(start) > now)


def _moment(written: str) -> datetime:
    moment = datetime.fromisoformat(written)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _rows(item: dict[str, Any], service: str, now: datetime) -> Iterator[PriceRow]:
    term = _TERMS.get(text(item.get("type")))
    if term is None or item.get("currencyCode") != "USD":
        return
    attributes = {k: text(item[k]) for k in _ATTRIBUTES if item.get(k) not in (None, "")}
    meter = text(item.get("meterId"))
    sku = meter if term == "on_demand" else f"{meter}/{text(item.get('reservationTerm'))}"
    try:
        if not _in_force(item, now):
            return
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
