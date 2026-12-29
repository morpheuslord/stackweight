"""The file that proves a price correction, and the checks it has to pass.

A correction never holds a price that Stackweight would use: the fix itself goes in the catalog or
the engine, for everybody. The file beside it says what was wrong, what the provider says, and
which rows of the official list the right figure comes from, and it stays as a test. The format
is described in ``docs/catalog/fix-a-price.md``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final
from urllib.parse import urlsplit

import yaml
from pydantic import ConfigDict, Field, ValidationError, field_validator

from stackweight.catalog import Catalog
from stackweight.estimate.files import exact_decimals, validation_problems
from stackweight.estimate.model import Estimate, LineItem
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.providers import provider_label
from stackweight.reports.case import Case, CaseError, estimate_case, read_yaml
from stackweight.reports.official import ReadRows, price_officially, rows_source
from stackweight.reports.private import private_details

__all__ = [
    "Correction",
    "CorrectionKind",
    "check_correction",
    "check_official",
    "is_own_page",
    "monthly_of",
    "read_correction",
    "same_amount",
    "write_correction",
]

_OWN_PAGES: Final = {
    "aws": ("aws.amazon.com", "docs.aws.amazon.com", "calculator.aws"),
    "azure": ("azure.microsoft.com", "learn.microsoft.com", "prices.azure.com"),
    "gcp": ("cloud.google.com", "docs.cloud.google.com", "firebase.google.com"),
    "cloudflare": ("cloudflare.com",),
    "vercel": ("vercel.com",),
    "netlify": ("netlify.com",),
    "supabase": ("supabase.com",),
    "neon": ("neon.tech", "neon.com"),
    "mongodbatlas": ("mongodb.com",),
    "upstash": ("upstash.com",),
}
"""Where each provider publishes its prices. An address is compared with these, never opened."""
_ADDRESS: Final = re.compile(r"https://[A-Za-z0-9._~/?#=&%+,:@-]{4,400}")
_CENT: Final = Decimal("0.0101")
_WITHIN: Final = Decimal("0.005")


class CorrectionKind(StrEnum):
    """What was wrong."""

    MATCH = "match"
    """The wrong row of the price list, or no row, was found."""
    UNIT = "unit"
    """The right price, for the wrong amount: GB for GiB, a thousand for one."""
    MODEL = "model"
    """A charge is missing, is too many, or is counted another way by the provider."""


class Correction(Case):
    """One corrected price, with what proves it.

    Attributes:
        report: The number of the issue it answers, if there is one.
        kind: What was wrong.
        source: The provider's own page with the price or the rule.
        read: The day the page was read.
        says: What the page says, in one or two sentences of your own.
        charge: The charge that was wrong, as the COMPONENT column names it; every charge of
            the case when left out.
        before: Dollars a month that Stackweight gave; ``null`` when it had no price.
        after: Dollars a month that are right.
        prices: Rows copied from the official price list, enough to price the case.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    report: int | None = Field(default=None, ge=1)
    kind: CorrectionKind
    source: str
    read: date
    says: str = Field(min_length=10, max_length=1_000)
    charge: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.:-]{0,80}$")
    before: Decimal | None
    after: Decimal = Field(ge=0)
    prices: list[PriceRow] = Field(max_length=60)

    @field_validator("source")
    @classmethod
    def _is_address(cls, source: str) -> str:
        if not _ADDRESS.fullmatch(source):
            msg = "must be an https:// address"
            raise ValueError(msg)
        return source


def is_own_page(provider: str, address: str) -> bool:
    """Whether an address is one of the provider's own pages."""
    address = address.strip()
    if not _ADDRESS.fullmatch(address):
        return False
    try:
        parts = urlsplit(address)
        host = (parts.hostname or "").lower()
        odd = parts.port is not None or "@" in parts.netloc
    except ValueError:
        return False
    own = _OWN_PAGES.get(provider, ())
    return not odd and any(host == name or host.endswith(f".{name}") for name in own)


def same_amount(one: Decimal, other: Decimal) -> bool:
    """Whether two monthly amounts are the same but for rounding: half a percent, or a cent."""
    return abs(one - other) <= max(abs(other) * _WITHIN, _CENT)


def monthly_of(items: Iterable[LineItem], charge: str | None) -> Decimal | None:
    """Return what the charges come to in a month, or ``None`` when one of them has no price."""
    chosen = [i for i in items if charge is None or charge in (i.component_id, i.rule_id)]
    if not chosen or any(i.monthly_usd is None for i in chosen):
        return None
    return sum((i.monthly_usd or Decimal(0) for i in chosen), Decimal(0))


