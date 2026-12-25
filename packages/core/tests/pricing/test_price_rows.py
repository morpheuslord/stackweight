"""An index only narrows the search: lookups give what reading every row gives."""

from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match, operator_attribute
from stackweight.pricing.price_rows import PriceRows

NAMES = ("instanceType", "usagetype", "usagetype_suffix", "operation")
VALUES = ("USE1-Box:a", "Box:a", "Box:b", "EU-Box:a", "a", "")
FILTERS = (
    *NAMES,
    "usagetype_prefix",
    "usagetype_isuffix",
    "usagetype_contains",
    "usagetype_not_contains",
    "usagetype_name",
)
WANTED = (*VALUES, "*Box:a", "USE1-*", "*Box*", "*", "BOX:A")


def price_row(sku: str, attributes: dict[str, str], unit: str = "Hrs") -> PriceRow:
    return PriceRow.model_validate(
        {
            "provider": "aws",
            "service": "S",
            "sku": sku,
            "region": "r",
            "unit": unit,
            "usd_per_unit": "0.10",
            "term": "on_demand",
            "attributes": attributes,
            "effective_from": date(2026, 12, 1),
        }
    )


def group(rows: list[PriceRow]) -> PriceRows:
    out = PriceRows({})
    for row in rows:
        out.add(row)
    return out


@given(
    st.lists(st.dictionaries(st.sampled_from(NAMES), st.sampled_from(VALUES)), max_size=12),
    st.dictionaries(st.sampled_from(FILTERS), st.sampled_from(WANTED), max_size=3),
)
def test_finds_exactly_the_rows_that_match(
    attributes: list[dict[str, str]], filters: dict[str, str]
) -> None:
    rows = [price_row(f"s{i}", a) for i, a in enumerate(attributes)]
    found = group(rows).find(None, filters, "snap")
    assert [(p.sku, p.attributes) for p in found] == [
        (r.sku, r.attributes) for r in rows if filters_match(r.attributes, filters)
    ]


def test_a_row_added_after_a_lookup_is_found() -> None:
    rows = group([price_row("one", {"instanceType": "a"})])
    assert len(rows.find("Hrs", {"instanceType": "a"}, "snap")) == 1
    rows.add(price_row("two", {"instanceType": "a"}))
    rows.add(price_row("gb", {"instanceType": "a"}, unit="GB"))
    assert [p.sku for p in rows.find("Hrs", {"instanceType": "a"}, "snap")] == ["one", "two"]


def test_a_caller_cannot_change_a_stored_row() -> None:
    rows = group([price_row("one", {"instanceType": "a"})])
    rows.find(None, {}, "snap")[0].attributes["instanceType"] = "b"
    assert rows.find(None, {}, "snap")[0].attributes == {"instanceType": "a"}


@pytest.mark.parametrize(
    ("key", "attribute"),
    [("usagetype_suffix", "usagetype"), ("x_not_contains", "x"), ("usagetype", None)],
)
def test_the_attribute_an_operator_reads(key: str, attribute: str | None) -> None:
    assert operator_attribute(key) == attribute
