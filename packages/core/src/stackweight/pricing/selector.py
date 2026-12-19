"""How a cost component names the price it needs from a price snapshot."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PriceSelector(BaseModel):
    """The price-list attributes that identify one price.

    Attributes:
        service: The provider's service code, such as ``AmazonEC2``.
        filters: Price-list attribute names and the values they must have.
        unit: The provider's unit for the price, such as ``Hrs``; ``None`` accepts any.
        term: On-demand, reserved or savings plan pricing.
        tie_break: Attribute names used in order to pick one price when several match; the
            lowest value wins.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    unit: str | None = None
    term: Literal["on_demand", "reserved", "savings_plan"] = "on_demand"
    tie_break: list[str] = []
