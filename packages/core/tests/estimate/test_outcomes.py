"""Line items shared between resources that are alike are the ones each would get alone."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

import pytest
from support.estimating import (
    MemoryPrices,
    SimpleGraph,
    attr,
    component,
    cost_model,
    hidden_rule,
    make_catalog,
    resource,
)
from support.realism import HOME_REGION, catalog, official_prices

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.components import ComponentRequest, Outcomes, price_component
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.hidden import hidden_components
from stackweight.estimate.model import Estimate, Flow
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.providers import provider_of_type

ASSUMED = attr(8, Source.ASSUMED)


@pytest.fixture
def alone(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Estimate]:
    """Estimate with nothing shared between resources or components."""

    def estimate(engine: EstimateEngine, *args: Any) -> Estimate:
        with monkeypatch.context() as patch:
            patch.setattr(Outcomes, "for_one_like", lambda _s, _g, _f, _k, build: build())
            patch.setattr(Outcomes, "price", lambda _s, c, r, p: price_component(c, r, p))
            return engine.estimate(*args)

    return estimate


VARIANTS: tuple[dict[str, Any], ...] = (
    {},
    {"size": 1},
    {"size": True},
    {"size": "1"},
    {"size": 1.0},
    {"size": AttrValue.unknown("var.size has no value")},
    {"size": AttrValue.unknown("var.other has no value")},
    {"size": ASSUMED},
    {"size": 8},
    {"size": [{"gb": 1}]},
    {"size": [{"gb": "${x.y}"}]},
    {"size.gb": 1},
    {"size": 1, "tags": {"name": "a"}},
)


def test_resources_that_differ_in_a_value_are_priced_apart(alone: Callable[..., Estimate]) -> None:
    made = make_catalog(
        [
            cost_model(
                "aws_thing",
                component("a", "attrs.size * usage.hours", usage_keys=["hours"]),
                component("b", "1", when="has(attrs.size)"),
                component("c", "attrs.size[0].gb"),
                component("d", "2", when='region == "us-east-1"'),
                component("e", "3", filters={"usagetype": "BoxUsage:${attrs.size}"}),
            )
        ],
        hidden=[
            hidden_rule(
                {
                    "id": "aws.sized",
                    "provider": "aws",
                    "scope": "resource",
                    "applies_to": ["aws_thing"],
                    "when": 'has(resource.attrs.size) && resource.zone != "us-east-1b"',
                    "components": [component("extra", "resource.attrs.size")],
                }
            )
        ],
    )
    items: list[Resource] = []
    usage: dict[str, dict[str, float | Unknown]] = {}
    for n, attrs in enumerate(VARIANTS * 2):
        for region, zone in (("us-east-1", None), ("eu-west-1", None), ("us-east-1", "us-east-1b")):
            address = f"aws_thing.x{len(items)}"
            items.append(resource(address, attrs=attrs, region=region, zone=zone))
            if n % 3:
                usage[address] = {"hours": float(n % 2)}
    prices = (
        MemoryPrices()
        .add("ONE", "0.1", usagetype="BoxUsage:1")
        .add("TRUE", "0.2", usagetype="BoxUsage:true")
        .add("EU", "0.3", region="eu-west-1", usagetype="BoxUsage:1")
    )
    engine = EstimateEngine(made, prices)
    args = (SimpleGraph(items), usage, PricingAdjustments())
    shared = engine.estimate(*args)
    assert shared == alone(engine, *args)
    assert len(shared.line_items) > len(items)


def test_every_type_of_the_catalog_prices_alike_resources_as_it_would_alone(
    alone: Callable[..., Estimate],
) -> None:
    pick = random.Random(7)
    items: list[Resource] = []
    usage: dict[str, dict[str, float | Unknown]] = {}
    for model in catalog().cost_models():
        provider = provider_of_type(model.type)
        if provider not in HOME_REGION:
            continue
        keys = sorted({k for c in model.components for k in c.usage_keys})
        for n in range(3):
            address = f"{model.type}.x{n}"
            attrs = {"instance_type": pick.choice(["m5.large", "t3.micro"]), "tags": {"n": str(n)}}
            region = HOME_REGION[provider]
            items.append(resource(address, attrs=attrs, provider=provider, region=region))
            if n:
                usage[address] = {k: float(100 + i) for i, k in enumerate(keys)}
    engine = EstimateEngine(catalog(), official_prices())
    args = (SimpleGraph(items), usage, PricingAdjustments())
    assert engine.estimate(*args) == alone(engine, *args)


def test_a_price_is_looked_up_once_for_alike_resources() -> None:
    made = make_catalog([cost_model("aws_thing", component())])
    prices = MemoryPrices().add("ONE", "0.1", usagetype="BoxUsage")
    graph = SimpleGraph([resource(f"aws_thing.x{n}") for n in range(20)])
    engine = EstimateEngine(made, prices)
    found = engine.estimate(graph, {}, PricingAdjustments())
    assert [i.address for i in found.line_items] == sorted(graph.resources)
    assert len(prices.queries) == 1


def test_new_prices_are_seen_by_the_next_estimate() -> None:
    made = make_catalog([cost_model("aws_thing", component())])
    prices = MemoryPrices().add("ONE", "0.1", usagetype="BoxUsage")
    graph = SimpleGraph([resource("aws_thing.x")])
    engine = EstimateEngine(made, prices)
    before = engine.estimate(graph, {}, PricingAdjustments()).totals.total_usd
    prices.rows.clear()
    prices.add("ONE", "0.2", usagetype="BoxUsage")
    assert engine.estimate(graph, {}, PricingAdjustments()).totals.total_usd == 2 * before


def test_a_component_gives_each_flow_its_own_line() -> None:
    model = cost_model("aws_thing", component(quantity="flow.bytes_per_month"))
    outcomes = Outcomes()
    prices = MemoryPrices().add("ONE", "0.1", usagetype="BoxUsage")
    flows = [Flow(source="a", target=t, bytes_per_month=5) for t in ("b", "c")]
    lines = [
        outcomes.price(
            model.components[0],
            ComponentRequest(
                address="a",
                provider="aws",
                region="us-east-1",
                activation={"flow": {"bytes_per_month": flow.bytes_per_month}},
                sources={},
                category="hidden",
                flow=flow,
            ),
            prices,
        )
        for flow in flows
    ]
    assert [line.item.flow for line in lines if line is not None] == flows


def _flow_rule(id_: str, when: str, **extra: Any) -> Any:
    rule = {"id": id_, "title": id_, "provider": "aws", "scope": "flow", "when": when}
    rule |= {"applies_to": ["*"], **extra}
    return hidden_rule({"components": [component(quantity="flow.bytes_per_month")], **rule})


def test_flows_that_share_a_decision_are_charged_as_each_would_alone() -> None:
    """A rule that reads the source's attributes or the bytes is decided for each flow."""
    rules = [
        _flow_rule("aws.zone", "flow.crosses_zone"),
        _flow_rule("aws.region", "flow.crosses_region", unless="flow.target_type == 'aws_c'"),
        _flow_rule("aws.out", "flow.leaves_provider"),
        _flow_rule("aws.paid", "has(flow.source_attrs.tier) && flow.source_attrs.tier == 'paid'"),
        _flow_rule("aws.much", "flow.bytes_per_month > 5.0"),
    ]
    made = make_catalog([], hidden=rules)
    prices = MemoryPrices().add("ONE", "0.1", usagetype="BoxUsage")
    prices.add("TWO", "0.2", usagetype="BoxUsage", region="eu-west-1")
    places: list[dict[str, Any]] = [
        {"zone": "us-east-1a"},
        {"zone": "us-east-1b"},
        {"zone": None},
        {"region": "eu-west-1", "zone": "eu-west-1a"},
        {"zone": "us-east-1a", "attrs": {"tier": "paid"}},
        {"zone": "us-east-1a", "attrs": {"tier": AttrValue.unknown("var.tier has no value")}},
    ]
    graph = SimpleGraph(
        [resource(f"aws_{t}.x{n}", **place) for t in "bc" for n, place in enumerate(places)]
    )
    ends = [*graph.resources, "internet"]
    flows = [
        Flow(source=a, target=b, bytes_per_month=n)
        for a in graph.resources
        for b in ends
        for n in (1, 10)
        if a != b
    ]
    together = hidden_components(graph, {}, flows, made, prices)
    each = [line for flow in flows for line in hidden_components(graph, {}, [flow], made, prices)]
    assert [line.item for line in together] == [line.item for line in each]
    fired = {line.item.rule_id for line in together}
    assert fired == {rule.id for rule in rules}
