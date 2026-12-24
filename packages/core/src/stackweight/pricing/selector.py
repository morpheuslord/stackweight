"""How a cost component names the price it needs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PriceSelector(BaseModel):
    """The price a cost component needs, as written in the catalog.

    The region normally comes from the resource, and the price source never answers with
    another region's prices. ``region`` is set only for platforms that run in a cloud region
    but charge one price everywhere.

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
        region: ``global`` when the provider's price is the same in every region, so the
            resource's own region (known or not) does not matter.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    unit: str | None = None
    term: Literal["on_demand", "reserved", "savings_plan"] = "on_demand"
    tie_break: list[str] = []
    region: Literal["global"] | None = None
