"""Project pricing settings: discounts, commitments, free allowances, the range and currency.

Each adjustment is a line item of its own, so the estimate always shows what was taken off
and why. Adjustments change no other line item, with one exception: where a free allowance
replaces a free first tier the price list already holds, the lines it applies to show the
price before the allowance (see :mod:`stackweight.estimate.account`).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stackweight.pricing.money import NonNegativeAmount

__all__ = ["Commitment", "DisplayCurrency", "PricingAdjustments", "multiplier"]

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_HUNDRED = Decimal(100)


def _percentage(value: Decimal) -> Decimal:
    if value > _HUNDRED:
        msg = f"a percentage must be between 0 and 100, got {value}"
        raise ValueError(msg)
    return value


class Commitment(BaseModel):
    """A savings plan or reserved capacity that covers part of a provider's compute.

    Attributes:
        provider: ``aws``, ``azure`` or ``gcp``.
        kind: ``savings_plan`` or ``reserved``.
        coverage_pct: The percentage (0 to 100) of eligible compute hours covered.
        term_years: 1 or 3.
        payment: How the commitment is paid.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["aws", "azure", "gcp"]
    kind: Literal["savings_plan", "reserved"]
    coverage_pct: NonNegativeAmount
    term_years: Literal[1, 3]
    payment: Literal["no_upfront", "partial_upfront", "all_upfront"]

    @field_validator("coverage_pct")
    @classmethod
    def _pct(cls, value: Decimal) -> Decimal:
        return _percentage(value)


class DisplayCurrency(BaseModel):
    """A currency to show totals in, at a manual exchange rate.

    Attributes:
        code: ISO 4217 code, such as ``EUR``.
        usd_rate: Units of the currency per US dollar.
        rate_date: The day the rate applies to.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    usd_rate: NonNegativeAmount
    rate_date: date

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        if not _CURRENCY.match(value):
            msg = f"currency code must be three capital letters, got {value!r}"
            raise ValueError(msg)
        return value

    @field_validator("usd_rate")
    @classmethod
    def _rate(cls, value: Decimal) -> Decimal:
        if value == 0:
            msg = "usd_rate must be greater than zero"
            raise ValueError(msg)
        return value


class PricingAdjustments(BaseModel):
    """A project's pricing settings.

    Attributes:
        discount_pct: Percentage off per provider (0 to 100), applied after commitments.
        commitments: Savings plans or reserved capacity, at most one per provider and kind.
        range_low: Usage multiplier for the low end of the range.
        range_high: Usage multiplier for the high end of the range.
        display: The display currency, if any.
        free_allowances: Subtract the providers' always-free monthly allowances (CloudFront's
            first 1 TB, the first 100 GB of internet egress and so on), each once per
            account. Turn off for an account whose allowance is already used elsewhere.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    discount_pct: dict[str, NonNegativeAmount] = {}
    commitments: list[Commitment] = []
    range_low: float = Field(default=0.7, ge=0)
    range_high: float = Field(default=1.5, ge=0)
    display: DisplayCurrency | None = None
    free_allowances: bool = True

    @field_validator("discount_pct")
    @classmethod
    def _discounts(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        for amount in value.values():
            _percentage(amount)
        return value

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.range_low > self.range_high:
            msg = "range_low must not be greater than range_high"
            raise ValueError(msg)
        seen: set[tuple[str, str]] = set()
        covered: dict[str, Decimal] = {}
        for c in self.commitments:
            if (c.provider, c.kind) in seen:
                msg = f"more than one {c.kind} commitment for {c.provider}"
                raise ValueError(msg)
            seen.add((c.provider, c.kind))
            covered[c.provider] = covered.get(c.provider, Decimal(0)) + c.coverage_pct
            if covered[c.provider] > _HUNDRED:
                msg = f"commitments for {c.provider} cover more than 100 percent"
                raise ValueError(msg)
        return self


def multiplier(value: float) -> Decimal:
    """Return a range multiplier as an exact ``Decimal`` of its shortest decimal form."""
    return Decimal(repr(value))
