"""Clusters whose machines Karpenter picks: your own NodePool, and EKS Auto Mode.

The shop's pods ask for 4.30 cores and 8.4 GiB with DNS, and its three sessions pods may not
share a node. On the test's price rows (ap-south-1, USD an hour):

    m5.large   0.101     3 nodes  0.303   the least
    m7i.large  0.10605   3 nodes  0.318
    c7i.large  0.08925   4 nodes  0.357   4 GiB leaves 3.0 GiB for pods
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.kubernetes import SHOP, graph, prices
from support.platform_prices import catalog

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, ResourceState
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.kubernetes.machines import Machine, machines, permitted

NODES = "kubernetes.kubernetes_node_pool.default#nodes"
CLUSTER = "aws_eks_cluster.shop"
POOL = """
apiVersion: karpenter.sh/v1
kind: NodePool
metadata: {name: default}
spec:
  template:
    spec:
      nodeClassRef: {group: karpenter.k8s.aws, kind: EC2NodeClass, name: default}
      requirements:
        - {key: karpenter.sh/capacity-type, operator: In, values: [%(capacity)s]}
        - {key: karpenter.k8s.aws/instance-category, operator: In, values: [c, m, r]}
        - {key: karpenter.k8s.aws/instance-generation, operator: Gt, values: ["4"]}
%(rules)s
  limits: {cpu: %(cpu)s}
---
apiVersion: karpenter.k8s.aws/v1
kind: EC2NodeClass
metadata: {name: default}
spec:
  blockDeviceMappings:
    - {deviceName: /dev/xvda, ebs: {volumeSize: 50Gi, volumeType: gp3}}
