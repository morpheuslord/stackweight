"""The price list services the catalog reads, per provider.

Kept apart from the snapshot loader so the scheduler can ask without importing it.
"""

from __future__ import annotations

from stackweight.catalog import Catalog


def catalog_services(catalog: Catalog, provider: str) -> set[str]:
    """Return the price list services the catalog reads for ``provider``."""
    services = {
        component.price.service
        for model in catalog.cost_models()
        if model.provider == provider
        for component in model.components
    }
    services |= {
        component.price.service
        for rule in catalog.hidden_rules(provider)
        for component in rule.components
    }
    return services
