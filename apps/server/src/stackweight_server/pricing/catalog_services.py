"""The price list services the catalog reads, per provider.

Kept apart from the snapshot loader so the scheduler can ask without importing it.
"""

from __future__ import annotations

from stackweight.catalog import Catalog
from stackweight.pricing.services import needed_services


def catalog_services(catalog: Catalog, provider: str) -> set[str]:
    """Return the price list services the catalog reads for ``provider``."""
    return needed_services(catalog, provider)
