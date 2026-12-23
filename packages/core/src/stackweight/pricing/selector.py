"""How a cost component names the price it needs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PriceSelector(BaseModel):
    """The price a cost component needs, as written in the catalog.

    The region is not part of the selector: it always comes from the resource, and the price
    source never answers with another region's prices.

    Attributes:
        service: The provider's service code, such as ``AmazonEC2`` or ``Virtual Machines``.
        filters: Price attributes that must match. A key such as ``usagetype_suffix``,
            ``usagetype_isuffix`` (ignoring case), ``usagetype_prefix``, ``usagetype_contains``
            or ``usagetype_not_contains`` matches the end, start, a part or the absence of a
            part of the ``usagetype`` attribute when no attribute has that exact name (see
            :func:`stackweight.pricing.matcher.filters_match`).
        unit: The provider's unit the price must be in, such as ``Hrs``; ``None`` accepts any.
        term: The purchase term.
        tie_break: Attribute names used in order when several SKUs match; the lowest value
            wins.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    unit: str | None = None
    term: Literal["on_demand", "reserved", "savings_plan"] = "on_demand"
    tie_break: list[str] = []
