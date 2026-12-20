from __future__ import annotations

from decimal import Decimal

from support.scenarios import scenario_catalog, scenario_prices, small_stack, uploads

from stackweight.benchmarks.model import BenchmarkEntry, SourceRef
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.drivers import LoadInputs
from stackweight.load.operations import Dimension
from stackweight.scenario.compare import compare
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

BENCH = LibraryBenchmarks(
    [
        BenchmarkEntry(
            id="fixture-only.s3",
            match={"provider": "aws", "type": "aws_s3_bucket"},
            dimension=Dimension.OBJECT_PUT_PER_S,
            capacity=1000,
            unit="ops/s",
            method="measured_public",
            source=SourceRef(
                title="fixture-only", url="https://example.com/f", retrieved="2026-01-01"
            ),
        )
    ]
)


def test_compare_deltas() -> None:
    evaluator = Evaluator(scenario_catalog(), scenario_prices(), BENCH)
    base = evaluator.evaluate(small_stack(), Scenario(name="base"), uploads(), with_sweep=False)
    other = evaluator.evaluate(
        small_stack(),
        Scenario(
            name="bigger",
            overrides={"aws_instance.web": {"instance_type": "m9.fictional"}},
            load_inputs=LoadInputs(driver_values={"users": 200}),
        ),
        uploads(),
        with_sweep=False,
    )
    c = compare(base, other)
    assert c.total_delta_usd == other.estimate.totals.total_usd - base.estimate.totals.total_usd
    by_address = {d.address: d for d in c.resource_deltas}
    web = by_address["aws_instance.web"]
    assert web.before_usd == Decimal("0.0416") * 730
    assert web.after_usd == Decimal("0.2") * 730
    bucket = by_address["aws_s3_bucket.media"]
    assert bucket.before_util_peak == 0.1
    assert bucket.after_util_peak == 0.2
    keys = {(d.address, d.component_id) for d in c.line_item_deltas}
    assert keys == {("aws_instance.web", "hours"), ("aws_s3_bucket.media", "puts")}


def test_compare_identical_is_empty() -> None:
    evaluator = Evaluator(scenario_catalog(), scenario_prices(), BENCH)
    a = evaluator.evaluate(small_stack(), Scenario(name="a"), None)
    c = compare(a, a)
    assert c.total_delta_usd == 0
    assert c.resource_deltas == [] and c.line_item_deltas == []


def test_compare_added_and_removed_items() -> None:
    evaluator = Evaluator(scenario_catalog(), scenario_prices(), BENCH)
    a = evaluator.evaluate(small_stack(), Scenario(name="a"), None)
    b = evaluator.evaluate(
        small_stack(), Scenario(name="b", toggles={"aws_instance.web": False}), None
    )
    c = compare(a, b)
    (item,) = c.line_item_deltas
    assert item.before_usd == Decimal("0.0416") * 730
    assert item.after_usd is None
