"""The plain-text evaluation table."""

from support.scenarios import scenario_catalog, scenario_prices, small_stack, uploads

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.cli.evaluate_table import render_evaluation
from stackweight.cli.tables import percent, scale
from stackweight.load.sweep import Sweep, SweepPoint
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

BASE = Scenario(name="baseline", is_baseline=True)


def evaluator() -> Evaluator:
    return Evaluator(scenario_catalog(), scenario_prices(), LibraryBenchmarks([]))


def test_number_formats() -> None:
    assert percent(None) == "unbounded"
    assert percent(0.5) == "50.0%"
    assert scale(None) == "-"
    assert scale(2.3333) == "2.33x"


def test_cost_only_evaluation_has_no_load_sections() -> None:
    text = render_evaluation(evaluator().evaluate(small_stack(), BASE, None), "baseline")
    assert "Total:" in text
    assert "Bottlenecks" not in text and "Unserved" not in text


def test_no_capacities_means_no_bottlenecks() -> None:
    e = evaluator().evaluate(small_stack(), BASE, uploads(), with_sweep=False)
    text = render_evaluation(e, "baseline")
    assert "Bottlenecks: none (no resource dimension has a capacity to compare with)" in text
    assert "Not assessable: 1 resource dimension\n" in text


def test_sweep_point_without_figures() -> None:
    e = evaluator().evaluate(small_stack(), BASE, uploads(), with_sweep=False)
    sweep = Sweep(points=[SweepPoint(scale=1.0, total_usd=None, util_peak={})])
    text = render_evaluation(e.model_copy(update={"sweep": sweep}), "baseline")
    sweep_rows = text.split("Sweep:\n")[1].splitlines()
    assert sweep_rows[1].split() == ["1x", "-", "-", "-"]
