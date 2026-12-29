"""Read prices from a provider's published pricing page.

Some platforms publish their rates only as a page: there is no price list to download. Their
official pages are available as Markdown (the provider's documentation repository, or the
site's own ``.md`` version), so a recipe in the catalog says where on the page each price
stands and what the text around it must say. The amount itself is never written in the
catalog: it is read from the page each time prices are pulled.

A recipe finds its price in one of two ways:

- in a table: the heading the table is under (``section``), the ``row`` (its first cell) and
  the ``column`` (its header). ``each_row`` reads one price per row instead, such as one per
  machine size, and keeps the row's first cell as an attribute;
- in a sentence: ``phrase``, with ``{amount}`` where the price stands. A ``…`` in it stands for
  a short text without an amount, so a plan's price can hang on the plan's name and not on the
  words that praise it.

``expect`` is text the cell must hold, such as ``/ million requests``. When the provider
changes the unit or moves the price, the text no longer matches and the recipe reports a
problem instead of giving a wrong price; the cost that needs it then shows as unknown.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from stackweight.providers import GLOBAL_REGION

__all__ = [
    "PagePrice",
    "PriceFound",
    "PricePage",
    "Table",
    "find_price",
    "page_tables",
    "plain_text",
]

_MONEY: Final = r"\$\s*(\d[\d,]*(?:\.\d+)?)"
_PRICE_TAG: Final = re.compile(r"<Price\s+price=\"([^\"]*)\"\s*/?>")
_FOOTNOTE: Final = re.compile(r"\[\^\d+\]|<sup>.*?</sup>", re.IGNORECASE)
_LINK: Final = re.compile(r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\([^()\s]*(?:\s+\"[^\"]*\")?\)")
_TAG: Final = re.compile(r"""</?[a-zA-Z][^<>"']*(?:"[^"]*"[^<>"']*|'[^']*'[^<>"']*)*>|<[^<>]+>""")
_ESCAPED: Final = re.compile(r"\\([\\`*_{}\[\]()#+\-.!$|~>])")
_SPACES: Final = re.compile(r"\s+")
_HEADING: Final = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_ANCHOR_HEADING: Final = re.compile(r"<AnchorHeading\s+title=\"([^\"]+)\"")
_ANCHOR_DEPTH: Final = 6
_CELL_BREAK: Final = re.compile(r"(?<!\\)\|")
_GAP: Final = r"\b[^$]{0,250}?"
_QUOTED: Final = 60
_SEPARATOR: Final = re.compile(r"^:?-+:?$")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PagePrice(_Model):
    """Where one price (or one per table row) stands on a page.

    Attributes:
        sku: The price's id in the snapshot; with ``each_row``, the row's text is added.
        section: Headings the table is under, outermost first. Each is matched as the start
            of a heading, ignoring case; the headings in between may be left out.
        row: The start of the row's first cell.
        column: The start of the column's header.
        each_row: Attribute that keeps the first cell of every row (``size``); one price is
            read per row that holds an amount.
        skip_rows: With ``each_row``, rows whose first cell starts with one of these are
            left out.
        phrase: A sentence with ``{amount}`` in place of the price, instead of a table. With
            ``section`` it is looked for only under those headings. ``…`` stands for up to
            250 characters without an amount.
        expect: Text the cell must hold, ignoring case.
        after: Read the first amount after this text, for a cell with several.
        unit: The unit of the price in the snapshot, such as ``GB-month``.
        per: How many units the page's amount is for: 1000000 for a price per million.
        billing_step: Units the provider rounds usage up to before it charges, when the page
            says so (R2 bills whole millions of requests).
        attributes: Price attributes the catalog's filters read.
    """

    sku: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]*$")
    section: list[str] = []
    row: str | None = None
    column: str | None = None
    each_row: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*$")
    skip_rows: list[str] = []
    phrase: str | None = None
    expect: str | None = None
    after: str | None = None
    unit: str = Field(min_length=1)
    per: Decimal = Field(default=Decimal(1), gt=0)
    billing_step: Decimal | None = Field(default=None, gt=0)
    attributes: dict[str, str] = {}

    @model_validator(mode="after")
    def _one_way(self) -> Self:
        if self.phrase is not None:
            if "{amount}" not in self.phrase:
                msg = "phrase needs {amount} where the price stands"
                raise ValueError(msg)
            if self.row or self.column or self.each_row:
                msg = "a phrase takes no row, column or each_row"
                raise ValueError(msg)
            return self
        if self.column is None or (self.row is None) == (self.each_row is None):
            msg = "a table price needs a column and either row or each_row"
            raise ValueError(msg)
        return self


class PricePage(_Model):
    """One published page and the prices on it.

    Attributes:
        url: The page's Markdown, with ``{region}`` when there is one page per region.
        reference: The page people read, shown next to the price.
        service: The service code the prices are stored under.
        regions: Region codes that fill ``{region}``; the prices are stored in that region.
            Without it the prices hold everywhere (region ``global``).
        base_region: The cloud region the page's prices are for, when the provider charges
            other regions differently but publishes only this one. A resource elsewhere is
            priced with it and the line item says the region is assumed.
        prices: The prices on the page.
    """

    url: str = Field(pattern=r"^https://[^\s]+$")
    reference: HttpUrl
    service: str = Field(min_length=1)
    regions: list[str] = []
    base_region: str | None = None
    prices: list[PagePrice] = Field(min_length=1)

    @model_validator(mode="after")
    def _regions(self) -> Self:
        if ("{region}" in self.url) != bool(self.regions):
            msg = "{region} in url and the regions list go together"
            raise ValueError(msg)
        ids = [p.sku for p in self.prices]
        if len(set(ids)) != len(ids):
            msg = "a sku is used more than once on the page"
            raise ValueError(msg)
        return self

    def addresses(self) -> Iterator[tuple[str, str]]:
        """Yield ``(region, address)`` for each page to read."""
        if not self.regions:
            yield GLOBAL_REGION, self.url
        for region in self.regions:
            yield region, self.url.replace("{region}", region)


@dataclass(frozen=True, slots=True)
class Table:
    """A table with the headings it is under, outermost first; every cell is plain text."""

    headings: tuple[str, ...]
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class PriceFound:
    """One price read from a page: US dollars per unit, and the row it came from."""

    usd: Decimal
    row: str | None = None


def plain_text(text: str) -> str:
    """Return Markdown or MDX text without its markup, on one line."""
    out = _PRICE_TAG.sub(lambda m: f"${m[1]}", text)
    out = _FOOTNOTE.sub("", out)
    out = _LINK.sub(lambda m: m[1], out)
    out = _TAG.sub(" ", out)
    out = _ESCAPED.sub(lambda m: m[1], out)
    out = html.unescape(out).replace("**", "").replace("`", "")
    return _SPACES.sub(" ", out).strip()


def _cells(line: str) -> tuple[str, ...]:
    text = line.strip()
    text = text.removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return tuple(plain_text(cell) for cell in _CELL_BREAK.split(text))


def _is_separator(line: str) -> bool:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return len(cells) > 0 and all(_SEPARATOR.match(c) for c in cells)


def page_tables(markdown: str) -> list[Table]:
    """Return every table of a Markdown page, in order, with its headings."""
    tables: list[Table] = []
    headings: list[tuple[int, str]] = []
    lines = markdown.splitlines()
    fenced = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced:
            i += 1
            continue
        level = _heading(line)
        if level is not None:
            depth, title = level
            headings = [h for h in headings if h[0] < depth]
            headings.append((depth, title))
        elif "|" in line and i + 1 < len(lines) and _is_separator(lines[i + 1]):
            rows: list[tuple[str, ...]] = []
            header = _cells(line)
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            tables.append(Table(tuple(t for _, t in headings), header, tuple(rows)))
            continue
        i += 1
    return tables


def _heading(line: str) -> tuple[int, str] | None:
    match = _HEADING.match(line)
    if match:
        return len(match[1]), plain_text(match[2]).strip("*_ ")
    anchor = _ANCHOR_HEADING.search(line)
    return (_ANCHOR_DEPTH, anchor[1]) if anchor else None


def _section_text(markdown: str, section: list[str]) -> str:
    """Return the text under the headings in ``section``, or the whole page without any."""
    if not section:
        return markdown
    kept: list[str] = []
    headings: list[tuple[int, str]] = []
    fenced = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        level = None if fenced else _heading(line)
        if level is not None:
            headings = [*(h for h in headings if h[0] < level[0]), level]
        elif _in_order(tuple(t for _, t in headings), section):
            kept.append(line)
    return "\n".join(kept)


def _starts(text: str, wanted: str) -> bool:
    return text.casefold().startswith(wanted.casefold())


def _in_order(headings: tuple[str, ...], section: list[str]) -> bool:
    """Whether ``headings`` hold every one of ``section`` in order."""
    position = 0
    for wanted in section:
        while position < len(headings) and not _starts(headings[position], wanted):
            position += 1
        if position == len(headings):
            return False
        position += 1
    return True


def _column(table: Table, wanted: str) -> int | None:
    return next((i for i, name in enumerate(table.header) if _starts(name, wanted)), None)


def _amount(text: str, recipe: PagePrice) -> Decimal | str:
    if recipe.expect is not None and recipe.expect.casefold() not in text.casefold():
        return f"{text[:80]!r} does not say {recipe.expect!r}"
    if recipe.after is not None:
        _, found, text = text.partition(recipe.after)
        if not found:
            return f"no {recipe.after!r} in the cell"
    match = re.search(_MONEY, text)
    if match is None:
        return f"no amount in {text[:80]!r}"
    return Decimal(match[1].replace(",", "")) / recipe.per


def _phrase_pattern(text: str) -> str:
    """Return a pattern for a part of a phrase, where ``…`` stands for text without an amount."""
    return _GAP.join(re.escape(part.strip()) for part in plain_text(text).split("…"))


def _from_phrase(text: str, phrase: str) -> Decimal | str:
    """Return the amount in the first place that reads like ``phrase``, or the problem.

    With a ``…`` in the phrase letter case counts, so ``Teams`` is the plan and not any teams, and
    every place that fits must give the same amount: a name that stands in two plans is a problem
    and not a wrong price.
    """
    before, after = (_phrase_pattern(part) for part in phrase.split("{amount}", 1))
    start = rf"{before}\s*{_MONEY}"
    case = re.NOFLAG if "…" in phrase else re.IGNORECASE
    fits = list(re.finditer(rf"(?={start}\s*{after})", text, case))
    amounts = [Decimal(m[1].replace(",", "")) for m in fits]
    if not amounts:
        near = re.search(rf"{start}.{{0,{_QUOTED}}}", text, case)
        instead = f"; it says {near[0]!r}" if near else ""
        return f"the page no longer says {phrase!r}{instead}"
    if "…" in phrase and len(set(amounts)) > 1:
        places = ", ".join(repr(text[m.start() : m.end(1)]) for m in fits)
        return f"the page has several amounts for {phrase!r}: {places}"
    return amounts[0]


def find_price(markdown: str, recipe: PagePrice) -> list[PriceFound] | str:
    """Return the prices ``recipe`` names on the page, or why it finds none.

    Args:
        markdown: The page.
        recipe: Where the price stands.

    Returns:
        One price, or one per row with ``each_row``; otherwise the problem in plain words.
    """
    if recipe.phrase is not None:
        text = plain_text(_section_text(markdown, recipe.section))
        amount = _from_phrase(text, recipe.phrase)
        return amount if isinstance(amount, str) else [PriceFound(amount / recipe.per)]
    problem = f"no table under {' > '.join(recipe.section) or 'the page'}"
    for table in page_tables(markdown):
        column = _column(table, recipe.column or "")
        if column is None or not _in_order(table.headings, recipe.section):
            continue
        found = _from_table(table, column, recipe)
        if isinstance(found, list):
            return found
        problem = found
    return problem


def _from_table(table: Table, column: int, recipe: PagePrice) -> list[PriceFound] | str:
    if recipe.row is not None:
        for row in table.rows:
            if row and _starts(row[0], recipe.row) and column < len(row):
                amount = _amount(row[column], recipe)
                return amount if isinstance(amount, str) else [PriceFound(amount)]
        return f"no row {recipe.row!r}"
    out: list[PriceFound] = []
    for row in table.rows:
        if column >= len(row) or not row[0] or any(_starts(row[0], s) for s in recipe.skip_rows):
            continue
        amount = _amount(row[column], recipe)
        if isinstance(amount, Decimal):
            out.append(PriceFound(amount, row[0]))
    return out or "no row holds an amount"