"""
AUTO = """
  compute_config {
    enabled    = true
    node_pools = ["general-purpose", "system"]
  }

  vpc_config {"""


def shop(tmp_path: Path, pool: str = "", *, auto: bool = False) -> Path:
    """Copy the shop without its node group, with a NodePool or EKS Auto Mode instead."""
    root = tmp_path / "stack"
    for source in [*SHOP.rglob("*.yaml"), *SHOP.rglob("*.tf")]:
        copy = root / source.relative_to(SHOP)
        copy.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8")
        if source.suffix == ".tf":
            start = text.index('resource "aws_eks_node_group"')
            text = text[:start] + text[text.index('resource "aws_db_instance"') :]
            text = text.replace("\n  vpc_config {", AUTO) if auto else text
        copy.write_text(text, encoding="utf-8")
    if pool:
        (root / "manifests" / "karpenter.yaml").write_text(pool, encoding="utf-8")
    return root


def node_pool(capacity: str = "on-demand", rules: str = "", cpu: int = 100) -> str:
    return POOL % {"capacity": capacity, "rules": rules, "cpu": cpu}


def estimate(root: Path, tmp_path: Path, choice: ClusterChoice | None = None) -> Estimate:
    engine = EstimateEngine(catalog(), prices(tmp_path))
    return engine.estimate(graph(root, choice), {}, PricingAdjustments(free_allowances=False))


def cost(found: Estimate, address: str, component: str) -> Decimal | None:
    (item,) = [i for i in found.line_items if (i.address, i.component_id) == (address, component)]
    return item.monthly_usd


def machine(found: Estimate, address: str = NODES) -> tuple[str | None, float | None]:
    (one,) = [p for p in found.clusters[0].pools if p.address == address]
    return one.machine, one.nodes


def test_karpenter_starts_the_machines_that_cost_least(tmp_path: Path) -> None:
    found = estimate(shop(tmp_path, node_pool()), tmp_path)
    assert machine(found) == ("m5.large", 3)
    assert cost(found, NODES, "instance_hours") == pytest.approx(3 * 730 * Decimal("0.101"))
    assert cost(found, NODES, "node_volumes") == pytest.approx(150 * Decimal("0.0912"))
    assert found.clusters[0].waiting == []


def test_the_machine_is_shown_as_an_assumption(tmp_path: Path) -> None:
    found = estimate(shop(tmp_path, node_pool()), tmp_path)
    (pool,) = found.clusters[0].pools
    assert pool.reason is not None
    assert pool.reason.startswith("m5.large is the type that carries these pods for the least")
    assert found.resource_states[NODES] is ResourceState.PRICED_WITH_ASSUMPTIONS


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        ("        - {key: kubernetes.io/arch, operator: In, values: [arm64]}", "m6g.large"),
        (
            "        - {key: node.kubernetes.io/instance-type, operator: In, values: [m7i.xlarge]}",
            "m7i.xlarge",
        ),
        ("        - {key: karpenter.k8s.aws/instance-cpu, operator: Gt, values: ['2']}", "xlarge"),
        (
            "        - {key: karpenter.k8s.aws/instance-family, operator: NotIn, "
            "values: [m5, m6i]}",
            "m7i.large",
        ),
    ],
)
def test_requirements_limit_the_choice(tmp_path: Path, rules: str, expected: str) -> None:
    name, _ = machine(estimate(shop(tmp_path, node_pool(rules=rules)), tmp_path))
    assert name is not None
    assert name.endswith(expected)


def test_the_cpu_limit_is_the_most_nodes(tmp_path: Path) -> None:
    found = estimate(shop(tmp_path, node_pool(cpu=4)), tmp_path)
    (pool,) = found.clusters[0].pools
    assert (pool.limit, pool.nodes) == (2, 2)
    assert found.clusters[0].waiting


def test_a_fixed_number_of_nodes_is_kept(tmp_path: Path) -> None:
    fixed = node_pool().replace("  limits: {cpu: 100}", "  replicas: 5")
    found = estimate(shop(tmp_path, fixed), tmp_path)
    assert machine(found) == ("m5.large", 5)
    assert cost(found, NODES, "instance_hours") == pytest.approx(5 * 730 * Decimal("0.101"))


def test_spot_nodes_are_priced_on_demand_only_when_on_demand_is_allowed(tmp_path: Path) -> None:
    either = estimate(shop(tmp_path, node_pool("spot, on-demand")), tmp_path)
    assert cost(either, NODES, "instance_hours") == pytest.approx(3 * 730 * Decimal("0.101"))
    (pool,) = either.clusters[0].pools
    assert pool.reason is not None
    assert "allows spot nodes" in pool.reason


def test_no_machine_fits_says_so(tmp_path: Path) -> None:
    rule = "        - {key: karpenter.k8s.aws/instance-size, operator: In, values: [48xlarge]}"
    found = estimate(shop(tmp_path, node_pool(rules=rule)), tmp_path)
    (pool,) = found.clusters[0].pools
    assert pool.nodes is None
    assert pool.reason is not None
    assert "no machine that its NodePool allows" in pool.reason


def test_auto_mode_adds_its_fee_and_no_agents(tmp_path: Path) -> None:
    found = estimate(shop(tmp_path, auto=True), tmp_path)
    nodes = f"{CLUSTER}#general_purpose"
    assert machine(found, nodes) == ("m5.large", 3)
    assert machine(found, f"{CLUSTER}#system")[1] == 0
    assert cost(found, nodes, "auto_mode_hours") == pytest.approx(3 * 730 * Decimal("0.01212"))
    (cluster,) = found.clusters
    assert cluster.unused_usd is not None
    shares = sum((w.monthly_usd or Decimal(0) for w in cluster.workloads), Decimal(0))
    pools = sum((p.monthly_usd or Decimal(0) for p in cluster.pools), Decimal(0))
    assert float(shares + cluster.unused_usd) == pytest.approx(float(pools))
    assert "outside pods" in cluster.notes[0]


def test_manifests_with_a_node_pool_need_only_a_region(tmp_path: Path) -> None:
    root = shop(tmp_path, node_pool()) / "manifests"
    asked = graph(root).resources["kubernetes.kubernetes_cluster.cluster"]
    assert set(asked.attributes) >= {"cloud", "region"}
    assert "node_type" not in asked.attributes
    choice = ClusterChoice(cloud="aws", region="ap-south-1")
    assert machine(estimate(root, tmp_path, choice)) == ("m5.large", 3)


def test_requirements_are_read_from_the_machines_name(tmp_path: Path) -> None:
    listed: list[Machine] = machines(prices(tmp_path), "ap-south-1")
    names = {m.name for m in listed}
    assert {"m5.large", "m7g.large", "g5.xlarge", "c4.large"} <= names

    def allowed(key: str, operator: str, *values: str) -> set[str]:
        rule = {"key": key, "operator": operator, "values": list(values)}
        arch = {"key": "kubernetes.io/arch", "operator": "In", "values": ["amd64", "arm64"]}
        return {m.name for m in permitted([rule, arch], listed)}

    prefix = "karpenter.k8s.aws/instance-"
    assert allowed(prefix + "category", "In", "g") == {"g5.xlarge"}
    assert allowed(prefix + "gpu-count", "Exists") == {"g5.xlarge"}
    assert allowed(prefix + "generation", "Lt", "5") == {"c4.large", "t3.medium", "t4g.medium"}
    assert allowed(prefix + "size", "NotIn", "large", "medium") == {
        n for n in names if n.endswith("xlarge")
    }
    assert allowed("example.com/anything", "In", "x") == names
