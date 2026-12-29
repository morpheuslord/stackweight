"""Compare a report of a wrong price with the provider's official price list.

The answer is one of five:

- *Confirmed*: the provider charges for it, and Stackweight has no price.
- *Reproduced*: Stackweight gives the figure that the report names, and the provider's page says
  another. The list can have both, for two different things, so a person says which one fits the
  resource. The rows with the other price are shown.
- *Not reproduced*: the case gives another figure, or the right one by now.
- *Needs more*: something is missing from the report.
- *Needs a person*: the list can't be read, or does not have it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Final

from pydantic import ValidationError

from stackweight.catalog import Catalog
from stackweight.estimate.model import LineItem, UnpricedReason
from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.providers import PLATFORMS, provider_label, provider_of_type
from stackweight.reports.case import Case, CaseError, read_settings
from stackweight.reports.correction import (
    Correction,
    CorrectionKind,
    is_own_page,
    monthly_of,
    same_amount,
    write_correction,
)
from stackweight.reports.forms import (
    AMOUNT_WRONG,
    CHARGE_MISSING,
    CLOUDS,
    NO_PRICE,
    PER_MONTH,
    PER_UNIT,
    PRICE,
    UNIT_PRICE_WRONG,
    US_DOLLARS,
    number_of,
)
from stackweight.reports.official import Official, ReadRows, price_officially
from stackweight.reports.private import fenced, private_details, quoted

__all__ = ["MARK", "Answer", "Verdict", "check_price"]

MARK: Final = "<!-- stackweight report check -->"
"""Starts every comment, so that a later check replaces it."""
GUIDE: Final = "https://morpheuslord.github.io/stackweight/catalog/fix-a-price/"
_FACTORS: Final = (1, 1_000, 10_000, 1_000_000)
_LONGEST: Final = 60_000
_SHOWN: Final = 5
_NO_PRICE: Final = frozenset({"no price", "none", "unknown", "not priced", "-", "nothing", "n/a"})


class Verdict(StrEnum):
    """What a check found. Each is the label that the issue gets."""

    CONFIRMED = "price: confirmed"
    REPRODUCED = "price: reproduced"
    NOT_REPRODUCED = "price: not reproduced"
    NEEDS_MORE = "price: needs more"
    NEEDS_A_PERSON = "price: needs a person"
    BILL = "bill comparison"
    BILL_NEEDS_MORE = "bill comparison: needs more"


@dataclass(frozen=True)
class Answer:
    """What is said about a report.

    Attributes:
        verdict: What was found.
        text: The comment, in Markdown.
        correction: A correction file to start from, when there is enough for one.
    """

    verdict: Verdict
    text: str
    correction: str | None = None


@dataclass
class _Report:
    """The answers of a report, read, and what is missing from them."""

    provider: str = ""
    case: Case | None = None
    problem: str = ""
    monthly: bool = False
    said: Decimal | None = None
    theirs: Decimal | None = None
    charge: str | None = None
    page: str = ""
    read: date | None = None
    missing: list[str] = field(default_factory=list)


def _amounts(report: _Report, answers: dict[str, str]) -> None:
    said = answers["stackweight"].strip()
    report.said = None if said.lower() in _NO_PRICE else number_of(said)
    if report.said is None and said.lower() not in _NO_PRICE:
        report.missing.append(
            f"**{PRICE['stackweight']}** needs an amount such as `0.045`, or `no price`."
        )
    report.theirs = number_of(answers["provider"])
    if report.theirs is None:
        report.missing.append(f"**{PRICE['provider']}** needs an amount such as `0.045`.")
    if answers["currency"] != US_DOLLARS:
        report.missing.append(
            "Prices are compared in US dollars. Choose US dollars on the provider's page and give "
            "both prices again."
        )
    if answers["per"] not in (PER_UNIT, PER_MONTH):
        report.missing.append(f"**{PRICE['per']}** needs a choice.")
    report.monthly = answers["per"] == PER_MONTH


def _place(report: _Report, answers: dict[str, str]) -> None:
    report.provider = CLOUDS.get(answers["cloud"], "")
    if not report.provider:
        report.missing.append(f"**{PRICE['cloud']}** needs a choice.")
        return
    report.page = answers["page"].strip()
    if not is_own_page(report.provider, report.page):
        report.missing.append(
            f"**{PRICE['page']}** has to be an https:// address of a page of "
            f"{provider_label(report.provider)} itself."
        )
    try:
        report.read = date.fromisoformat(answers["read"].strip())
    except ValueError:
        report.missing.append(f"**{PRICE['read']}** needs a date such as `2026-12-29`.")


def _read(answers: dict[str, str]) -> _Report:
    report = _Report(problem=answers["problem"])
    report.charge = answers["charge"].strip().split(" ")[0] or None
    _place(report, answers)
    _amounts(report, answers)
    kind = answers["type"].strip()
    owner = provider_of_type(kind)
    if owner is None:
        report.missing.append(
            f"**{PRICE['type']}** needs the type's name in Terraform, such as `aws_nat_gateway`; "
            f"{quoted(kind)} is not one."
        )
        return report
    if report.provider and owner != report.provider:
        report.missing.append(f"{quoted(kind)} is not a type of {provider_label(report.provider)}.")
        return report
    region = answers["region"].strip() or None
    if region is None and PLATFORMS[owner].regional:
        report.missing.append(f"**{PRICE['region']}** is empty, and prices depend on it.")
        return report
    try:
        report.case = read_settings(kind, region, answers["settings"], answers["usage"])
    except CaseError as exc:
        report.missing.append(f"The settings can't be used yet: {quoted(str(exc), 300)}.")
    return report


def _same(ours: Decimal, given: Decimal, monthly: bool) -> bool:
    """Whether a figure is the one a person wrote down, who may have rounded it."""
    if monthly:
        return same_amount(ours, given)
    exponent = given.as_tuple().exponent
    precise = len(given.as_tuple().digits) > 2 and isinstance(exponent, int)
    slack = Decimal(1).scaleb(int(exponent)) / 2 if precise else Decimal(0)
    return any(abs(ours * f - given) <= max(given / 1000, slack) for f in _FACTORS)


def _figure(items: list[LineItem], monthly: bool) -> Decimal | None:
    if monthly:
        return monthly_of(items, None)
    return items[0].unit_price_usd if len(items) == 1 else None


def _chosen(report: _Report, items: list[LineItem]) -> list[LineItem]:
    """Return the charges that the report is about."""
    if report.problem == CHARGE_MISSING:
        return []
    if report.charge:
        return [i for i in items if report.charge in (i.component_id, i.rule_id)]
    if report.monthly or len(items) < 2:
        return items
    if report.said is None:
        return [i for i in items if i.unit_price_usd is None]
    said = report.said
    like = [
        i for i in items if i.unit_price_usd is not None and _same(i.unit_price_usd, said, False)
    ]
    return like if len(like) == 1 else []


def _money(amount: Decimal | None) -> str:
    if amount is None:
        return "no price"
    if abs(amount) >= 1:
        amount = round(amount, 4)
    whole, _, cents = f"{amount:f}".partition(".")
    return f"${int(whole):,}.{cents.rstrip('0'):0<2}"


def _table(items: list[LineItem]) -> list[str]:
    lines = ["| Charge | Price for one | Unit | A month |", "| --- | ---: | --- | ---: |"]
    for item in items:
        price, month = _money(item.unit_price_usd), _money(item.monthly_usd)
        lines.append(f"| {quoted(item.component_id)} | {price} | {quoted(item.unit)} | {month} |")
    return lines


def _row_line(row: PriceRow) -> str:
    named = next(
        (
            row.attributes[k]
            for k in ("usagetype", "meterName", "description", "priceDescription", "price")
            if row.attributes.get(k)
        ),
        "",
    )
    return (
        f"- {_money(row.usd_per_unit)} per {quoted(row.unit)}: {quoted(named)} "
        f"in {quoted(row.service)}, SKU {quoted(row.sku)}"
    )


def _reasons(items: list[LineItem]) -> dict[UnpricedReason, list[str]]:
    out: dict[UnpricedReason, list[str]] = {}
    for item in items:
        code, _, detail = (item.reason or "").partition(": ")
        if not item.priced and code in UnpricedReason:
            out.setdefault(UnpricedReason(code), []).append(detail)
    return out


@dataclass
class _Found:
    verdict: Verdict
    lines: list[str]


def _without_price(report: _Report, chosen: list[LineItem], official: Official) -> _Found:
    """Judge a case that Stackweight has no price for."""
    reasons = _reasons(chosen)
    inputs = [
        *reasons.get(UnpricedReason.UNKNOWN_INPUT, []),
        *reasons.get(UnpricedReason.REGION_UNKNOWN, []),
    ]
    if inputs:
        return _Found(
            Verdict.NEEDS_MORE,
            [
                "To work the price out, these are needed under the settings or the usage:",
                "",
                *(f"- {quoted(text, 200)}" for text in dict.fromkeys(inputs)),
            ],
        )
    if UnpricedReason.NOT_PUBLISHED in reasons:
        return _Found(
            Verdict.NEEDS_A_PERSON,
            [
                "The catalog says that the provider publishes no price for this. "
                "Your page may show one."
            ],
        )
    if report.said is not None:
        return _Found(
            Verdict.NOT_REPRODUCED,
            [
                f"You saw {_money(report.said)}. This version gives no price at all "
                "with these settings."
            ],
        )
    if report.problem == CHARGE_MISSING:
        listed = "The official list has the price you found. " if official.like else ""
        return _Found(
            Verdict.REPRODUCED,
            [f"Stackweight has no such charge. {listed}A person reads the page to settle it."],
        )
    unknown = any(
        r.startswith(UnpricedReason.NO_COST_MODEL.value)
        for r in official.estimate.resource_reasons.values()
    )
    if unknown or UnpricedReason.NO_COST_MODEL in reasons:
        why = "doesn't know how this is billed yet, so it needs a cost model"
    elif UnpricedReason.PRICE_NOT_FOUND in reasons:
        why = "looks for a row that the official list doesn't have"
    else:
        return _Found(
            Verdict.NEEDS_A_PERSON,
            ["Stackweight counts this as free, or as part of another resource's price."],
        )
    return _Found(Verdict.CONFIRMED, [f"Stackweight has no price for it: it {why}."])


def _with_price(report: _Report, ours: Decimal, official: Official) -> _Found:
    """Judge a case that Stackweight has a price for."""
    theirs = report.theirs or Decimal(0)
    per = " a month" if report.monthly else ""
    if _same(ours, theirs, report.monthly):
        return _Found(
            Verdict.NOT_REPRODUCED,
            [
                f"With today's official list, Stackweight gives {_money(ours)}{per}: the same as "
                "your page. If you still see the other figure, get the prices again and update "
                "Stackweight. If it stays, add the setting that is missing below.",
            ],
        )
    if report.said is None or not _same(ours, report.said, report.monthly):
        return _Found(
            Verdict.NOT_REPRODUCED,
            [
                f"You saw {_money(report.said)}{per}. With these settings Stackweight gives "
                f"{_money(ours)}{per}, so a setting that changes the price may be missing. Edit "
                "the report to add it, and it is checked again.",
            ],
        )
    if official.like:
        settles = (
            "The official list has both prices. A person looks at which one fits this resource."
        )
    else:
        settles = "The list alone can't settle which one is right. A person reads the page."
    return _Found(
        Verdict.REPRODUCED,
        [
            f"Stackweight gives {_money(ours)}{per}, as you saw, and your page says "
            f"{_money(theirs)}{per}. {settles}",
        ],
    )


def _starting_file(report: _Report, chosen: list[LineItem], official: Official) -> str | None:
    """Return a correction file with what the report and the list say, or ``None``."""
    if report.case is None or report.read is None or report.theirs is None:
        return None
    before = monthly_of(chosen, None)
    quantity = chosen[0].quantity if len(chosen) == 1 else None
    if report.monthly:
        after: Decimal | None = report.theirs
    elif quantity is not None:
        factor = next(
            (f for f in _FACTORS if any(_is(r, report.theirs, f) for r in official.like)), 1
        )
        after = quantity * report.theirs / factor
    else:
        after = None
    used = official.rows_of(sku for item in chosen for sku in item.price_skus)
    rows = {(r.sku, r.tier_start): r for r in [*official.like[:3], *used[:12]]}
    try:
        correction = Correction(
            region=report.case.region,
            stack=report.case.stack,
            usage={a: f for a, f in report.case.usage.items() if f},
            kind=_kind(report, official),
            source=report.page,
            read=report.read,
            says="Write here what the page says, in one or two sentences.",
            charge=chosen[0].component_id if len(chosen) == 1 else None,
            before=_short(before),
            after=_short(after) or Decimal(0),
            prices=list(rows.values()),
        )
    except ValidationError:
        return None
    return write_correction(correction)


def _short(amount: Decimal | None) -> Decimal | None:
    return None if amount is None else Decimal(f"{round(amount, 6).normalize():f}")


def _kind(report: _Report, official: Official) -> CorrectionKind:
    if report.problem == AMOUNT_WRONG:
        return CorrectionKind.UNIT
    wrong_row = report.problem == UNIT_PRICE_WRONG or (report.problem == NO_PRICE and official.like)
    return CorrectionKind.MATCH if wrong_row else CorrectionKind.MODEL


def _is(row: PriceRow, price: Decimal, factor: int) -> bool:
    return abs(row.usd_per_unit * factor - price) <= price / 1000


_FIXABLE: Final = frozenset({Verdict.CONFIRMED, Verdict.REPRODUCED})
_TITLES: Final = {
    Verdict.CONFIRMED: "Confirmed",
    Verdict.REPRODUCED: "Reproduced",
    Verdict.NOT_REPRODUCED: "Can't reproduce",
    Verdict.NEEDS_MORE: "Needs more",
    Verdict.NEEDS_A_PERSON: "Needs a person",
}
_NEXT: Final = {
    Verdict.CONFIRMED: (
        f"Next: a fix with a test. You can bring it yourself: [how to fix a price]({GUIDE})."
    ),
    Verdict.REPRODUCED: (
        f"If you know the cause, you can bring the fix: [how to fix a price]({GUIDE})."
    ),
    Verdict.NOT_REPRODUCED: "Edit the report to correct it. Every edit is checked again.",
    Verdict.NEEDS_MORE: "Edit the report to add it. Every edit is checked again.",
    Verdict.NEEDS_A_PERSON: (
        "A maintainer looks at it. If you know the cause, you can bring the fix: "
        f"[how to fix a price]({GUIDE})."
    ),
}


def _answer(verdict: Verdict, lines: list[str], correction: str | None = None) -> Answer:
    parts = [MARK, f"**{_TITLES[verdict]}**", "", *lines, "", _NEXT[verdict]]
    if correction:
        inside = [
            "",
            "<details><summary>A correction file to start from</summary>",
            "",
            fenced(correction, "yaml"),
            "",
            "</details>",
        ]
        if len("\n".join([*parts, *inside])) <= _LONGEST:
            parts.extend(inside)
    parts.extend(["", "This was checked by a program, from the answers in the form."])
    return Answer(verdict, "\n".join(parts)[:_LONGEST] + "\n", correction)


def check_price(answers: dict[str, str], catalog: Catalog, read: ReadRows) -> Answer:
    """Check a report of a wrong price.

    Args:
        answers: The answers by the id of their field.
        catalog: The catalog to price the case with.
        read: Reads rows of the official price list.
    """
    private = private_details("\n".join(answers.values()))
    warning = (
        [
            f"⚠️ The report seems to hold {', '.join(private)}. Edit it out, then delete the old "
            "version from the edit history at the top of the issue.",
            "",
        ]
        if private
        else []
    )
    report = _read(answers)
    if report.missing or report.case is None:
        listed = [f"- {line}" for line in report.missing]
        return _answer(Verdict.NEEDS_MORE, [*warning, *listed])
    try:
        official = price_officially(
            report.case, catalog, read, None if report.monthly else report.theirs
        )
    except CaseError as exc:
        return _answer(
            Verdict.NEEDS_MORE, [*warning, f"The case can't be priced: {quoted(str(exc), 300)}."]
        )
    except PricingError as exc:
        return _answer(
            Verdict.NEEDS_A_PERSON,
            [
                *warning,
                f"The official price list of {provider_label(report.provider)} could not be read "
                f"here: {quoted(str(exc), 200)}.",
            ],
        )
    items = [i for i in official.estimate.line_items if i.address in report.case.stack]
    chosen = _chosen(report, items)
    if items and not chosen and report.problem != CHARGE_MISSING:
        what = (
            f"There is no charge called {quoted(report.charge)}."
            if report.charge
            else "It has several charges."
        )
        lines = [f"{what} Name one of these under **{PRICE['charge']}**:", "", *_table(items)]
        return _answer(Verdict.NEEDS_MORE, [*warning, *lines])
    official.like = official.like_those_of(sku for i in chosen for sku in i.price_skus)[:_SHOWN]
    ours = _figure(chosen, report.monthly)
    found = (
        _without_price(report, chosen, official)
        if ours is None
        else _with_price(report, ours, official)
    )
    lines = [*warning, *found.lines]
    if items:
        lines.extend(["", "What Stackweight works out from the report:", "", *_table(items)])
    if official.like and found.verdict is not Verdict.NOT_REPRODUCED:
        lines.extend(
            ["", "In the official list with your price:", "", *map(_row_line, official.like)]
        )
    useful = found.verdict in _FIXABLE and not private
    return _answer(
        found.verdict, lines, _starting_file(report, chosen, official) if useful else None
    )
