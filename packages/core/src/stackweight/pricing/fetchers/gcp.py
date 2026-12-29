"""GCP prices from the Cloud Billing Catalog API.

Format source (written from Google's published API reference; the recorded test responses
under ``tests/fixtures/pricing/recorded/gcp/`` follow it and have not yet been checked against
a live call):

- Services: https://cloud.google.com/billing/docs/reference/rest/v1/services/list
- SKUs: https://cloud.google.com/billing/docs/reference/rest/v1/services.skus/list

The fetcher lists services (``GET /v1/services``) to map each requested service, given as a
display name such as ``Compute Engine`` or as a service id, to its id; then pages through
``GET /v1/services/{id}/skus?currencyCode=USD`` with ``nextPageToken``. The API key goes in
the ``key`` query parameter and is never written to errors or logs.

SKU fields read: ``skuId``, ``description``, ``category`` (``resourceFamily``,
``resourceGroup``, ``usageType``), ``serviceRegions``, and the last entry of ``pricingInfo``
(``effectiveTime`` and ``pricingExpression`` with ``usageUnit`` and ``tieredRates``; a
rate's price is ``units`` plus ``nanos`` billionths). ``usageType`` ``OnDemand`` becomes
on-demand, and so does ``Preemptible``: a Spot price is paid by the hour with no promise, and its
description starts with ``Spot Preemptible``, which keeps it apart from the standard one.
``Commit1Yr``/``Commit3Yr`` become reserved; other usage types are skipped. One row is written
per region in ``serviceRegions``, and ``regionCount`` keeps how many there are: a price for one
region wins over the one for its part of the world. Prices filed under ``global`` or under a
multi-region (``us``, ``eur4``) are always read, whatever regions are asked for: a stack in any
region may store data there.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PoliteHttp, PricePart, PriceRow, require_https
from stackweight.pricing.fetchers.jsonpages import decode_json_object, text
from stackweight.pricing.source import Term

DEFAULT_BASE_URL: Final = "https://cloudbilling.googleapis.com/v1"
_NANOS: Final = Decimal(10) ** 9
_TERMS: Final[dict[str, Term]] = {
    "OnDemand": "on_demand",
    "Preemptible": "on_demand",
    "Commit1Yr": "reserved",
    "Commit3Yr": "reserved",
}


class GcpCatalogFetcher:
    """Pages through the GCP Cloud Billing Catalog API.

    Args:
        client: The HTTP client.
        api_key: A Google Cloud API key allowed to call the Cloud Billing API.
        base_url: The API base; tests and mirrors may change it.
        http: Optional pre-built :class:`PoliteHttp`; built from ``client`` when omitted.

    Attributes:
        problems: What the last fetch had to leave out, in words for the reader.

    Raises:
        FetchError: When ``api_key`` is empty or ``base_url`` is not HTTPS.
    """

    provider: Final = "gcp"  # pylint: disable=invalid-name  # PriceFetcher protocol name

    def __init__(
        self,
        client: httpx.Client,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        http: PoliteHttp | None = None,
    ) -> None:
        """Keep the client and key; nothing is fetched until :meth:`fetch`."""
        if not api_key.strip():
            msg = "the GCP price fetcher needs an API key (GCP_PRICING_API_KEY)"
            raise FetchError(msg)
        self._key = api_key
        self._base = require_https(base_url).rstrip("/")
        self._http = http or PoliteHttp(client)
        self.problems: list[str] = []
        self._listed: dict[str, str] | None = None

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield every USD price row of ``services`` in ``regions`` (all when ``None``).

        A service that Google does not list, because it was renamed or misspelt, is named in
        ``problems`` and the others are still read: one name must not leave every price out.

        Raises:
            FetchError: When Google lists none of the requested services, or a page fails after
                retries (``resume_from`` holds ``<service id>:<page token>``).
        """
        ids = self._service_ids(services)
        for name in sorted(ids):
            yield from self.resume(ids[name], name, regions)

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        """Return the one piece that holds ``service``; a read goes on at the page it stopped at.

        Raises:
            FetchError: When the list of services cannot be read, or Google does not list
                ``service``.
        """
        if self._listed is None:
            self._listed = self._all_service_ids()
        service_id = self._listed.get(service)
        if service_id is None:
            msg = f"GCP services not found in the billing catalog: {service}"
            raise FetchError(msg)

        def read(resume_from: str | None) -> Iterator[PriceRow]:
            token = (resume_from or "").partition(":")[2] or None
            return self.resume(service_id, service, regions, token)

        return [PricePart(service, None, read, resumable=True)]

    def resume(
        self,
        service_id: str,
        service: str,
        regions: set[str] | None,
        page_token: str | None = None,
    ) -> Iterator[PriceRow]:
        """Yield the rows of one service from ``page_token`` on (the first page when ``None``).

        Raises:
            FetchError: When a page fails or the page tokens loop.
        """
        seen: set[str] = set()
        token = page_token or None
        while True:
            params = {"key": self._key, "currencyCode": "USD"}
            if token is not None:
                if token in seen:
                    msg = "the GCP price list returned a page token it had already returned"
                    raise FetchError(msg)
                seen.add(token)
                params["pageToken"] = token
            try:
                page = decode_json_object(
                    self._http.get(f"{self._base}/services/{service_id}/skus", params),
                    "GCP SKU page",
                )
            except FetchError as exc:
                where = f"{service_id}:{token or ''}"
                raise FetchError(str(exc), resume_from=where) from exc
            for sku in _list(page, "skus"):
                yield from _rows(sku, service, regions)
            token = text(page.get("nextPageToken")) or None
            if token is None:
                return

    def _service_ids(self, services: set[str]) -> dict[str, str]:
        listed = self._all_service_ids()
        found = {name: listed[name] for name in services if name in listed}
        missing = sorted(services - found.keys())
        if missing:
            msg = f"GCP services not found in the billing catalog: {', '.join(missing)}"
            if not found:
                raise FetchError(msg)
            self.problems.append(msg)
        return found

    def _all_service_ids(self) -> dict[str, str]:
        """Return the id of every service Google lists, by its name and by the id itself."""
        found: dict[str, str] = {}
        token: str | None = None
        seen: set[str] = set()
        while True:
            params = {"key": self._key, "pageSize": "5000"}
            if token is not None:
                seen.add(token)
                params["pageToken"] = token
            page = decode_json_object(
                self._http.get(f"{self._base}/services", params), "GCP service list"
            )
            for entry in _list(page, "services"):
                service_id = text(entry.get("serviceId"))
                for name in (text(entry.get("displayName")), service_id):
                    if name and service_id:
                        found.setdefault(name, service_id)
            next_token = text(page.get("nextPageToken"))
            if not next_token or next_token in seen:
                break
            token = next_token
        return found


