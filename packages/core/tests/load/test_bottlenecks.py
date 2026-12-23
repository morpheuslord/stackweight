from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import pytest
from support.estimating import MemoryPrices
from support.loading import evaluate_utils

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, SourceRef
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.graph.build import StackGraph
from stackweight.load.bottlenecks import (
    Bottleneck,
    rank_bottlenecks,
    saturation_scales,
    with_saturation,
)
from stackweight.load.capacity import Utilisation, band_of
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.operations import Dimension
from stackweight.load.routing import DemandFigure

SOURCE = SourceRef(
    title="fixture-only", url="https://example.com/fixture", retrieved=date(2026, 1, 1)
)
API = Dimension.API_REQUEST_PER_S.value


def util(
    address: str, peak_demand: float, capacity: float | None, dimension: str = API
) -> Utilisation:
    demand = DemandFigure(
        per_s_avg=peak_demand, per_s_peak=peak_demand, trace_id="n1", by_action={}
    )
    if capacity is None:
        return Utilisation(
            address=address,
            dimension=dimension,
            demand=demand,
            capacity=None,
            util_avg=None,
            util_peak=None,
            band="not_assessable",
            reason="not assessable: none",
        )
    figure = CapacityFigure(
        value=capacity,
        entry_id="fixture-only.x",
        method="measured_public",
        source=SOURCE,
        unit="ops/s",
        scope="per_resource",
    )
    peak = peak_demand / capacity
    return Utilisation(
        address=address,
        dimension=dimension,
        demand=demand,
        capacity=figure,
        util_avg=peak,
        util_peak=peak,
        band=band_of(peak),
    )


def linear(current: Sequence[Utilisation]):
    def evaluate(scale: float) -> list[Utilisation]:
        return [
            util(u.address, u.demand.per_s_peak * scale, u.capacity.value if u.capacity else None)
            for u in current
        ]

    return evaluate


def test_ranking_by_peak() -> None:
    utils = [util("a", 50, 100), util("b", 125, 100), util("c", 10, None), util("d", 80, 100)]
    ranked = rank_bottlenecks(utils)
    assert [(b.address, b.rank) for b in ranked] == [("b", 1), ("d", 2), ("a", 3)]
    assert ranked[0].util_peak == pytest.approx(1.25)


def test_unbounded_ranks_first() -> None:
    unbounded = util("z", 1, 100).model_copy(update={"util_peak": None, "util_avg": None})
    ranked = rank_bottlenecks([util("a", 99, 100), unbounded])
    assert [b.address for b in ranked] == ["z", "a"]


def test_linear_saturation_scale() -> None:
    current = [util("b", 125, 100), util("a", 50, 100)]
    scales = saturation_scales(linear(current), current)
    assert scales[("b", API)] == (pytest.approx(0.8), "linear")
    assert scales[("a", API)] == (pytest.approx(2.0), "linear")


def test_linear_beyond_max_scale_has_no_saturation() -> None:
    current = [util("a", 1, 100_000)]
    assert saturation_scales(linear(current), current, max_scale=1000) == {}


def test_not_assessable_and_idle_pairs_are_skipped() -> None:
    current = [util("c", 10, None), util("e", 0, 100)]
    assert saturation_scales(linear(current), current) == {}


def test_nonlinear_saturation_by_bisection(stack_graph: StackGraph) -> None:
    defs = compile_definitions(
        """
version: 1
drivers:
  users: {kind: count, value: 100}
actions:
  act:
    rate: "drivers.users * drivers.users / 1000"
    ops: {api_request: 1}
relations:
  - op: api_request
    to: "aws_lb.api"
"""
    )
    lib = LibraryBenchmarks(
        [
            BenchmarkEntry(
                id="fixture-only.lb",
                match={"provider": "aws", "type": "aws_lb"},
                dimension=Dimension.API_REQUEST_PER_S,
                capacity=40,
                unit="ops/s",
                method="measured_public",
                source=SOURCE,
            )
        ]
    )

    def evaluate(scale: float) -> list[Utilisation]:
        return evaluate_utils(defs, stack_graph, lib, MemoryPrices(), LoadInputs(scale=scale))

    current = evaluate(1.0)
    pair = ("aws_lb.api", API)
    assert next(u.util_peak for u in current if (u.address, u.dimension) == pair) == pytest.approx(
        0.25
    )
    scale, method = saturation_scales(evaluate, current)[pair]
    assert method == "bisection"
    assert scale == pytest.approx(2.0, rel=0.002)


def _nonlinear(peak_at: dict[float, float | None]):
    """An evaluator whose utilisation is a step function, for edge cases."""

    def evaluate(scale: float) -> list[Utilisation]:
        u = util("a", scale * scale, 100)
        value = peak_at.get(scale, (scale * scale) / 100)
        return [u.model_copy(update={"util_peak": value})]

    return evaluate


def test_bisection_gives_up_beyond_max_scale() -> None:
    current = [util("a", 1, 100)]
    assert saturation_scales(_nonlinear({}), current, max_scale=4) == {}


def test_bisection_treats_unbounded_as_saturated() -> None:
    current = [util("a", 1, 100)]
    found = saturation_scales(_nonlinear({1.0: 0.01, 2.0: None}), current, max_scale=8)
    scale, method = found[("a", API)]
    assert method == "bisection"
    assert 1.0 < scale <= 2.0


def test_bisection_stops_when_pair_becomes_not_assessable() -> None:
    current = [util("a", 1, 100)]

    def evaluate(scale: float) -> list[Utilisation]:
        if scale == 1.0:
            return [util("a", 1, 100)]
        return [util("a", scale * scale, None)]

    assert saturation_scales(evaluate, current) == {}


def test_with_saturation_fills_scales() -> None:
    ranked = [
        Bottleneck(address="a", dimension=API, util_peak=1.25, rank=1),
        Bottleneck(address="b", dimension=API, util_peak=0.5, rank=2),
        Bottleneck(address="c", dimension=API, util_peak=0.1, rank=3),
    ]
    out = with_saturation(ranked, {("a", API): (0.8, "linear"), ("b", API): (3.0, "bisection")})
    assert [(b.saturation_scale, b.saturation_method) for b in out] == [
        (0.8, "linear"),
        (3.0, "bisection"),
        (None, None),
    ]


def test_saturation_reports_each_checked_pair() -> None:
    current = [util("b", 125, 100), util("c", 10, None), util("a", 50, 100)]
    calls: list[tuple[int, int]] = []
    scales = saturation_scales(
        linear(current), current, on_pair=lambda done, total: calls.append((done, total))
    )
    assert calls == [(0, 2), (1, 2), (2, 2)]
    assert set(scales) == {("a", API), ("b", API)}
