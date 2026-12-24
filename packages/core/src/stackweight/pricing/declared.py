"""Prices written in the load definitions, answered like any other price.

A service without a price list a program can read (Snowflake, Stripe, a private contract) has
its price in the definitions. The catalog's ``outside_service`` cost model puts that figure in
the lookup itself, and :class:`DeclaredPrices` hands it back; every other lookup goes to the
real price source.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Final

from stackweight.pricing.source import (
    InstanceSpec,
    PricePoint,
    PriceQuery,
    PriceSource,
    ValueLister,
)

__all__ = ["DECLARED_SERVICE", "DECLARED_SNAPSHOT", "DeclaredPrices"]

DECLARED_SERVICE: Final = "Declared"
"""The service code of prices that come from the definitions."""
DECLARED_SNAPSHOT: Final = "definitions"
"""The snapshot id shown for them."""


class DeclaredPrices:
    """A price source that also answers for prices written in the definitions."""

    def __init__(self, prices: PriceSource) -> None:
        """Wrap ``prices``."""
        self._prices = prices

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Return the declared price the query carries, or what the wrapped source finds."""
        if query.service != DECLARED_SERVICE:
            return self._prices.find(query)
        try:
            usd = Decimal(query.filters["usd"])
        except (KeyError, InvalidOperation):
            return []
        return [
            PricePoint(
                sku=f"declared-{query.unit or 'unit'}",
                usd_per_unit=usd,
                unit=query.unit or "unit",
                attributes=dict(query.filters),
                snapshot_id=DECLARED_SNAPSHOT,
            )
        ]

    def snapshot_id(self, provider: str) -> str:
        """Return the wrapped source's snapshot id for ``provider``."""
        return self._prices.snapshot_id(provider)

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the wrapped source's machine size."""
        return self._prices.instance_spec(provider, instance_type, region)

    def attribute_values(
        self,
        provider: str,
        service: str,
        key: str,
        *,
        region: str | None,
        filters: Mapping[str, str],
        limit: int,
    ) -> list[str]:
        """Return the wrapped source's attribute values, or none when it cannot list them."""
        if not isinstance(self._prices, ValueLister):
            return []
        return self._prices.attribute_values(
            provider, service, key, region=region, filters=filters, limit=limit
        )
