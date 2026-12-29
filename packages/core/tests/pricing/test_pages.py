"""Prices read from the published pages, and what happens when a page changes."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
from support.platform_prices import PAGE_PROVIDERS, catalog, page_fetcher, platform_rows

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers import PageFetcher
from stackweight.pricing.pages import (
    PagePrice,
    PriceFound,
    PricePage,
    find_price,
    page_tables,
    plain_text,
)

PAGE = """
# Pricing

## Storage

| Plan | Free | Paid |
| ---- | ---- | ---- |
| Standard [^1] | 10 GB | 10 GB included, then \\$0.25 / GB-month |
| [Cold](/cold "Cold tier") | - | <Price price="0.01" /> / GB-month |

## Requests

The first million is free, then **$1,250.50** per billion requests.

```
| Plan | Paid |
| ---- | ---- |
| Standard | $9 |
```

## Machines

| Size | Price |
| :--- | ---: |
| Small | $0.10/hr |
| Large | $1.20/hr |
| Custom | Contact us |
"""


def _find(**recipe: object) -> object:
    found = find_price(PAGE, PagePrice.model_validate({"sku": "x", "unit": "GB", **recipe}))
    return found if isinstance(found, str) else [(str(f.usd), f.row) for f in found]


def test_a_table_price_is_read_by_heading_row_and_column() -> None:
    assert _find(section=["Storage"], row="Standard", column="Paid") == [("0.25", None)]
    assert _find(section=["storage"], row="cold", column="Paid") == [("0.01", None)]


def test_text_in_a_code_block_is_not_a_table() -> None:
    assert [t.headings[-1] for t in page_tables(PAGE)] == ["Storage", "Machines"]


def test_one_price_per_row_skips_rows_without_an_amount() -> None:
    assert _find(section=["Machines"], each_row="size", column="Price") == [
        ("0.10", "Small"),
        ("1.20", "Large"),
    ]
    assert _find(section=["Machines"], each_row="size", column="Price", skip_rows=["Small"]) == [
        ("1.20", "Large")
    ]


def test_a_sentence_price_is_divided_by_what_it_is_for() -> None:
    phrase = "then {amount} per billion requests"
    assert _find(phrase=phrase, per=1_000_000_000) == [("0.0000012505", None)]
    assert _find(phrase=phrase, section=["Requests"], per=1) == [("1250.50", None)]
    assert _find(phrase=phrase, section=["Machines"]) == f"the page no longer says {phrase!r}"


def test_a_tag_may_hold_another_in_its_attributes() -> None:
    icon = (
        """<div type="SVG" style="mask:url('data:image/svg+xml,<svg a=1><path/></svg>')"></div>"""
    )
    assert plain_text(f"<p>per month</p>{icon}<p>Yearly</p>") == "per month Yearly"
    assert plain_text("under <5 ms and it's > 3 for 'x'") == "under <5 ms and it's > 3 for 'x'"


PLANS = """<h3>Home</h3><p>All of Acme Business at home.</p><h2>$15</h2><p>per month</p>
<h3>Teams</h3><p>{slogan}</p><h2>$5</h2><p>per user</p><p>per month</p>{icon}<p>Yearly -15%</p>
<h3>Business</h3><p>Most Popular</p><p>For growing teams.</p><h2>$10</h2><p>per user</p>
<p>per month</p>{icon}<p>Yearly -15%</p><h3>Enterprise</h3><h3>Custom</h3><p>per user / month</p>
"""


@pytest.mark.parametrize("slogan", ["For teams that retire their VPN.", "Something new."])
def test_a_plan_is_found_by_its_name_whatever_its_slogan(slogan: str) -> None:
    icon = (
        """<div type="SVG" style="mask:url('data:image/svg+xml,<svg a=1><path/></svg>')"></div>"""
    )
    page = PLANS.format(slogan=slogan, icon=icon)
    for plan, usd in (("Teams", 5), ("Business", 10)):
        phrase = f"{plan} … {{amount}} per user per month … Yearly"
        assert find_price(page, PagePrice(sku="a", unit="user", phrase=phrase)) == [
            PriceFound(Decimal(usd))
        ]


def test_a_name_with_two_amounts_gives_no_price() -> None:
    page = "Pro has it. Basic $5 per user. Pro $9 per user."
    found = find_price(page, PagePrice(sku="a", unit="user", phrase="Pro … {amount} per user"))
    assert found == (
        "the page has several amounts for 'Pro … {amount} per user': "
        "'Pro has it. Basic $5', 'Pro $9'"
    )


def test_a_changed_sentence_is_quoted_as_the_page_has_it() -> None:
    found = find_price(
        "<b>Pro</b> <p>$6</p> per seat",
        PagePrice(sku="a", unit="user", phrase="Pro {amount} per user"),
    )
    assert found == "the page no longer says 'Pro {amount} per user'; it says 'Pro $6 per seat'"


@pytest.mark.parametrize(
    ("recipe", "problem"),
    [
        ({"section": ["Gone"], "row": "Standard", "column": "Paid"}, "no table under Gone"),
        ({"section": ["Storage"], "row": "Gone", "column": "Paid"}, "no row 'Gone'"),
        (
            {"section": ["Storage"], "row": "Standard", "column": "Paid", "expect": "/ TB"},
            "does not say '/ TB'",
        ),
        (
            {"section": ["Storage"], "row": "Standard", "column": "Paid", "after": "later"},
            "no 'later' in the cell",
        ),
        ({"section": ["Storage"], "row": "Standard", "column": "Free"}, "no amount in"),
        ({"section": ["Storage"], "each_row": "size", "column": "Free"}, "no row holds an amount"),
    ],
)
def test_a_recipe_that_no_longer_fits_says_why(recipe: dict[str, object], problem: str) -> None:
    found = _find(**recipe)
    assert isinstance(found, str)
    assert problem in found


@pytest.mark.parametrize(
    "recipe",
    [
        {"phrase": "no amount here"},
        {"phrase": "{amount} each", "row": "x"},
        {"column": "Price"},
        {"column": "Price", "row": "a", "each_row": "size"},
    ],
)
def test_a_recipe_names_one_way_to_find_the_price(recipe: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"phrase|table price"):
        PagePrice.model_validate({"sku": "x", "unit": "GB", **recipe})


def test_a_page_per_region_needs_its_regions() -> None:
    price = {"sku": "x", "unit": "GB", "phrase": "{amount}"}
    base = {"reference": "https://example.com", "service": "S"}
    for wrong in (
        {"url": "https://example.com/{region}.md", "prices": [price]},
        {"url": "https://example.com/a.md", "regions": ["r"], "prices": [price]},
        {"url": "https://example.com/a.md", "prices": [price, price]},
    ):
        with pytest.raises(ValueError, match=r"region|more than once"):
            PricePage.model_validate({**base, **wrong})


def test_markup_is_left_out_of_the_text() -> None:
    assert plain_text("**[A `b`](/c)**<br/>\\$5 &amp; up[^2]") == "A b $5 & up"


@pytest.mark.parametrize("provider", PAGE_PROVIDERS)
def test_every_recipe_finds_its_price_on_the_page(provider: str) -> None:
    fetcher = page_fetcher(provider)
    services = {p.service for p in catalog().price_pages(provider)}
    rows = list(fetcher.fetch(services, {"iad1"}))
    assert fetcher.problems == []
    assert {r.service for r in rows} == services
    assert all(r.attributes["source"].startswith("https://") for r in rows)
    assert all(r.usd_per_unit > 0 for r in rows)
    assert len({(r.service, r.region, r.sku) for r in rows}) == len(rows)


def test_a_moved_price_is_a_problem_and_the_others_are_still_read() -> None:
    (page,) = catalog().price_pages("upstash")
    text = "## Pay as You Go — Pricing Details\n\n- **Commands:** $0.40 per 100K commands\n"
    fetcher = page_fetcher("upstash", {page.url: text})
    rows = list(fetcher.fetch({page.service}, None))
    assert [(r.sku, r.usd_per_unit) for r in rows] == [("commands", Decimal("0.000004"))]
    assert len(fetcher.problems) == len(page.prices) - 1


def test_a_page_with_none_of_its_prices_fails_the_pull() -> None:
    (page,) = catalog().price_pages("upstash")
    fetcher = page_fetcher("upstash", {page.url: "# Pricing\n\nContact sales.\n"})
    with pytest.raises(FetchError, match="no upstash price could be read"):
        list(fetcher.fetch({page.service}, None))
    assert list(fetcher.fetch({"Other"}, None)) == []


def test_a_page_that_cannot_be_read_is_a_problem() -> None:
    fetcher = page_fetcher("vercel")
    rows = list(fetcher.fetch({"Vercel"}, {"iad1", "fra1"}))
    assert {r.region for r in rows} == {"global", "iad1"}
    assert len(fetcher.problems) == 1
    assert "fra1" in fetcher.problems[0]


def test_prices_per_region_keep_their_region() -> None:
    transfer = {
        r.region: r.usd_per_unit
        for r in platform_rows()
        if r.attributes["price"] == "fast_data_transfer"
    }
    assert transfer == {"iad1": Decimal("0.15"), "bom1": Decimal("0.20")}


def test_the_default_client_is_used_without_one_given() -> None:
    fetcher = PageFetcher("upstash", [], httpx.Client())
    assert fetcher.provider == "upstash"
    assert list(fetcher.fetch({"x"}, None)) == []
