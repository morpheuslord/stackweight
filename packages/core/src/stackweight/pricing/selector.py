"""How a cost component names the price it needs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PriceSelector(BaseModel):
    """The price a cost component needs, as written in the catalog.

    The region normally comes from the resource, and the price source never answers with
    another region's prices. ``region`` is set only for prices the provider does not file
    under a region.

    Attributes:
        service: The provider's service code, such as ``AmazonEC2`` or ``Virtual Machines``.
        filters: Price attributes that must match. A key such as ``usagetype_suffix``,
            ``usagetype_isuffix`` (ignoring case), ``usagetype_prefix``, ``usagetype_contains``
            ``usagetype_name`` (the whole name after the region code) or
            ``usagetype_not_contains`` matches the end, start, a part or the absence of a
            part of the ``usagetype`` attribute when no attribute has that exact name (see
            :func:`stackweight.pricing.matcher.filters_match`).
        unit: The provider's unit the price must be in, such as ``Hrs``; ``None`` accepts any.
        term: The purchase term.
        tie_break: Attribute names used in order when several SKUs match; the lowest value
            wins.
        region: The place the provider files the price under when it is not the resource's own
            region: ``global`` when it is the same everywhere, ``aws-other`` for AWS prices
            outside its regions (Route 53 hosted zones), ``Global`` and ``Zone 1`` for Azure's.
            The resource's own region (known or not) then does not matter. In the catalog it may
            hold ``${...}`` templates, as filters do, for a place that the code gives: an
            ExpressRoute circuit is filed under the billing zone of its peering location, a
            Google resource under its ``location``, a copy under the region it goes to.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    unit: str | None = None
    term: Literal["on_demand", "reserved", "savings_plan"] = "on_demand"
    tie_break: list[str] = []
    region: str | None = Field(default=None, min_length=1, max_length=400)