def _list(page: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = page.get(key, [])
    if not isinstance(value, list):
        msg = f"GCP answer has no {key} list"
        raise FetchError(msg)
    return [v for v in value if isinstance(v, dict)]


def _rows(sku: dict[str, Any], service: str, regions: set[str] | None) -> Iterator[PriceRow]:
    sku_id = text(sku.get("skuId"))
    try:
        category = sku.get("category") or {}
        term = _TERMS.get(text(category.get("usageType")))
        infos = sku.get("pricingInfo") or []
        if term is None or not infos:
            return
        info = infos[-1]
        expression = info["pricingExpression"]
        effective = date.fromisoformat(text(info.get("effectiveTime"))[:10])
        tiers = [
            (_amount(rate.get("startUsageAmount", 0)), _price(rate["unitPrice"]))
            for rate in expression.get("tieredRates") or []
        ]
        attributes = {
            "skuId": sku_id,
            "description": text(sku.get("description")).strip(),
            "resourceFamily": text(category.get("resourceFamily")),
            "resourceGroup": text(category.get("resourceGroup")),
            "usageType": text(category.get("usageType")),
            "usageUnitDescription": text(expression.get("usageUnitDescription")),
            "regionCount": str(len(sku.get("serviceRegions") or [])),
        }
        attributes = {k: v for k, v in attributes.items() if v}
        rows: list[PriceRow] = []
        for region in sorted({text(r) for r in sku.get("serviceRegions") or []}):
            if regions is not None and region not in regions and "-" in region:
                continue
            rows.extend(
                PriceRow(
                    provider="gcp",
                    service=service,
                    sku=sku_id,
                    region=region,
                    unit=text(expression.get("usageUnit")),
                    usd_per_unit=price,
                    tier_start=start,
                    term=term,
                    attributes=attributes,
                    effective_from=effective,
                )
                for start, price in tiers
            )
    except (InvalidOperation, ValueError, TypeError, KeyError, AttributeError) as exc:
        msg = f"GCP SKU {sku_id!r} cannot be read"
        raise FetchError(msg) from exc
    yield from rows


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int | str):
        msg = f"not a number: {value!r}"
        raise ValueError(msg)
    return Decimal(value)


def _price(unit_price: dict[str, Any]) -> Decimal:
    if unit_price.get("currencyCode", "USD") != "USD":
        msg = "price is not in USD"
        raise ValueError(msg)
    return _amount(unit_price.get("units", "0")) + _amount(unit_price.get("nanos", 0)) / _NANOS
