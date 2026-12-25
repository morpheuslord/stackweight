"""The store as a chart costs what it costs as an overlay: same pods, same nodes."""

from __future__ import annotations

import shutil
from pathlib import Path

from support.kubernetes import STACKS, graph, prices
from support.platform_prices import catalog

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate


def test_chart_and_overlay_cost_the_same(tmp_path: Path) -> None:
    clouds, stacks = STACKS / "clouds", {}
    for name in ("chart", "overlay"):
        root = tmp_path / name
        shutil.copytree(clouds / "terraform" / "eks", root / "terraform")
        if name == "chart":
            shutil.copytree(STACKS / "chart", root / "store")
        else:
            shutil.copytree(clouds / "base", root / "base")
            shutil.copytree(clouds / "overlays" / "eks", root / "overlays" / "eks")
        stacks[name] = root
    source = prices(tmp_path)

    scheme = r"ingress.annotations.alb\.ingress\.kubernetes\.io/scheme"

    def estimate(root: Path) -> Estimate:
        settings = {
            "ingress.enabled": True,
            "ingress.className": "alb",
            scheme: "internet-facing",  # without it the controller makes an internal one
        }
        options = {"var_overrides": settings}
        found = graph(root, **(options if root.name == "chart" else {}))
        return EstimateEngine(catalog(), source).estimate(found, {}, PricingAdjustments())

    chart, overlay = estimate(stacks["chart"]), estimate(stacks["overlay"])
    assert chart.totals.total_usd == overlay.totals.total_usd > 0
    (left,), (right,) = chart.clusters, overlay.clusters
    assert left.pools == right.pools
    assert sorted((w.pods, w.monthly_usd or 0) for w in left.workloads) == sorted(
        (w.pods, w.monthly_usd or 0) for w in right.workloads
    )
