"""The price source interface and the values it exchanges.

Callers (the estimate engine, the server) depend on :class:`PriceSource`. The server backs it
with PostgreSQL; tests use a fixture source; the CLI can back it with a snapshot file.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, model_validator

from stackweight.pricing.money import NonNegativeAmount

type Term = Literal["on_demand", "reserved", "savings_plan"]


class PriceQuery(BaseModel):
    """A lookup for prices of one service in exactly one region.

    Attributes:
        provider: ``aws``, ``azure`` or ``gcp``.
        service: The provider's service code.
        region: The provider's region code. Sources never fall back to another region.
        unit: The unit prices must be in; ``None`` accepts any.
        filters: Attribute filters, matched as :func:`~stackweight.pricing.matcher.filters_match`
            describes.
        term: The purchase term.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    service: str
    region: str
    unit: str | None
    filters: dict[str, str]
    term: Term


class PricePoint(BaseModel):
    """One price (or one tier of a tiered price) from a snapshot.

    Points with the same ``sku`` and ``unit`` are tiers of one price. ``tier_end`` is
    exclusive; ``None`` means open-ended, or "up to the next tier's start" when a later tier
    exists.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    sku: str
    usd_per_unit: NonNegativeAmount
    unit: str
    tier_start: NonNegativeAmount = Decimal(0)
    tier_end: NonNegativeAmount | None = None
    attributes: dict[str, str]
    snapshot_id: str

    @model_validator(mode="after")
    def _tier_bounds_ordered(self) -> Self:
        if self.tier_end is not None and self.tier_end <= self.tier_start:
            msg = f"tier_end {self.tier_end} must be greater than tier_start {self.tier_start}"
            raise ValueError(msg)
        return self


class InstanceSpec(BaseModel):
    """Published size of a machine type, used by the load engine for capacity."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vcpu: int
    memory_gib: float
    network_gbps: float | None
    ebs_mbps: float | None


class PriceSelection(BaseModel):
    """The price picked for a component.

    Attributes:
        tiers: The chosen price's tiers in order; one entry unless the price is tiered.
        alternatives: SKUs that also matched but were not chosen, sorted.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tiers: list[PricePoint]
    alternatives: list[str]


class PriceSource(Protocol):
    """Where prices come from."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Return every price matching ``query`` in the query's region, or an empty list.

        Implementations must not return prices from any other region.
        """
        ...

    def snapshot_id(self, provider: str) -> str:
        """Return the id of the snapshot that answers queries for ``provider``."""
        ...

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the published size of ``instance_type`` in ``region``, or ``None``."""
        ...


@runtime_checkable
class ServiceLister(Protocol):
    """A price source that can say which services it has prices of."""

    def has_service(self, provider: str, service: str | None) -> bool:
        """Return whether there is any price of ``service``, or of the provider for ``None``."""
        ...


@runtime_checkable
class ValueLister(Protocol):
    """A price source that can also list the distinct values of one price attribute."""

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
        """Return the distinct values of ``key`` in rows that match, sorted, at most ``limit``.

        ``key`` ``region`` lists regions; ``region`` keeps only that region's rows.
        """
        ...
