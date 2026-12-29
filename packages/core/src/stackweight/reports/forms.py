"""The issue forms: their questions, and how the answers are read and written.

GitHub turns a form into headings with the answer below each. :func:`read_answers` reads that
text, and :func:`written` writes it, so that a report made on the command line and one made on
the page are the same. A test compares the questions here with the forms in
``.github/ISSUE_TEMPLATE``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Final
from urllib.parse import urlencode

from stackweight.providers import PLATFORMS, PRICED_PROVIDERS

__all__ = [
    "AMOUNT_WRONG",
    "BILL",
    "BILL_TEMPLATE",
    "CHARGE_MISSING",
    "CHARGE_TOO_MANY",
    "CLOUDS",
    "NO_PRICE",
    "PER_MONTH",
    "PER_UNIT",
    "PRICE",
    "PRICE_TEMPLATE",
    "PROBLEMS",
    "UNIT_PRICE_WRONG",
    "US_DOLLARS",
    "form_link",
    "form_of",
    "number_of",
    "read_answers",
    "written",
]

NEW_ISSUE: Final = "https://github.com/morpheuslord/stackweight/issues/new"
PRICE_TEMPLATE: Final = "wrong_price.yml"
BILL_TEMPLATE: Final = "bill_comparison.yml"

CLOUDS: Final = {PLATFORMS[name].label: name for name in PRICED_PROVIDERS}
"""The names in the list of clouds, and the provider each stands for."""
PER_UNIT: Final = "One unit (an hour, a GB, a request)"
PER_MONTH: Final = "A whole month"
US_DOLLARS: Final = "US dollars"

UNIT_PRICE_WRONG: Final = "The price for one unit is wrong"
AMOUNT_WRONG: Final = "The price is right, but not how much is counted"
NO_PRICE: Final = "It shows no price"
CHARGE_MISSING: Final = "A charge is missing"
CHARGE_TOO_MANY: Final = "A charge should not be there"
PROBLEMS: Final = (UNIT_PRICE_WRONG, AMOUNT_WRONG, NO_PRICE, CHARGE_MISSING, CHARGE_TOO_MANY)

PRICE: Final[Mapping[str, str]] = {
    "problem": "What is wrong",
    "cloud": "Cloud",
    "type": "Resource type",
    "region": "Region",
    "settings": "Settings that decide the price",
    "usage": "Usage in a month",
    "charge": "Charge",
    "per": "The prices below are for",
    "stackweight": "What Stackweight says",
    "provider": "What the provider says",
    "currency": "Currency",
    "page": "Page of the provider with the price",
    "read": "Day you read the page",
    "version": "Stackweight version",
    "prices_from": "Date of your price file",
    "more": "Anything else",
}
"""The questions about a wrong price, by the id of the field."""

BILL: Final[Mapping[str, str]] = {
    "clouds": "Clouds on the bill",
    "month": "Month of the bill",
    "size": "Size of the stack",
    "costs": "Costs",
    "usage": "Where the usage figures came from",
    "discounts": "Discounts on the bill",
    "currency": "Currency",
    "load": "Load",
    "version": "Stackweight version",
    "prices_from": "Date of your price file",
    "more": "What explains a difference",
}
"""The questions about a real bill, by the id of the field."""

_NO_ANSWER: Final = "_No response_"
_FENCED: Final = re.compile(r"\A(`{3,}|~{3,})[^\n]*\n(.*?)\n?\1\s*\Z", re.DOTALL)
_NUMERIC: Final = re.compile(r"[-+]?[\d.,]*\d(?:[eE][-+]?\d+)?")
_NUMBER: Final = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d{0,12})(?:\.\d{1,18})?(?:[eE]-\d{1,2})?")
_MAX_BODY: Final = 100_000
_LONGEST_LINK: Final = 7_000
_YAML: Final = frozenset({"settings", "usage"})


def form_of(body: str) -> Mapping[str, str] | None:
    """Return the questions of the form that ``body`` was written with, or ``None``."""
    lines = {line.strip() for line in body[:_MAX_BODY].splitlines()}
    for form, sign in ((PRICE, "provider"), (BILL, "costs")):
        if f"### {form[sign]}" in lines:
            return form
    return None


def read_answers(body: str, form: Mapping[str, str]) -> dict[str, str]:
    """Return the answers by the id of their field; an empty text where there is none.

    Headings are looked for in the order of the form, so that a line in an answer that looks
    like a later heading changes only the answers of its author's own report.
    """
    lines = body[:_MAX_BODY].replace("\r\n", "\n").split("\n")
    starts: list[tuple[str, int]] = []
    at = 0
    for key, label in form.items():
        found = next((i for i in range(at, len(lines)) if lines[i].strip() == f"### {label}"), None)
        if found is not None:
            starts.append((key, found))
            at = found + 1
    out = dict.fromkeys(form, "")
    ends = [i for _, i in starts[1:]] + [len(lines)]
    for (key, start), end in zip(starts, ends, strict=True):
        out[key] = _answer("\n".join(lines[start + 1 : end]))
    return out


def _answer(text: str) -> str:
    plain = text.strip()
    if plain == _NO_ANSWER:
        return ""
    block = _FENCED.match(plain)
    return block.group(2) if block else plain


def written(answers: Mapping[str, str], form: Mapping[str, str]) -> str:
    """Return the answers as the page writes them."""
    parts = []
    for key, label in form.items():
        answer = answers.get(key, "").strip()
        if form is PRICE and key in _YAML and answer:
            answer = f"```yaml\n{answer}\n```"
        parts.append(f"### {label}\n\n{answer or _NO_ANSWER}\n")
    return "\n".join(parts)


def form_link(answers: Mapping[str, str], template: str) -> str | None:
    """Return the address of the form with the answers filled in, or ``None`` if it is too long."""
    query = {"template": template, **{k: v for k, v in answers.items() if v}}
    link = f"{NEW_ISSUE}?{urlencode(query)}"
    return link if len(link) <= _LONGEST_LINK else None


def number_of(text: str) -> Decimal | None:
    """Return the first amount in ``text``, such as 0.045 in ``$0.045 per hour``.

    A comma counts only between thousands: ``0,045`` is no number here, because it could be
    read as two different ones.
    """
    found = _NUMERIC.search(text[:200])
    if found is None or not _NUMBER.fullmatch(found.group()) or found.group().startswith("0,"):
        return None
    try:
        return Decimal(found.group().replace(",", ""))
    except InvalidOperation:
        return None
