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

from stackweight.estimate.own_prices import OwnPrice
from stackweight.pricing.money import NonNegativeAmount
from stackweight.units import HOURS_PER_MONTH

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
        discount_pct: The percentage the commitment takes off, from the provider's console or
            pricing page. With it the price list is not asked: the way to enter a plan whose
            rates no price list holds, such as an AWS Savings Plan or a Google Cloud flexible
            commitment, or a rate of your own agreement.
        used_pct: The percentage of the commitment that is used: 100 unless set, and above 0. A
            commitment is paid for in every hour of its term, so what nights, weekends and a
            smaller fleet leave unused is on the bill as well, at the committed rate.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["aws", "azure", "gcp"]
    kind: Literal["savings_plan", "reserved"]
    coverage_pct: NonNegativeAmount
    term_years: Literal[1, 3]
    payment: Literal["no_upfront", "partial_upfront", "all_upfront"] = "no_upfront"
    discount_pct: NonNegativeAmount | None = None
    used_pct: NonNegativeAmount = _HUNDRED

    @field_validator("used_pct")
    @classmethod
    def _used(cls, value: Decimal) -> Decimal:
        if value == 0:
            msg = "used_pct must be above 0; a commitment nothing uses covers nothing"
            raise ValueError(msg)
        return _percentage(value)

    @field_validator("coverage_pct", "discount_pct")
    @classmethod
    def _pct(cls, value: Decimal | None) -> Decimal | None:
        return None if value is None else _percentage(value)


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
        credits_usd: Dollars of credit each provider's bill gets this month: the promotional
            credit of a new account, or one from a support or startup programme. The person
            says how much falls in the month, because a credit ends when it is used up or its
            date passes. It pays for what is left after every discount, never more.
        range_low: Usage multiplier for the low end of the range.
        range_high: Usage multiplier for the high end of the range.
        display: The display currency, if any.
        free_allowances: Subtract the providers' always-free monthly allowances (CloudFront's
            first 1 TB, the first 100 GB of internet egress and so on), each once per
            account. Turn off for an account whose allowance is already used elsewhere.
        month_hours: Hours the stack runs in the month: 730, the average month, unless set. Use
            672 to 744 for one calendar month, or fewer for a stack that is switched off at
            night. Everything billed by the hour follows it; usage figures and what is billed
            by the month (storage, a key, a zone) stay as given.
        worked_out_usage: Work out the usage figures nobody gave from the stack and its load
            (see :mod:`stackweight.estimate.worked_out`). Without it, their charges have no
            price until someone gives the figure.
        own_prices: Prices a person entered (see :mod:`stackweight.estimate.own_prices`).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    discount_pct: dict[str, NonNegativeAmount] = {}
    commitments: list[Commitment] = []
    credits_usd: dict[str, NonNegativeAmount] = {}
    range_low: float = Field(default=0.7, ge=0)
    range_high: float = Field(default=1.5, ge=0)
    display: DisplayCurrency | None = None
    free_allowances: bool = True
    worked_out_usage: bool = True
    month_hours: int = Field(default=HOURS_PER_MONTH, ge=1, le=744)
    own_prices: list[OwnPrice] = Field(default=[], max_length=500)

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
        entered = [price.applies_to for price in self.own_prices]
        if twice := next((what for what in entered if entered.count(what) > 1), None):
            msg = f"more than one own price for {' '.join(part for part in twice if part)}"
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
