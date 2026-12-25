"""The shop on EKS under load, with every limit worked out by hand.

4,000 shoppers open 3 pages a minute: 200 requests a second, 400 at peak.

- web uses 9 ms a page: 3.6 cores at peak. Its autoscaler keeps pods at 65% of the 250m they
  ask for, 0.1625 cores each, so it wants 22.2 pods and may have 20: 110.8%. The pods' own
  limit of one core each is 20 cores: 18%.
- catalogue uses 5 ms a page: 2 cores at peak, and its two pods may use half a core each,
  from the namespace's LimitRange: 200%.
- checkout uses 30 ms for 1.11 orders a second: 0.067 cores at peak of the 2.4 its two pods may use.
- At peak the pods ask for 8.35 cores and a node has 1.73 left for them, so they fill 4.83
  of the 10 nodes the group may have. They run on 6 nodes of 2 cores: 5.67 cores of 12.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from support.kubernetes import SHOP, prices
from support.platform_prices import catalog

from stackweight.benchmarks.source import LayeredBenchmarks, LibraryBenchmarks, load_entries
from stackweight.load.bottlenecks import Bottleneck
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.keys import pair_key
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

DEFINITIONS = Path(__file__).parents[1] / "fixtures" / "definitions" / "kubernetes_shop.yaml"
K = "kubernetes.kubernetes_"
WEB, CATALOGUE = f"{K}deployment.shop/web", f"{K}deployment.shop/catalogue"
CHECKOUT = f"{K}deployment.shop/checkout"
BALANCER = f"{K}ingress.shop/web#load_balancer"
POOL = "aws_eks_node_group.general"


@pytest.fixture(scope="module")
def stack() -> ParsedStack:
    return parse_stack(SHOP, ParseOptions())


@pytest.fixture(scope="module")
def definitions() -> CompiledDefinitions:
    return compile_definitions(DEFINITIONS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def evaluator(tmp_path_factory: pytest.TempPathFactory) -> Evaluator:
    source = prices(tmp_path_factory.mktemp("prices"))
    return Evaluator(catalog(), source, LibraryBenchmarks.load_builtin())


@pytest.fixture(scope="module")
def found(evaluator: Evaluator, stack: ParsedStack, definitions: CompiledDefinitions) -> Evaluation:
    return evaluator.evaluate(stack, Scenario(name="baseline"), definitions)


def row(found: Evaluation, address: str, dimension: str) -> Utilisation:
    assert found.load is not None
    (one,) = [u for u in found.load.utilisation if (u.address, u.dimension) == (address, dimension)]
    return one


def rank(found: Evaluation, address: str, dimension: str) -> Bottleneck:
    assert found.load is not None
    (one,) = [b for b in found.load.bottlenecks if (b.address, b.dimension) == (address, dimension)]
    return one


@pytest.mark.parametrize(
    ("address", "dimension", "expected"),
    [
        (CATALOGUE, "cpu_ms_per_s", 2.0),
        (WEB, "pods", 3.6 / 0.1625 / 20),
        (WEB, "cpu_ms_per_s", 3.6 / 20),
        (CHECKOUT, "cpu_ms_per_s", 0.0667 / 2.4),
        (POOL, "nodes", 8.35 / 1.73 / 10),
        (POOL, "cpu_ms_per_s", 5.667 / 12),
    ],
)
def test_each_limit_is_what_the_manifests_and_the_nodes_allow(
    found: Evaluation, address: str, dimension: str, expected: float
) -> None:
    assert row(found, address, dimension).util_peak == pytest.approx(expected, rel=2e-3)


def test_what_breaks_first_is_the_pod_limit_then_the_autoscaler(found: Evaluation) -> None:
    assert found.load is not None
    first, second = found.load.bottlenecks[:2]
    assert (first.address, first.dimension) == (CATALOGUE, "cpu_ms_per_s")
    assert (second.address, second.dimension) == (WEB, "pods")


def test_scales_at_which_they_are_full(found: Evaluation) -> None:
    catalogue, web = rank(found, CATALOGUE, "cpu_ms_per_s"), rank(found, WEB, "pods")
    assert (catalogue.saturation_scale, catalogue.saturation_method) == (0.5, "linear")
    assert web.saturation_scale == pytest.approx(20 * 0.1625 / 3.6)
    # web stops at 20 pods, so the nodes never fill however much the load grows
    assert rank(found, POOL, "nodes").saturation_scale is None
    # ...but their cores do: 12 cores on the 6 nodes that 20 web pods need
    cores = rank(found, POOL, "cpu_ms_per_s")
    assert cores.saturation_method == "bisection"
    assert cores.saturation_scale == pytest.approx(12 / 5.667, rel=2e-3)


def test_the_database_outside_the_cluster_is_compared_with_its_connections(
    found: Evaluation,
) -> None:
    database = row(found, "aws_db_instance.catalogue", "connections")
    # (200/s x 60 ms + 1.11/s x 450 ms) x 2 at peak; 8 GiB / 9531392 bytes allows 901
    assert database.demand.per_s_peak == pytest.approx(25.0)
    assert database.capacity is not None
    assert database.capacity.value == pytest.approx(8 * 1024**3 / 9531392)


def test_requests_sent_to_the_ingress_arrive_at_its_load_balancer(found: Evaluation) -> None:
    assert found.load is not None
    assert row(found, BALANCER, "api_request_per_s").demand.per_s_avg == pytest.approx(
        201.111, 1e-4
    )
    addresses = {u.address for u in found.load.utilisation}
    assert f"{K}ingress.shop/web" not in addresses
    assert f"{K}service.shop/catalogue" not in addresses
    hops = {(h.source, h.target) for h in found.load.routing.hops}
    assert {("internet", BALANCER), (BALANCER, WEB), (WEB, CATALOGUE)} <= hops


def test_the_estimate_follows_the_load(found: Evaluation) -> None:
    (cluster,) = found.estimate.clusters
    pods = {w.address: w.pods for w in cluster.workloads}
    assert pods[WEB] == 12  # 1.8 cores on average, 0.1625 each
    # 6.55 cores would fit 4 nodes of 1.73. But each zone takes 4 web pods, so both checkout
    # pods (a core each) go where a second node is, and the third sessions pod finds no node
    # of its own: 5.
    assert cluster.pools[0].nodes == 5


def test_the_sweep_meets_the_same_limits(found: Evaluation) -> None:
    assert found.sweep is not None
    points = found.sweep.points
    web = [p.util_peak[pair_key(WEB, "pods")] for p in points]
    assert web == pytest.approx([p.scale * 3.6 / 3.25 for p in points])
    nodes = [p.util_peak[pair_key(POOL, "nodes")] for p in points]
    assert nodes == sorted(nodes)
    assert nodes[-1] == pytest.approx(8.35 / 17.3, rel=2e-3)
    assert [p.total_usd for p in points] == sorted(p.total_usd for p in points if p.total_usd)


def evaluate(
    evaluator: Evaluator, stack: ParsedStack, definitions: CompiledDefinitions, **settings: object
) -> Evaluation:
    scenario = Scenario.model_validate({"name": "changed", **settings})
    return evaluator.evaluate(stack, scenario, definitions, with_sweep=False)


def test_a_small_node_group_fills_and_pods_wait(
    evaluator: Evaluator, stack: ParsedStack, definitions: CompiledDefinitions
) -> None:
    small = {POOL: {"scaling_config": [{"desired_size": 3, "min_size": 3, "max_size": 4}]}}
    found = evaluate(evaluator, stack, definitions, overrides=small)
    nodes = row(found, POOL, "nodes")
    assert nodes.demand.per_s_peak == 6
    assert nodes.util_peak == pytest.approx(6 / 4)
    full = rank(found, POOL, "nodes").saturation_scale
    assert full is not None
    assert full < 1
    before = LoadInputs(scale=full * 0.98)
    calm = evaluate(evaluator, stack, definitions, overrides=small, load_inputs=before)
    assert calm.load is not None
    assert (row(calm, POOL, "nodes").util_peak or 0) < 1


def test_pods_without_a_node_carry_no_cost(
    evaluator: Evaluator, stack: ParsedStack, definitions: CompiledDefinitions
) -> None:
    fixed = {POOL: {"scaling_config": [{"desired_size": 3, "min_size": 3, "max_size": 3}]}}
    found = evaluate(evaluator, stack, definitions, overrides=fixed)
    (cluster,) = found.estimate.clusters
    waiting = {w.address: w.pods for w in cluster.waiting}
    pods = {w.address: w.pods for w in cluster.workloads}
    assert waiting[WEB] > 0
    assert pods[WEB] + waiting[WEB] == 12


def test_a_quota_counts_as_the_autoscalers_limit(
    evaluator: Evaluator, tmp_path: Path, definitions: CompiledDefinitions
) -> None:
    for source in SHOP.rglob("*"):
        if source.is_file() and source.suffix in (".yaml", ".tf"):
            copy = tmp_path / source.relative_to(SHOP)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "manifests" / "zz-quota.yaml").write_text(
        "apiVersion: v1\nkind: ResourceQuota\nmetadata: {name: cap, namespace: shop}\n"
        'spec: {hard: {pods: "16"}}\n',
        encoding="utf-8",
    )
    found = evaluate(evaluator, parse_stack(tmp_path, ParseOptions()), definitions)
    pods = row(found, WEB, "pods")
    assert pods.capacity is not None
    assert pods.capacity.entry_id == "kubernetes.resource_quota"
    assert pods.capacity.value < 20
    assert pods.util_peak is not None
    assert pods.util_peak > 1


def test_a_measured_figure_wins_over_the_manifest(
    tmp_path: Path, stack: ParsedStack, definitions: CompiledDefinitions
) -> None:
    measured = load_entries(
        """
- id: ours.web_requests
  match: {provider: kubernetes, type: kubernetes_deployment, namespace: shop, name: web}
  dimension: api_request_per_s
  capacity: 500
  unit: ops/s
  method: user_measured
  source: {title: our own test, retrieved: 2026-12-20}
"""
    )
    benchmarks = LayeredBenchmarks(measured, LibraryBenchmarks.load_builtin())
    found = evaluate(Evaluator(catalog(), prices(tmp_path), benchmarks), stack, definitions)
    assert row(found, WEB, "api_request_per_s").util_peak == pytest.approx(400 / 500)


def test_what_cannot_be_compared_says_what_to_do(found: Evaluation) -> None:
    reason = row(found, WEB, "api_request_per_s").reason
    assert reason is not None
    assert "measure it and import" in reason
