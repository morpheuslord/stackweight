"""The ``services`` part of a definition: outside services, their price and their limits."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.estimating import resource
from support.platform_prices import catalog, price_source
from support.scenarios import make_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.definitions import compile_definitions
from stackweight.load.schema import DefinitionError
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

MONTH = 730 * 3600


def _definitions(services: str, steps: str = "", usage: str = "") -> str:
    call = steps or "{do: call, to: service.x, send: 1KB, receive: 9KB}"
    return f"""
version: 1
drivers: {{calls: {{kind: rate, value: 10, every: second}}}}
services: {{x: {services}}}
actions:
  work:
    rate: drivers.calls
    runs_on: aws_instance.api
    request: {{steps: [{call}]}}
relations: []
usage: [{usage}]
"""


def _evaluate(tmp_path: Path, text: str) -> Evaluation:
    stack = make_stack(
        [
            resource("aws_instance.api", attrs={"instance_type": "t3.micro"}),
            resource(
                "snowflake_warehouse.wh",
                attrs={"warehouse_size": "XSMALL"},
                provider="snowflake",
                region="global",
            ),
        ]
    )
    evaluator = Evaluator(catalog(), price_source(tmp_path), LibraryBenchmarks.load_builtin())
    scenario = Scenario(name="baseline", is_baseline=True)
    return evaluator.evaluate(stack, scenario, compile_definitions(text), with_sweep=False)


def _charges(evaluation: Evaluation, address: str) -> dict[str, Decimal]:
    return {
        i.component_id: round(i.monthly_usd, 2)
        for i in evaluation.estimate.line_items
        if i.address == address and i.monthly_usd is not None
    }


def test_each_part_of_a_declared_price_is_billed(tmp_path: Path) -> None:
    prices = (
        "{per_month: 49, per_hour: 0.10, per_call: '0.0001', per_gb_out: 0.09, per_gb_in: 0.02,"
        " per_gb_month: 0.25, included: {calls: 1000000, bytes_out: 100GB}}"
    )
    text = _definitions(
        f"{{kind: database, price: {prices}}}",
        usage="{target: service.x, figures: {stored_bytes: 40GB}}",
    )
    # 26.28 million calls a month, 1 KB in and 9 KB out each
    assert _charges(_evaluate(tmp_path, text), "service.x") == {
        "monthly_fee": Decimal("49.00"),
        "running_hours": Decimal("73.00"),
        "calls": Decimal("2528.00"),  # 25.28 million after the first million
        "data_out": Decimal("12.29"),  # 236.52 GB less 100
        "data_in": Decimal("0.53"),
        "storage": Decimal("10.00"),
    }


def test_a_warehouse_is_billed_by_credits_and_by_data_read(tmp_path: Path) -> None:
    text = _definitions(
        "{kind: warehouse, price: {per_credit: 3, per_tb_scanned: 5}}",
        steps="{do: scan, to: service.x, scan: 1MB}",
        usage="{target: service.x, figures: {credits_per_month: 20}}",
    )
    assert _charges(_evaluate(tmp_path, text), "service.x") == {
        "credits_used": Decimal("60.00"),
        "data_scanned": Decimal("131.40"),  # 26.28 TB of 10^12 bytes
    }


def test_a_price_can_be_given_to_a_resource_without_a_published_one(tmp_path: Path) -> None:
    plain = _evaluate(tmp_path, _definitions("{kind: api}"))
    assert _charges(plain, "snowflake_warehouse.wh") == {}
    text = _definitions(
        "{resource: snowflake_warehouse.wh, price: {per_month: 300}}",
        steps="{do: call, to: snowflake_warehouse.wh}",
    )
    assert _charges(_evaluate(tmp_path, text), "snowflake_warehouse.wh") == {
        "monthly_fee": Decimal("300.00")
    }


def test_a_catalog_type_is_priced_from_its_published_page(tmp_path: Path) -> None:
    text = _definitions(
        "{type: supabase_project, region: ap-south-1, attributes: {instance_size: small}}"
    )
    assert _charges(_evaluate(tmp_path, text), "service.x")["compute"] == Decimal("15.04")


def test_a_service_without_a_price_is_unknown_and_not_free(tmp_path: Path) -> None:
    evaluation = _evaluate(tmp_path, _definitions("{kind: api, label: Payments}"))
    item = next(i for i in evaluation.estimate.line_items if i.address == "service.x")
    assert not item.priced and item.monthly_usd is None
    assert (item.reason or "").startswith("not_published")


def test_a_declared_limit_counts_as_capacity(tmp_path: Path) -> None:
    evaluation = _evaluate(tmp_path, _definitions("{kind: api, limits: {service_call_per_s: 40}}"))
    assert evaluation.load is not None
    mine = next(u for u in evaluation.load.utilisation if u.address == "service.x")
    assert (mine.util_avg, mine.dimension) == (0.25, "service_call_per_s")


def test_the_wait_for_a_service_is_its_latency() -> None:
    defs = compile_definitions(_definitions("{kind: api, latency: 750ms}"))
    assert defs.latency_ms["work"] == 750


@pytest.mark.parametrize(
    ("service", "message"),
    [
        ("{}", "exactly one of"),
        ("{kind: api, type: supabase_project}", "exactly one of"),
        ("{kind: api, attributes: {a: 1}}", "only used with 'type'"),
        ("{type: supabase_project, price: {per_month: 1}}", "priced by the catalog"),
        ("{type: nobody_thing}", "no platform has resources"),
        ("{resource: a.b, label: X}", "only 'price', 'limits' and 'latency'"),
        ("{kind: api, price: {}}", "at least one amount"),
        ("{kind: api, price: {per_month: -1}}", "zero or more"),
        ("{kind: api, price: {per_month: cheap}}", "US dollars"),
        ("{kind: api, limits: {service_call_per_s: 0}}", "more than zero"),
    ],
)
def test_a_service_that_makes_no_sense_is_refused(service: str, message: str) -> None:
    with pytest.raises(DefinitionError) as caught:
        compile_definitions(_definitions(service))
    assert any(message in d.message for d in caught.value.diagnostics), caught.value.diagnostics


def test_a_priced_resource_is_named_by_its_address() -> None:
    with pytest.raises(DefinitionError) as caught:
        compile_definitions(_definitions("{resource: a.b, price: {per_month: 1}}"))
    assert "name that address instead" in caught.value.diagnostics[0].message
