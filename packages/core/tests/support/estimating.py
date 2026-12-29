"""Small graphs, catalogs and price sources for estimate engine tests.

Prices here are made up for tests and are not real provider prices.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from stackweight.catalog import Catalog
from stackweight.catalog.content import CatalogContent, Located
from stackweight.catalog.schema import (
    CostModel,
    ExpansionRule,
    FreeTypes,
    HiddenRule,
    UsageAssumption,
)
from stackweight.models.left_out import LeftOut
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

REF = "https://example.com/pricing/"


def attr(value: Any, source: Source = Source.CODE, reason: str | None = None) -> AttrValue:
    if source in (Source.ASSUMED, Source.UNKNOWN) and reason is None:
        reason = "test reason"
    return AttrValue(value=value, source=source, reason=reason)


def resource(
    address: str,
    type_: str | None = None,
    attrs: Mapping[str, Any] | None = None,
    *,
    provider: str | None = None,
    region: str | None = "us-east-1",
    zone: str | None = None,
    mode: str = "managed",
    derived_from: str | None = None,
) -> Resource:
    type_ = type_ or address.split(".")[-2] if "." in address else type_ or address
    provider = provider or {"azurerm": "azure", "google": "gcp"}.get(type_.split("_")[0], "aws")
    values = {k: v if isinstance(v, AttrValue) else attr(v) for k, v in (attrs or {}).items()}
    placement = Placement(
        region=attr(region) if region is not None else AttrValue.unknown("region not set"),
        zone=attr(zone) if zone is not None else AttrValue.unknown("zone not set"),
    )
    return Resource(
        address=address,
        provider=provider,
        type=type_,
        name=address.split(".")[-1],
        mode=mode,
        attributes=values,
        placement=placement,
        derived_from=derived_from,
    )


@dataclass
class SimpleGraph:
    """A graph with resources and placement read from each resource."""

    items: list[Resource]

    @property
    def resources(self) -> dict[str, Resource]:
        return {r.address: r for r in self.items}

    @property
    def left_out(self) -> list[LeftOut]:
        return []

    def zone_of(self, address: str) -> str | None:
        value = self.resources[address].placement.zone
        return value.value if isinstance(value.value, str) else None

    def zones_of(self, address: str) -> list[str]:
        value = self.resources[address].placement.zone.value
        if isinstance(value, str):
            return [value]
        return [z for z in value if isinstance(z, str)] if isinstance(value, list) else []

    def region_of(self, address: str) -> str | None:
        value = self.resources[address].placement.region
        return value.value if isinstance(value.value, str) else None


def cost_model(type_: str, *components: Mapping[str, Any], provider: str = "aws") -> CostModel:
    return CostModel.model_validate(
        {"type": type_, "provider": provider, "references": [REF], "components": list(components)}
    )


def component(
    id_: str = "hours",
    quantity: str = "730",
    service: str = "AmazonEC2",
    filters: Mapping[str, str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    price = {"service": service, "filters": dict(filters or {"usagetype": "*BoxUsage*"})}
    for key in ("unit", "term", "tie_break"):
        if key in extra:
            price[key] = extra.pop(key)
    return {
        "id": id_,
        "unit": extra.pop("qty_unit", "hour"),
        "quantity": quantity,
        "price": price,
        **extra,
    }


def hidden_rule(data: Mapping[str, Any]) -> HiddenRule:
    return HiddenRule.model_validate({"reference": REF, "explanation": "test rule", **data})


def make_catalog(
    models: Iterable[CostModel] = (),
    *,
    free: Iterable[str] = (),
    expansions: Iterable[Mapping[str, Any]] = (),
    hidden: Iterable[HiddenRule] = (),
    worked_out: Iterable[Mapping[str, Any]] = (),
) -> Catalog:
    content = CatalogContent()
    content.cost_models = [Located(f"{m.provider}/{m.type}.yaml", m.provider, m) for m in models]
    content.free = [
        Located(
            "aws/free.yaml",
            "aws",
            FreeTypes.model_validate({"references": [REF], "types": list(free)}),
        )
    ]
    content.expansions = [
        Located(
            "aws/expansions/x.yaml",
            "aws",
            ExpansionRule.model_validate({"reference": REF, "placement": "same", **e}),
        )
        for e in expansions
    ]
    content.hidden = [Located(f"{h.provider}/hidden/x.yaml", h.provider, h) for h in hidden]
    content.usage_assumptions = [
        Located(
            "aws/usage_assumptions.yaml",
            "aws",
            UsageAssumption.model_validate({"reference": REF, "range": [0.5, 2], **rule}),
        )
        for rule in worked_out
    ]
    return Catalog(content)


@dataclass
class MemoryPrices:
    """A price source over in-memory rows."""

    rows: list[tuple[PriceQuery, PricePoint]] = field(default_factory=list)
    specs: dict[tuple[str, str, str], InstanceSpec] = field(default_factory=dict)
    queries: list[PriceQuery] = field(default_factory=list)

    def add(
        self,
        sku: str,
        price: str,
        *,
        provider: str = "aws",
        service: str = "AmazonEC2",
        region: str = "us-east-1",
        unit: str = "Hrs",
        term: str = "on_demand",
        tier_start: str = "0",
        tier_end: str | None = None,
        **attributes: str,
    ) -> MemoryPrices:
        key = PriceQuery(
            provider=provider, service=service, region=region, unit=unit, filters={}, term=term
        )
        point = PricePoint(
            sku=sku,
            usd_per_unit=Decimal(price),
            unit=unit,
            tier_start=Decimal(tier_start),
            tier_end=Decimal(tier_end) if tier_end is not None else None,
            attributes=attributes,
            snapshot_id=f"snap-{provider}",
        )
        self.rows.append((key, point))
        return self

    def find(self, query: PriceQuery) -> list[PricePoint]:
        self.queries.append(query)
        return [
            point
            for key, point in self.rows
            if key.provider == query.provider
            and key.service == query.service
            and key.region == query.region
            and key.term == query.term
            and (query.unit is None or point.unit == query.unit)
            and filters_match(point.attributes, query.filters)
        ]

    def snapshot_id(self, provider: str) -> str:
        return f"snap-{provider}"

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        return self.specs.get((provider, instance_type, region))


class AnyPrice(MemoryPrices):
    """Every price asked for is a dollar, as only quantities matter here."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        named = {
            "usagetype" if name.startswith("usagetype") else name: value.strip("*")
            for name, value in query.filters.items()
            if not name.endswith("not_contains")
        }
        point = PricePoint(
            sku="any",
            usd_per_unit=Decimal(1),
            unit=query.unit or "each",
            tier_start=Decimal(0),
            tier_end=None,
            attributes={"usagetype": "any", **named},
            snapshot_id="any",
        )
        return [point]
