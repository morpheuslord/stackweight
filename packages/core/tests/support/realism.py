"""Price small stacks with a checked-in extract of official price rows.

``tests/realism/prices/<provider>.jsonl`` holds the rows the cases need and nothing else: AWS and
Azure rows as their price lists gave them, Google Cloud rows with the names of the billing
catalog and the prices of the pricing pages (the catalog itself needs an API key). The first
line of each file says where the rows came from and when.

A case is a stack, its usage figures and what the provider's own page says it costs. When a page
works its example out with sample prices that differ from the price list, the case states them
under ``page_prices``, so the comparison is about how the bill is put together.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Final

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, Flow
from stackweight.estimate.page_check import HOME_REGION, Case, PagePrice, dollars, stack_of
from stackweight.estimate.page_check import read_cases as read_case_file
from stackweight.graph import build_graph
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource

__all__ = [
    "HOME_REGION",
    "REALISM",
    "Case",
    "PagePrice",
    "catalog",
    "dollars",
    "estimate",
    "official_prices",
    "price_rows",
    "price_source",
    "read_cases",
    "stack_of",
]

REALISM: Final = Path(__file__).parents[1] / "realism"


def read_cases(name: str) -> list[Case]:
    """Read ``realism/cases/<name>.yaml`` and ``<name>_more.yaml`` where there is one."""
    files = [REALISM / "cases" / f"{name}{part}.yaml" for part in ("", "_more")]
    return [case for path in files if path.exists() for case in read_case_file(path)]


@cache
def price_rows(provider: str) -> tuple[PriceRow, ...]:
    """Read a provider's price extract."""
    lines = (REALISM / "prices" / f"{provider}.jsonl").read_text(encoding="utf-8").splitlines()
    day = json.loads(lines[0])["read"]
    fields = {"provider": provider, "effective_from": day}
    return tuple(PriceRow.model_validate({**fields, **json.loads(line)}) for line in lines[1:])


@cache
def catalog() -> Catalog:
    """Return the built-in catalog, loaded once."""
    return Catalog.load_builtin()


def price_source(page_prices: Iterable[PagePrice] = ()) -> SnapshotPriceSource:
    """Return a price source over every extract, with a page's sample prices put in."""
    samples = list(page_prices)
    rows = [_sampled(row, samples) for provider in HOME_REGION for row in price_rows(provider)]
    headers = {
        provider: SnapshotHeader(
            provider=provider,
            source="realism",
            created_at=datetime(2026, 12, 25, tzinfo=UTC),
            row_count=len(price_rows(provider)),
            sha256_of_rows="0" * 64,
        )
        for provider in HOME_REGION
    }
    return SnapshotPriceSource(headers, rows)


def _sampled(row: PriceRow, samples: Iterable[PagePrice]) -> PriceRow:
    for sample in samples:
        if row.service == sample.service and filters_match(row.attributes, sample.filters):
            return row.model_copy(update={"usd_per_unit": sample.usd})
    return row


@cache
def official_prices() -> SnapshotPriceSource:
    """Return the price source over the checked-in extracts, built once."""
    return price_source()


def estimate(
    resources: Mapping[str, Mapping[str, Any]],
    usage: Mapping[str, Mapping[str, float]] | None = None,
    *,
    region: str | None = None,
    page_prices: Iterable[PagePrice] = (),
    flows: Sequence[Flow] = (),
    context: UsageContext | None = None,
    source: SnapshotPriceSource | None = None,
    **adjustments: Any,
) -> Estimate:
    """Estimate a stack written as attributes by address, from the figures given alone."""
    samples = list(page_prices)
    source = source or (price_source(samples) if samples else official_prices())
    graph = build_graph(stack_of(resources, region), catalog())
    engine = EstimateEngine(catalog(), source)
    figures = {address: dict(values) for address, values in (usage or {}).items()}
    settings = PricingAdjustments.model_validate({"worked_out_usage": False, **adjustments})
    return engine.estimate(graph, figures, settings, flows, context=context)
