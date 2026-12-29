"""Compare estimates with the figures that providers print on their own pricing pages.

A case is a small stack, its usage, and what a page says it costs, with the page's address and
the day somebody read it. The repository keeps its cases beside the tests, which price them with
a small extract of the price lists; ``stackweight prices check`` prices them with a price file
as it was pulled. So a filter that finds the wrong row, a lost tier or a wrong unit shows, and so
does a page that has changed since.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError

from stackweight.catalog import Catalog
from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem
from stackweight.graph import build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.source import PriceSource
from stackweight.providers import provider_of_type

__all__ = [
    "HOME_REGION",
    "STATES",
    "Case",
    "CaseError",
    "Checked",
    "Expected",
    "Figure",
    "PagePrice",
    "UnitPrice",
    "check_case",
    "dollars",
    "read_cases",
    "stack_of",
]

HOME_REGION: Final = {"aws": "us-east-1", "azure": "eastus", "gcp": "us-central1"}
type State = Literal["same", "differs", "no price", "skipped"]
STATES: Final[tuple[State, ...]] = ("same", "differs", "no price", "skipped")
_CENT: Final = Decimal("0.0051")
"""Pages print whole cents: half a cent off is the same figure."""
_MORE: Final = 1.01
"""How much more is used to see what one more unit costs."""


class CaseError(StackweightError):
    """A file of cases cannot be read."""


class PagePrice(BaseModel):
    """A sample price the page uses in its example, for the rows that match ``filters``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    filters: dict[str, str]
    usd: Decimal


class UnitPrice(BaseModel):
    """A price as the page prints it.

    Attributes:
        usd: Dollars for the page's unit.
        times: How many of the page's units make one of the component's: 730 when the page has
            hours and the estimate months, 0.000001 when the page has a million requests.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    usd: Decimal
    times: Decimal = Decimal(1)


class Expected(BaseModel):
    """What the page says: a total, single lines, or the quantities that are billed.

    Attributes:
        total: Dollars for the lines in ``only`` (every line when it is empty).
        only: Component ids the page's total covers, when it leaves something out.
        lines: Dollars by component id, summed over the stack.
        quantities: Billed quantity by component id, summed over the stack.
        prices: What one more unit costs by component id, for a stack of one resource.
        within_percent: The difference allowed; 1 unless the page rounds its steps.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    total: Decimal | None = None
    only: list[str] = []
    lines: dict[str, Decimal] = {}
    quantities: dict[str, Decimal] = {}
    prices: dict[str, UnitPrice] = {}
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
        if provider is None:
            msg = f"no provider has a resource of type {kind}"
            raise CaseError(msg)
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
    # The graph needs nothing else of a stack.
    known: dict[str, Any] = {"resources": items, "edges": edges, "warnings": []}
    return ParsedStack.model_construct(**known)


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


def read_cases(path: Path) -> list[Case]:
    """Read a YAML file of cases.

    Raises:
        CaseError: When the file is not a list of cases.
    """
    try:
        return TypeAdapter(list[Case]).validate_python(yaml.safe_load(path.read_bytes()) or [])
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        msg = f"{path.name} is not a file of price checks: {str(exc).splitlines()[0]}"
        raise CaseError(msg) from exc


@dataclass(frozen=True, slots=True)
class Figure:
    """One figure of a page and the estimate's.

    Attributes:
        name: ``total`` or the component.
        page: Dollars on the page, in the component's unit for a price.
        ours: Dollars of the estimate.
        same: Whether they agree within what the case allows.
    """

    name: str
    page: Decimal
    ours: Decimal
    same: bool


@dataclass(frozen=True, slots=True)
class Checked:
    """What came of one case.

    Attributes:
        case: The case.
        state: ``same``; ``differs``; ``no price`` when a charge has none; ``skipped`` when the
            page works with sample prices of its own, or gives no dollars.
        figures: The figures compared.
        why: What is missing, for ``no price``.
    """

    case: Case
    state: State
    figures: tuple[Figure, ...] = ()
    why: str = ""


def check_case(case: Case, catalog: Catalog, prices: PriceSource) -> Checked:
    """Price ``case`` with ``prices`` and compare it with its page."""
    expect = case.expect
    if case.page_prices or (expect.total is None and not expect.lines and not expect.prices):
        return Checked(case, "skipped")
    engine = EstimateEngine(catalog, prices)
    graph = build_graph(stack_of(case.stack, case.region), catalog)
    settings = PricingAdjustments.model_validate({"worked_out_usage": False, **case.adjustments})

    def estimate(times: float) -> Estimate:
        usage: dict[str, dict[str, float | Unknown]] = {
            a: {k: v * times for k, v in f.items()} for a, f in case.usage.items()
        }
        return engine.estimate(graph, usage, settings)

    items = estimate(1).line_items
    missing = [
        f"{i.address} {i.component_id}: {i.reason}"
        for i in items
        if not i.priced
        and (not expect.prices or i.component_id in expect.prices)
        and (not expect.only or i.component_id in expect.only)
    ]
    if missing:
        return Checked(case, "no price", why="; ".join(missing[:3]))
    wanted: list[tuple[str, Decimal, Decimal]] = []
    if expect.total is not None:
        wanted.append(("total", expect.total, dollars(items, expect.only)))
    wanted += [(name, usd, dollars(items, [name])) for name, usd in expect.lines.items()]
    if expect.prices:
        more = estimate(_MORE).line_items
        for name, price in expect.prices.items():
            wanted.append((name, price.usd * price.times, _next_unit(items, more, name)))
    exact = set(expect.prices)
    figures = tuple(
        Figure(name, page, ours, _same(page, ours, expect.within_percent, cents=name not in exact))
        for name, page, ours in wanted
    )
    return Checked(case, "same" if all(f.same for f in figures) else "differs", figures)


def _same(page: Decimal, ours: Decimal, within_percent: Decimal, *, cents: bool) -> bool:
    allowed = abs(page) * within_percent / 100
    return abs(ours - page) <= (max(allowed, _CENT) if cents else allowed)


def _next_unit(items: list[LineItem], more: list[LineItem], component: str) -> Decimal:
    """Return what one more unit of ``component`` costs: past free amounts, in its own tier."""

    def summed(lines: list[LineItem]) -> tuple[Decimal, Decimal]:
        quantity = sum(
            (i.quantity or Decimal(0) for i in lines if i.component_id == component), Decimal(0)
        )
        return quantity, dollars(lines, [component])

    (used, cost), (used_more, cost_more) = summed(items), summed(more)
    if used_more != used:
        return (cost_more - cost) / (used_more - used)
    return cost / used if used else Decimal(0)
