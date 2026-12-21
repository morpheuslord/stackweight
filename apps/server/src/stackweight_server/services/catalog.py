"""Allowed values for a resource attribute, for the inspector's pickers.

Values come from the active price snapshot: a cost model component whose price filter takes
the attribute as is (``instanceType: "${attrs.instance_type}"``) names the price attribute to
list, and its other fixed filters narrow the rows (``productFamily: Compute Instance``).
``region`` lists the regions that have prices for the type's services. Attributes that no
filter takes directly have no list; the answer says so instead of guessing.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Final

from stackweight.catalog.schema import CostModel
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.pricing.pg_source import NO_SNAPSHOT, PgPriceSource
from stackweight_server.problems import UnprocessableProblem
from stackweight_server.services.context import ServiceContext

MAX_OPTIONS: Final = 1000
_DIRECT: Final = re.compile(r"^\$\{attrs\.([A-Za-z_][A-Za-z0-9_]*)\}$")


@dataclass(frozen=True, slots=True)
class PriceLookup:
    """Where one attribute's values are listed in the price table.

    Attributes:
        service: The service code.
        key: The price attribute, or ``region``.
        filters: The component's fixed filters.
    """

    service: str
    key: str
    filters: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AttributeOptions:
    """The allowed values of one attribute.

    Attributes:
        values: The values, sorted; empty when none are known.
        snapshot_id: The price snapshot they come from, when any.
        reason: Why there are no values, when there are none.
        truncated: Whether more values exist than were returned.
    """

    values: list[str]
    snapshot_id: str | None = None
    reason: str | None = None
    truncated: bool = False


def price_lookups(model: CostModel, attribute: str) -> list[PriceLookup]:
    """Return where the values of ``attribute`` of ``model``'s type can be listed."""
    out: list[PriceLookup] = []
    seen: set[tuple[str, str]] = set()
    for component in model.components:
        selector = component.price
        fixed = {k: v for k, v in selector.filters.items() if "${" not in v}
        if attribute == "region":
            keys = ["region"]
        else:
            keys = [
                key
                for key, value in selector.filters.items()
                if (match := _DIRECT.match(value)) and match.group(1) == attribute
            ]
        for key in keys:
            if (selector.service, key) in seen:
                continue
            seen.add((selector.service, key))
            out.append(PriceLookup(selector.service, key, fixed if key != "region" else {}))
    return out


def _list(
    dsn: str, provider: str, lookups: list[PriceLookup], region: str | None
) -> AttributeOptions:
    source = PgPriceSource(dsn)
    try:
        snapshot = source.snapshot_id(provider)
        if snapshot == NO_SNAPSHOT:
            return AttributeOptions([], reason=f"no active {provider} price snapshot")
        values: set[str] = set()
        for lookup in lookups:
            values.update(
                source.attribute_values(
                    provider,
                    lookup.service,
                    lookup.key,
                    region=region if lookup.key != "region" else None,
                    filters=lookup.filters,
                    limit=MAX_OPTIONS + 1,
                )
            )
    finally:
        source.close()
    ordered = sorted(values)
    return AttributeOptions(
        ordered[:MAX_OPTIONS],
        snapshot_id=snapshot,
        reason=None if ordered else "the price snapshot has no rows for this attribute",
        truncated=len(ordered) > MAX_OPTIONS,
    )


class CatalogService:
    """Catalog endpoints for signed-in users.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def options(
        self, provider: str, type_: str, attribute: str, region: str | None
    ) -> AttributeOptions:
        """Return the allowed values of ``attribute`` for resources of ``type_``.

        Raises:
            UnprocessableProblem: ``type_`` belongs to another provider.
        """
        _ = self.ctx.user_id
        model = builtin_catalog().cost_model(type_)
        if model is None:
            return AttributeOptions([], reason=f"the catalog has no cost model for {type_}")
        if model.provider != provider:
            raise UnprocessableProblem(f"{type_} is a {model.provider} type, not {provider}.")
        lookups = price_lookups(model, attribute)
        if not lookups:
            return AttributeOptions(
                [], reason=f"no price attribute lists the values of {attribute}"
            )
        dsn = self.ctx.services.settings.database_url_sync
        return await asyncio.to_thread(_list, dsn, provider, lookups, region)
