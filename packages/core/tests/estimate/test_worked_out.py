"""Usage figures nobody gave, worked out from the stack and its load."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import pytest
from support.estimating import MemoryPrices, SimpleGraph, component, cost_model, make_catalog
from support.estimating import resource as item

from stackweight.cli.estimate_table import render_table
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import Estimate, Flow, ResourceState, estimate_json

RECORDER = "aws_config_configuration_recorder.r"
BUCKETS = ["aws_s3_bucket.a", "aws_s3_bucket.b"]


def _metered(type_: str, key: str = "events", **more: Any) -> Any:
    return cost_model(
        type_,
        component("events", f"usage.{key}", usage_keys=[key], qty_unit="event", **more),
    )


def _rule(value: str, type_: str = "aws_config_configuration_recorder", **more: Any) -> Any:
    given = {"types": [type_], "usage_key": "events", "value": value, "reason": "Assumed: x"}
    return {**given, **more}


def _estimate(
    rules: list[Mapping[str, Any]],
    usage: dict[str, dict[str, float]] | None = None,
    *,
    models: list[Any] | None = None,
    resources: list[Any] | None = None,
    context: UsageContext | None = None,
    flows: list[Flow] | None = None,
    prices: MemoryPrices | None = None,
    **adjustments: Any,
) -> Estimate:
    catalog = make_catalog(
        models or [_metered("aws_config_configuration_recorder")],
        free=["aws_s3_bucket"],
        worked_out=rules,
    )
    prices = prices or MemoryPrices().add("event", "0.01", usagetype="BoxUsage")
    graph = SimpleGraph(resources or [item(RECORDER), *(item(b) for b in BUCKETS)])
    settings = PricingAdjustments.model_validate(adjustments)
    return EstimateEngine(catalog, prices).estimate(
        graph, usage or {}, settings, flows or (), context=context
    )


def test_a_rule_gives_the_figure_with_its_range_and_reason() -> None:
    found = _estimate([_rule("stack.resources * 100")])
    (line,) = found.line_items
    assert (line.quantity, line.monthly_usd) == (300, Decimal("3.00"))
    assert line.input_sources == {"usage.events": "assumed"}
    assert line.worked_out is not None
    assert (line.worked_out.low_usd, line.worked_out.high_usd) == (Decimal("1.5"), Decimal(6))
    (figure,) = line.worked_out.figures
    assert (figure.key, figure.value, figure.low, figure.high) == ("events", 300, 150, 600)
    assert figure.reason == "Assumed: x"
    assert found.resource_states[RECORDER] is ResourceState.PRICED_WITH_ASSUMPTIONS
    assert found.worked_out is not None
    assert found.worked_out.model_dump(mode="json") == {
        "usd": "3.00",
        "low_usd": "1.50",
        "high_usd": "6.00",
        "lines": 1,
    }


def test_a_figure_given_by_hand_wins() -> None:
    found = _estimate([_rule("stack.resources * 100")], {RECORDER: {"events": 7}})
    (line,) = found.line_items
    assert (line.quantity, line.worked_out, found.worked_out) == (7, None, None)
    assert "worked_out" not in estimate_json(found)


def test_switched_off_the_figure_is_asked_for() -> None:
    found = _estimate([_rule("stack.resources * 100")], worked_out_usage=False)
    (line,) = found.line_items
    assert line.reason == f"unknown_input: usage figure events is not set for {RECORDER}"
    assert found.resource_states[RECORDER] is ResourceState.UNPRICED


@pytest.mark.parametrize(
    "value",
    [
        "stack.requests_per_month * 2.0",  # there is no load
        "attrs.size_gb * 2.0",  # the code does not say
        "usage.other",  # nobody knows it
        "0.0 - 5.0",
        "'many'",
    ],
)
def test_a_rule_that_cannot_be_worked_out_leaves_the_figure_asked_for(value: str) -> None:
    (line,) = _estimate([_rule(value)]).line_items
    assert not line.priced
    assert line.worked_out is None


def test_the_first_rule_that_applies_is_used() -> None:
    rules = [_rule("1", when="has(attrs.daily)"), _rule("stack.types['aws_s3_bucket']"), _rule("9")]
    assert _estimate(rules).line_items[0].quantity == 2


def test_a_type_the_stack_does_not_have_counts_as_none() -> None:
    (line,) = _estimate([_rule("stack.types['aws_lambda_function'] * 3")]).line_items
    assert (line.priced, line.monthly_usd) == (True, 0)
    assert line.worked_out is not None


def test_a_rule_uses_what_another_gave_and_doubts_add_up() -> None:
    models = [
        cost_model(
            "aws_config_configuration_recorder",
            component("events", "usage.events", usage_keys=["events"]),
            component("checks", "usage.checks", usage_keys=["checks"]),
        )
    ]
    rules = [_rule("usage.events * 10", usage_key="checks"), _rule("100")]
    checks, _ = _estimate(rules, models=models).line_items
    assert checks.worked_out is not None
    (figure,) = checks.worked_out.figures
    assert (figure.value, figure.low, figure.high) == (1000, 250, 4000)


def test_a_rule_that_tests_for_a_figure_waits_for_it() -> None:
    other = _rule("5", usage_key="calls")
    rules = [_rule("has(usage.calls) ? usage.calls : 1", range=[1, 1]), other]
    assert _estimate(rules).line_items[0].quantity == 5
    assert _estimate(rules[:1]).line_items[0].quantity == 1


def test_the_load_gives_requests_and_bytes_out() -> None:
    rule = _rule("stack.requests_per_month + stack.bytes_out_per_month")
    flow = Flow(source=BUCKETS[0], target="internet", bytes_per_month=40)
    inside = Flow(source=BUCKETS[0], target=BUCKETS[1], bytes_per_month=1000)
    context = UsageContext(requests_per_month=2)
    found = _estimate([rule], context=context, flows=[flow, inside])
    assert found.line_items[0].quantity == 42


def test_what_a_free_first_tier_covers_is_not_counted_as_worked_out() -> None:
    prices = MemoryPrices()
    prices.add("event", "0", usagetype="BoxUsage", tier_end="200")
    prices.add("event", "0.01", usagetype="BoxUsage", tier_start="200")
    other = "aws_config_configuration_recorder.other"
    resources = [item(RECORDER), item(other)]
    # One recorder's 200 events are given and use the free tier up, so all of the other's cost.
    found = _estimate([_rule("300")], {other: {"events": 200}}, resources=resources, prices=prices)
    assert found.totals.total_usd == Decimal("3.00")
    assert found.worked_out is not None
    total = found.worked_out
    assert (total.usd, total.low_usd, total.high_usd) == (3, Decimal("1.5"), 6)


def test_the_range_holds_the_worked_out_part_at_its_ends_and_counts_no_line_twice() -> None:
    other = "aws_config_configuration_recorder.other"
    resources = [item(RECORDER), item(other)]
    found = _estimate([_rule("300")], {other: {"events": 200}}, resources=resources)
    # $2.00 is given, so 0.7 to 1.5 times that; $3.00 is worked out, from $1.50 to $6.00.
    assert found.totals.total_usd == 5
    assert found.range_usd == (Decimal("2.90"), Decimal("9.00"))


def test_a_discount_and_a_free_first_tier_reach_the_worked_out_part_of_the_range() -> None:
    prices = MemoryPrices()
    prices.add("event", "0", usagetype="BoxUsage", tier_end="100")
    prices.add("event", "0.01", usagetype="BoxUsage", tier_start="100")
    found = _estimate([_rule("300")], prices=prices, discount_pct={"aws": 10})
    # Nothing is given, so both ends are the worked-out ones: 50 and 500 events are paid for.
    assert found.worked_out is not None
    assert found.range_usd == (Decimal("0.45"), Decimal("4.50"))
    assert found.range_usd == (found.worked_out.low_usd, found.worked_out.high_usd)


def test_a_sweep_gets_the_same_total() -> None:
    catalog = make_catalog(
        [_metered("aws_config_configuration_recorder")], worked_out=[_rule("stack.resources * 100")]
    )
    prices = MemoryPrices().add("event", "0.01", usagetype="BoxUsage")
    engine, graph = EstimateEngine(catalog, prices), SimpleGraph([item(RECORDER)])
    settings, context = PricingAdjustments(), UsageContext()
    whole = engine.estimate(graph, {}, settings).totals.total_usd
    total = engine.total(graph, {}, settings, (), frozenset(), PricingMemo(), context)
    assert total == (whole, 0)


def test_the_table_says_what_was_worked_out_and_why() -> None:
    text = render_table(_estimate([_rule("stack.resources * 100")]))
    assert "of which worked out: $3.00, between $1.50 and $6.00" in text
    assert f"  events of {RECORDER} ($3.00): Assumed: x" in text


def test_a_load_balancer_keeps_its_connections_open_for_the_idle_timeout() -> None:
    model = cost_model(
        "aws_lb", component("lcu", "usage.lcu_hours_per_month", usage_keys=["lcu_hours_per_month"])
    )
    balancer = item("aws_lb.b", attrs={"load_balancer_type": "application"})
    usage = {"aws_lb.b": {"requests_per_month": 2_628_000_000.0, "bytes_processed_per_month": 0.0}}
    # 1,000 requests a second open 100 connections, each for 60 seconds: 6,000 of 3,000 a unit,
    # and 100 of 25 new ones a unit, which is more.
    (line,) = _estimate([], usage, models=[model], resources=[balancer]).line_items
    assert line.quantity == 4 * 730


def test_one_charge_with_a_price_makes_a_resource_partly_priced() -> None:
    model = cost_model(
        "aws_vpc_endpoint",
        component("hours", "730"),
        component("data", "usage.events", usage_keys=["events"]),
    )
    found = _estimate([], models=[model], resources=[item("aws_vpc_endpoint.e")])
    counts = found.coverage.counts
    assert (counts[ResourceState.PRICED], counts[ResourceState.UNPRICED]) == (1, 0)
    assert (found.coverage.partly_priced, found.coverage.charges_without_price) == (1, 1)
    assert found.coverage.score == 0.5
    text = render_table(found)
    assert "50% of resources (1 priced, 1 of them only in part, " in text
