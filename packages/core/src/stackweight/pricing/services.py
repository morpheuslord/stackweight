"""The price list services an installation needs, per provider."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from stackweight.catalog.loader import Catalog

__all__ = ["SAVINGS_PLANS", "needed_services"]

SAVINGS_PLANS: Final = "AWSComputeSavingsPlan"
"""The name AWS gives the offer file of Compute Savings Plans, and the service they go under."""


def needed_services(catalog: Catalog, provider: str) -> set[str]:
    """Return the services the catalog's cost models, its rules and commitments read."""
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
    if provider == "aws" and services:
        services.add(SAVINGS_PLANS)
    return services
