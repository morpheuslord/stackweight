"""The shop on EKS, priced with the provider's own rows and packed by hand.

One m7i.large leaves 1.93 cores and 7.1 GiB for pods. The network agent (50m), kube-proxy
(100m) and the shop's log agent (50m) run on every node, so 1.73 cores are left for the rest:

    web        3 x 250m    0.75
    sessions   3 x 250m    0.75   one on each node
    checkout   2 x 1000m   2.00   its migration container asks for a whole core
    catalogue  2 x 200m    0.40
    cart       2 x 100m    0.20   from the namespace's LimitRange
    CoreDNS    2 x 100m    0.20
                           ----
                           4.30   three nodes
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.kubernetes import SHOP, graph, prices
from support.platform_prices import catalog

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.kubernetes.model import ClusterFit

K = "kubernetes.kubernetes_"
WEB = f"{K}deployment.shop/web"
POOL = "aws_eks_node_group.general"
NODE_HOURS = Decimal("0.10605")  # m7i.large, Linux, ap-south-1


@pytest.fixture(scope="module")
def shop() -> StackGraph:
    return graph(SHOP)


def estimate(
    found: StackGraph,
    tmp_path: Path,
    usage: dict[str, dict[str, float]] | None = None,
    profile: tuple[float, ...] | None = None,
) -> Estimate:
    engine = EstimateEngine(catalog(), prices(tmp_path))
    context = UsageContext(time_profile=profile) if profile else None
    return engine.estimate(
        found, usage or {}, PricingAdjustments(free_allowances=False), context=context
    )


def cost(found: Estimate, address: str, component: str) -> Decimal | None:
    (item,) = [i for i in found.line_items if (i.address, i.component_id) == (address, component)]
    return item.monthly_usd


def fit(found: Estimate) -> ClusterFit:
    (cluster,) = found.clusters
    return cluster


def test_nodes_are_counted_once_and_priced_where_they_are_declared(
    shop: StackGraph, tmp_path: Path
) -> None:
    found = estimate(shop, tmp_path)
    assert fit(found).pools[0].nodes == 3
    assert cost(found, POOL, "instance_hours") == pytest.approx(3 * 730 * NODE_HOURS)
    assert cost(found, POOL, "node_volumes") == pytest.approx(Decimal("150") * Decimal("0.0912"))
    workloads = [i for i in found.line_items if i.address.startswith(K) and "#" not in i.address]
    assert workloads == []


def test_shares_and_unused_add_up_to_the_nodes(shop: StackGraph, tmp_path: Path) -> None:
    cluster = fit(estimate(shop, tmp_path))
    shares = sum((w.monthly_usd or Decimal(0) for w in cluster.workloads), Decimal(0))
    pool = cluster.pools[0].monthly_usd
    assert pool is not None and cluster.unused_usd is not None
    assert float(shares + cluster.unused_usd) == pytest.approx(float(pool))
    by_name = {w.address: w for w in cluster.workloads}
    checkout, web = by_name[f"{K}deployment.shop/checkout"], by_name[WEB]
    assert checkout.monthly_usd is not None and web.monthly_usd is not None
    # 2 cores and 1 GiB against 0.75 cores and 0.75 GiB, a core worth 7.46 GiB.
    ratio = (2 * 7.4607 + 1) / (0.75 * 7.4607 + 0.75)
    assert float(checkout.monthly_usd / web.monthly_usd) == pytest.approx(ratio, rel=1e-3)


def test_load_starts_pods_and_pods_start_nodes(shop: StackGraph, tmp_path: Path) -> None:
    busy = fit(estimate(shop, tmp_path, {WEB: {"cpu_ms_per_s": 2600}}))
    web = next(w for w in busy.workloads if w.address == WEB)
    assert web.pods == 16  # 2.6 cores / (65% of 250m)
    # 16 x 0.25 + 3.55 for the others = 7.55 cores on 1.73 each.
    assert busy.pools[0].nodes == 5


def test_autoscaled_nodes_follow_the_day(shop: StackGraph, tmp_path: Path) -> None:
    day = (0.0,) * 12 + (2.0,) * 12
    found = estimate(shop, tmp_path, {WEB: {"cpu_ms_per_s": 1300}}, day)
    pool = fit(found).pools[0]
    assert (pool.nodes_lowest, pool.nodes_highest) == (3, 5)
    assert pool.nodes == 4
    assert cost(found, POOL, "instance_hours") == pytest.approx(4 * 730 * NODE_HOURS)


def test_pods_beyond_the_largest_pool_wait(shop: StackGraph, tmp_path: Path) -> None:
    small = graph(
        SHOP / "manifests",
        ClusterChoice(cloud="aws", region="ap-south-1", node_type="m7i.large", nodes=3),
    )
    busy = fit(estimate(small, tmp_path, {WEB: {"cpu_ms_per_s": 9000}}))
    assert busy.pools[0].nodes == 3
    assert sum(w.pods for w in busy.waiting) > 0


def test_fargate_prices_each_pod(tmp_path: Path) -> None:
    choice = ClusterChoice(cloud="aws", region="ap-south-1", node_type="fargate")
    found = estimate(graph(SHOP / "manifests", choice), tmp_path)
    # sessions: 250m and 2 GiB + 256 MB for Kubernetes is over 0.25 vCPU's 2 GB: 0.5 and 3 GB.
    hours = 3 * 730
    pods = f"{K}stateful_set.shop/sessions#pods"
    assert cost(found, pods, "vcpu_hours") == pytest.approx(
        Decimal("0.5") * hours * Decimal("0.04256")
    )
    assert cost(found, pods, "memory_hours") == pytest.approx(3 * hours * Decimal("0.004655"))
    job = f"{K}cron_job.shop/nightly-export#pods"
    assert cost(found, job, "vcpu_hours") is None
    timed = estimate(
        graph(SHOP / "manifests", choice),
        tmp_path,
        {f"{K}cron_job.shop/nightly-export": {"run_minutes": 20}},
    )
    # 1 vCPU, 20 minutes, 365 nights a year.
    assert float(cost(timed, job, "vcpu_hours") or 0) == pytest.approx(
        365 / 12 * (20 / 60) * 0.04256, rel=1e-3
    )


def test_nothing_is_free_without_a_cluster(tmp_path: Path) -> None:
    found = estimate(graph(SHOP / "manifests"), tmp_path)
    assert found.totals.total_usd == 0
    assert found.clusters == []
    assert found.resource_states[WEB].value == "unpriced"
    assert "kubernetes_cluster.cluster" in found.resource_reasons[WEB]
