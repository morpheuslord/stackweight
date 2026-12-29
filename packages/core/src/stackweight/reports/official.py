"""Read from a provider's official price list what a case needs, and nothing more.

A first pass prices the case without prices and notes what was asked for. Those services are read
for the case's region, and the case is priced again until it asks for nothing new. The
addresses come from the price fetchers alone: no address of a report is ever used.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Final

from stackweight.catalog import Catalog
from stackweight.estimate.model import Estimate
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery
from stackweight.providers import region_code
from stackweight.reports.case import Case, estimate_case

__all__ = ["Official", "ReadRows", "price_officially", "rows_source"]

type ReadRows = Callable[[str, set[str], set[str] | None], Iterable[PriceRow]]
"""Reads the price rows of a provider's services in some regions."""

_MOST_PASSES: Final = 4
_MOST_ROWS: Final = 200
_KINDS: Final = ("productFamily", "productName", "resourceGroup")
"""What AWS, Azure and Google Cloud call the kind of product that a price is for."""
_FACTORS: Final = (1, 1_000, 10_000, 1_000_000)
"""Pages give some prices per thousand, ten thousand or million; lists often per one."""


class _Noting:
    """A price source that notes which services were asked for, and what it answered."""

    def __init__(self, prices: SnapshotPriceSource) -> None:
        self._prices = prices
        self.asked: set[tuple[str, str]] = set()
        self.given: dict[str, PriceRow] = {}

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Look a price up and note it."""
        self.asked.add((query.provider, query.service))
        found = self._prices.find(query)
        for point in found:
            self.given[f"{point.sku} {point.tier_start}"] = PriceRow(
                provider=query.provider,
                service=query.service,
                region=query.region,
                term=query.term,
                effective_from=date.today(),
                sku=point.sku,
                unit=point.unit,
                usd_per_unit=point.usd_per_unit,
                tier_start=point.tier_start,
                tier_end=point.tier_end,
                attributes=point.attributes,
            )
        return found

    def snapshot_id(self, provider: str) -> str:
        """Return the id of a provider's prices."""
        return self._prices.snapshot_id(provider)

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the size of a machine type."""
        return self._prices.instance_spec(provider, instance_type, region)


class Official:
    """A case priced with the official list.

    Attributes:
        estimate: The estimate.
        services: The services that were read, or that the case asked for.
        like: Rows of the list with the price that the report names.
    """

    def __init__(
        self, estimate: Estimate, services: list[str], like: list[PriceRow], given: list[PriceRow]
    ) -> None:
        """Keep the results."""
        self.estimate = estimate
        self.services = services
        self.like = like
        self._given = given

    def like_those_of(self, skus: Iterable[str]) -> list[PriceRow]:
        """Return the rows with the named price that could stand in for the prices of ``skus``.

        They have the same unit and are of the same kind of product. Without a price to compare
        with, every row with the named price counts.
        """
        used = self.rows_of(skus)
        if not used:
            return self.like
        kinds = {(row.unit, *(row.attributes.get(k) for k in _KINDS)) for row in used}
        return [r for r in self.like if (r.unit, *(r.attributes.get(k) for k in _KINDS)) in kinds]

    def rows_of(self, skus: Iterable[str]) -> list[PriceRow]:
        """Return the rows of the prices that the estimate used, every tier of them."""
        wanted = set(skus)
        return [row for row in self._given if row.sku in wanted]


def rows_source(rows: Iterable[PriceRow], source: str) -> SnapshotPriceSource:
    """Return a price source over rows in memory."""
    listed = list(rows)
    headers = {
        name: SnapshotHeader(
            provider=name,
            source=source,
            created_at=datetime.now(UTC),
            row_count=sum(1 for row in listed if row.provider == name),
            sha256_of_rows="0" * 64,
        )
        for name in {row.provider for row in listed}
    }
    return SnapshotPriceSource(headers, listed)


def _regions(case: Case) -> set[str] | None:
    return {region_code(case.provider, case.region)} if case.region else None


def _is_like(row: PriceRow, price: Decimal | None) -> bool:
    if not price or not row.usd_per_unit:
        return False
    return any(abs(row.usd_per_unit * f - price) <= price / 1000 for f in _FACTORS)


def price_officially(
    case: Case, catalog: Catalog, read: ReadRows, like: Decimal | None = None
) -> Official:
    """Price a case with rows read from the official list.

    Args:
        case: The case.
        catalog: The catalog to price it with.
        read: Reads price rows.
        like: A price for one unit to look for in what is read.

    Raises:
        CaseError: When the case cannot be priced as it is written.
        PricingError: When the list cannot be read.
    """
    rows: list[PriceRow] = []
    fetched: set[tuple[str, str]] = set()
    alike: list[PriceRow] = []

    def kept(provider: str, services: set[str]) -> Iterator[PriceRow]:
        for row in read(provider, services, _regions(case)):
            if row.term != "on_demand":
                continue
            if len(alike) < _MOST_ROWS and _is_like(row, like):
                alike.append(row)
            yield row

    prices = _Noting(rows_source((), "official price list"))
    estimate = estimate_case(case, catalog, prices)
    for _ in range(_MOST_PASSES):
        new = prices.asked - fetched
        if not new:
            break
        for provider in sorted({name for name, _ in new}):
            rows.extend(kept(provider, {service for name, service in new if name == provider}))
        fetched |= new
        prices = _Noting(rows_source(rows, "official price list"))
        estimate = estimate_case(case, catalog, prices)
    return Official(estimate, sorted({s for _, s in fetched}), alike, list(prices.given.values()))
