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
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, Flow, LineItem
from stackweight.graph import build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.providers import provider_of_type

REALISM: Final = Path(__file__).parents[1] / "realism"
HOME_REGION: Final = {"aws": "us-east-1", "azure": "eastus", "gcp": "us-central1"}


class PagePrice(BaseModel):
    """A sample price the page uses in its example, for the rows that match ``filters``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    usd: Decimal


class Expected(BaseModel):
    """What the page says: a total, single lines, or the quantities that are billed.

    Attributes:
        total: Dollars for the lines in ``only`` (every line when it is empty).
        only: Component ids the page's total covers, when it leaves something out.
        lines: Dollars by component id, summed over the stack.
        quantities: Billed quantity by component id, summed over the stack.
        within_percent: The difference allowed; 1 unless the page rounds its steps.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    total: Decimal | None = None
    only: list[str] = []
    lines: dict[str, Decimal] = {}
    quantities: dict[str, Decimal] = {}
    within_percent: Decimal = Decimal(1)


class Case(BaseModel):
    """One published example, or one hand calculation from published prices.

    Attributes:
        id: Unique, used as the test id.
        source: The provider's page with the example or the prices.
        read: The day the page was read.
        says: The page's own figures, or the hand calculation, in short.
        region: Where the stack is; the provider's home region when left out.
        stack: Attributes by address. A value ``{ref: <address>}`` refers to another resource.
        usage: Usage figures by address.
        adjustments: Project settings: the month's hours, free allowances, commitments.
        page_prices: Sample prices of the page that differ from the price list.
        expect: What must come out.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    source: HttpUrl
    read: date
    says: str = Field(min_length=1)
    region: str | None = None
    stack: dict[str, dict[str, Any]]
    usage: dict[str, dict[str, float]] = {}
    adjustments: dict[str, Any] = {}
    page_prices: list[PagePrice] = []
    expect: Expected


def read_cases(name: str) -> list[Case]:
    """Read ``realism/cases/<name>.yaml`` and ``<name>_more.yaml`` where there is one."""
    files = [REALISM / "cases" / f"{name}{part}.yaml" for part in ("", "_more")]
    texts = [path.read_text(encoding="utf-8") for path in files if path.exists()]
    return [Case.model_validate(item) for text in texts for item in yaml.safe_load(text)]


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


def _subnets(attributes: Mapping[str, Any]) -> dict[str, AttrValue]:
    """Place a resource in the subnets it names, as the parsers do."""
    named = attributes.get("subnet_ids")
    return {"subnet_id": AttrValue(value=named, source=Source.CODE)} if named else {}


def stack_of(resources: Mapping[str, Mapping[str, Any]], region: str | None = None) -> ParsedStack:
    """Build a parsed stack from attributes by address."""
    items: list[Resource] = []
    edges: list[Edge] = []
    for address, attributes in resources.items():
        kind, name = address.split(".", 1)
        provider = provider_of_type(kind)
        assert provider is not None, kind
        values: dict[str, AttrValue] = {}
        for key, value in attributes.items():
            if isinstance(value, dict) and set(value) == {"ref"}:
                edges.append(
                    Edge(
                        source=address, target=value["ref"], kind=EdgeKind.REFERENCE, attribute=key
                    )
                )
                values[key] = AttrValue.unknown("known after apply")
            else:
                values[key] = AttrValue(value=value, source=Source.CODE)
        place = region or HOME_REGION[provider]
        items.append(
            Resource(
                address=address,
                provider=provider,
                type=kind,
                name=name,
                attributes=values,
                placement=Placement(
                    region=AttrValue(value=place, source=Source.CODE),
                    **_subnets(attributes),
                ),
            )
        )
    return ParsedStack.model_construct(resources=items, edges=edges, warnings=[])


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


def dollars(items: Iterable[LineItem], only: Iterable[str] = ()) -> Decimal:
    """Sum the priced line items, or those whose component id is in ``only``."""
    wanted = set(only)
    return sum(
        (
            item.monthly_usd or Decimal(0)
            for item in items
            if not wanted or item.component_id in wanted
        ),
        Decimal(0),
    )
