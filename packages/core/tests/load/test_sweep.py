from __future__ import annotations

import itertools
from decimal import Decimal

import pytest

from stackweight.estimate.model import Flow
from stackweight.load.sweep import (
    COARSE_POINTS,
    LoadBasis,
    Sweep,
    refinement_order,
    run_sweep,
    sweep_scales,
)


def test_run_sweep_reports_each_point() -> None:
    calls: list[tuple[int, int]] = []

    def at(scale: float) -> tuple[Decimal | None, dict[str, float]]:
        return Decimal(str(scale)), {}

    sweep = run_sweep(at, [1.0, 2.0, 3.0], on_point=lambda done, total: calls.append((done, total)))
    assert calls == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert [p.total_usd for p in sweep.points] == [Decimal("1.0"), Decimal("2.0"), Decimal("3.0")]


def test_run_sweep_computes_coarse_points_first_and_reports_them() -> None:
    seen: list[float] = []
    partials: list[Sweep] = []

    def at(scale: float) -> tuple[Decimal | None, dict[str, float]]:
        seen.append(scale)
        return None, {"a|cpu": scale / 10}

    scales = sweep_scales()
    sweep = run_sweep(at, scales, on_partial=partials.append)
    assert seen[:3] == [scales[0], scales[19], scales[9]]
    assert sorted(seen) == scales
    assert [p.scale for p in sweep.points] == scales
    assert len(partials) == 1
    partial = partials[0].points
    assert len(partial) == COARSE_POINTS
    assert [p.scale for p in partial] == sorted(p.scale for p in partial)
    assert partial[0].scale == scales[0] and partial[-1].scale == scales[-1]


def test_no_partial_for_a_short_sweep() -> None:
    partials: list[Sweep] = []
    run_sweep(lambda s: (None, {}), [1.0, 2.0], on_partial=partials.append)
    assert partials == []


@pytest.mark.parametrize("n", [0, 1, 2, 3, 5, 20, 33])
def test_refinement_order_is_a_permutation_spread_over_the_range(n: int) -> None:
    order = refinement_order(n)
    assert sorted(order) == list(range(n))
    if n >= 3:
        assert order[:2] == [0, n - 1]
        assert order[2] == (n - 1) // 2
    if n >= 20:
        first = sorted(order[:COARSE_POINTS])
        gaps = [b - a for a, b in itertools.pairwise(first)]
        assert max(gaps) <= n // 2


def _basis() -> LoadBasis:
    """Two actions: ``a`` loads the api, ``b`` loads the api and a bucket and sends bytes."""
    return LoadBasis(
        peaks={"a": {"api|cpu": 0.01}, "b": {"api|cpu": 0.02, "bucket|put": 0.5}},
        unbounded=frozenset({"nat|network_bps"}),
        usage={"a": {}, "b": {"bucket": {"puts": 100.0}}},
        flows={"a": {}, "b": {("api", "internet", "nat", False): 1000.0}},
    )


def test_basis_adds_actions_up_at_their_rates() -> None:
    peaks, usage, flows = _basis().at({"a": 10.0, "b": 2.0})
    assert peaks == pytest.approx({"api|cpu": 0.14, "bucket|put": 1.0})
    assert usage == {"bucket": {"puts": 200.0}}
    assert flows == [Flow(source="api", target="internet", via="nat", bytes_per_month=2000.0)]


def test_basis_with_an_action_at_rate_zero_keeps_its_pairs_at_zero() -> None:
    peaks, usage, flows = _basis().at({"a": 10.0, "b": 0.0})
    assert peaks == pytest.approx({"api|cpu": 0.1, "bucket|put": 0.0})
    assert usage == {"bucket": {"puts": 0.0}}
    assert flows == []  # a flow carrying no bytes is not priced


def test_basis_leaves_out_unbounded_pairs() -> None:
    peaks, _, _ = _basis().at({"a": 1.0, "b": 1.0})
    assert "nat|network_bps" not in peaks