def read_correction(text: str) -> Correction:
    """Read a correction file.

    Raises:
        CaseError: When a field is missing or wrong, or the file holds private details.
    """
    if len(text) > 200_000:
        msg = "the file is longer than 200,000 characters"
        raise CaseError(msg)
    data = read_yaml(text, "the file", longest=200_000)
    if not isinstance(data, dict):
        msg = "the file must have one field on each line, such as kind: match"
        raise CaseError(msg)
    if "prices" in data and isinstance(data["prices"], list):
        shared = {"provider": _provider_of(data), "effective_from": data.get("read")}
        data["prices"] = [{**shared, **r} if isinstance(r, dict) else r for r in data["prices"]]
    try:
        found = Correction.model_validate(exact_decimals(data))
    except ValidationError as exc:
        raise CaseError(validation_problems(exc)[:600]) from None
    if not is_own_page(found.provider, found.source):
        msg = f"source: must be a page of {provider_label(found.provider)} itself"
        raise CaseError(msg)
    if private := private_details(text):
        msg = f"the file seems to hold {', '.join(private)}; take it out"
        raise CaseError(msg)
    return found


def _provider_of(data: dict[Any, Any]) -> str:
    stack = data.get("stack")
    try:
        return Case(region=None, stack=stack).provider if isinstance(stack, dict) else ""
    except ValidationError:
        return ""


def _row(row: PriceRow) -> dict[str, Any]:
    data = row.model_dump(mode="json", exclude={"provider", "effective_from"})
    if row.tier_end is None and not row.tier_start:
        data = {k: v for k, v in data.items() if k not in ("tier_start", "tier_end")}
    return data


def write_correction(correction: Correction) -> str:
    """Return a correction as the text of its file."""
    data = correction.model_dump(mode="json", exclude={"prices"}, exclude_defaults=True)
    data["before"] = correction.model_dump(mode="json")["before"]
    data["prices"] = [_row(row) for row in correction.prices]
    return yaml.safe_dump(data, sort_keys=False, width=96, allow_unicode=False)


def _said(amount: Decimal | None) -> str:
    return "no price" if amount is None else f"${amount:.4f}".rstrip("0").rstrip(".")


def _problem(
    estimate: Estimate, charge: str | None, wanted: Decimal | None, what: str
) -> str | None:
    now = monthly_of(estimate.line_items, charge)
    if now is None or wanted is None:
        if now is wanted:
            return None
    elif same_amount(now, wanted):
        return None
    lines = "; ".join(
        f"{i.component_id} {_said(i.monthly_usd)}" + (f" ({i.reason})" if i.reason else "")
        for i in estimate.line_items
    )
    return f"{what} gives {_said(now)} a month, not {_said(wanted)}: {lines or 'no charge'}"


def check_correction(
    correction: Correction, catalog: Catalog, *, uncorrected: bool = False
) -> list[str]:
    """Return what is wrong with a correction, going by the rows in its file.

    Args:
        correction: The correction.
        catalog: The catalog to price it with.
        uncorrected: Whether this is the version without the fix, which has to give the wrong
            figure that the file names.
    """
    if correction.before is not None and same_amount(correction.before, correction.after):
        return ["before and after are the same amount, so nothing is corrected"]
    prices = rows_source(correction.prices, "correction")
    estimate = estimate_case(correction, catalog, prices)
    wanted, what = (
        (correction.before, "the version without the fix")
        if uncorrected
        else (correction.after, "this version")
    )
    wrong = _problem(estimate, correction.charge, wanted, what)
    return [wrong] if wrong else []


def check_official(correction: Correction, catalog: Catalog, read: ReadRows) -> list[str]:
    """Return where a correction differs from the official price list as it is today.

    Raises:
        PricingError: When the list cannot be read.
    """
    by_price: dict[tuple[str, str, Decimal], set[Decimal]] = {}
    asked = {(row.service, row.sku) for row in correction.prices}

    def noted(provider: str, services: set[str], regions: set[str] | None) -> Iterable[PriceRow]:
        for row in read(provider, services, regions):
            if (row.service, row.sku) in asked:
                key = (row.service, row.sku, row.tier_start)
                by_price.setdefault(key, set()).add(row.usd_per_unit)
            yield row

    official = price_officially(correction, catalog, noted)
    problems = _rows_that_differ(correction.prices, by_price)
    wrong = _problem(
        official.estimate, correction.charge, correction.after, "the whole official list"
    )
    return [*problems, *([wrong] if wrong else [])]


def _rows_that_differ(
    rows: Sequence[PriceRow], official: dict[tuple[str, str, Decimal], set[Decimal]]
) -> list[str]:
    out = []
    for row in rows:
        found = official.get((row.service, row.sku, row.tier_start))
        if found is None:
            out.append(f"{row.sku[:80]} is not in the official list for {row.region[:40]}")
        elif row.usd_per_unit not in found:
            now = ", ".join(str(p.normalize()) for p in sorted(found))
            out.append(f"{row.sku[:80]} costs {now} in the official list, not {row.usd_per_unit}")
    return out
