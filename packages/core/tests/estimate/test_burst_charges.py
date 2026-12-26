"""CPU time above the baseline of burstable databases, Kubernetes nodes and new machine families.

The prices are AWS's own of ap-south-1. A size of 2 vCPUs with a baseline of 20% keeps 0.4 of
them for nothing. Every vCPU hour more costs $0.05 on a T3 machine, $0.06 on T8i, $0.075 on a
database, $0.09 on Aurora and $0.144 on SQL Server.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest
from support.matrix_checks import lines_of, price_source, read

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import LineItem
from stackweight.graph.build import build_graph

ROWS = Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots" / "aws_burst.rows.jsonl"
PROVIDER = 'provider "aws" {\n  region = "ap-south-1"\n}\n'
POD = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  replicas: 4
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - {name: web, image: web, resources: {requests: {cpu: 900m, memory: 256Mi}}}
"""
CLUSTER = """
resource "aws_eks_cluster" "main" {
  name     = "main"
  role_arn = "arn:aws:iam::123456789012:role/eks"
  vpc_config { subnet_ids = ["subnet-1", "subnet-2"] }
}
resource "aws_eks_node_group" "small" {
  cluster_name   = aws_eks_cluster.main.name
  node_role_arn  = "arn:aws:iam::123456789012:role/node"
  subnet_ids     = ["subnet-1"]
  instance_types = ["t3.medium"]
  scaling_config {
    desired_size = 4
    min_size     = 4
    max_size     = 4
  }
}
"""


def _credits(
    folder: Path,
    code: str,
    usage: Mapping[str, Mapping[str, float]],
    profile: tuple[float, ...] | None = None,
) -> LineItem:
    folder.mkdir(exist_ok=True)
    (folder / "main.tf").write_text(PROVIDER + code, encoding="utf-8")
    catalog = Catalog.load_builtin()
    engine = EstimateEngine(catalog, price_source(lines_of(ROWS)))
    found = engine.estimate(
        build_graph(read(folder), catalog),
        usage,
        PricingAdjustments(free_allowances=False),
        context=UsageContext(time_profile=profile),
    )
    (line,) = [i for i in found.line_items if i.component_id == "cpu_credits"]
    return line


def _database(size: str, engine: str = "postgres") -> str:
    return (
        f'resource "aws_db_instance" "db" {{\n  engine = "{engine}"\n  allocated_storage = 20\n'
        f'  instance_class = "{size}"\n  license_model = "license-included"\n}}\n'
    )


@pytest.mark.parametrize(
    ("engine", "size", "cores", "hour", "above"),
    [
        ("postgres", "db.t4g.medium", 0.3, "0.075", "0"),
        ("postgres", "db.t4g.medium", 1.0, "0.075", "0.6"),
        ("mysql", "db.t3.medium", 1.0, "0.075", "0.6"),
        ("mariadb", "db.t3.micro", 1.0, "0.075", "0.8"),
        ("postgres", "db.t3.medium", 9.0, "0.075", "1.6"),
        ("sqlserver-ex", "db.t3.medium", 1.0, "0.144", "0.6"),
    ],
)
def test_a_database_pays_above_its_baseline(
    tmp_path: Path, engine: str, size: str, cores: float, hour: str, above: str
) -> None:
    usage = {"aws_db_instance.db": {"cpu_ms_per_s": 1000 * cores}}
    line = _credits(tmp_path, _database(size, engine), usage)
    assert line.priced, line.reason
    assert float(line.monthly_usd or 0) == pytest.approx(730 * float(above) * float(hour), abs=0.01)


def test_an_aurora_instance_pays_its_own_rate(tmp_path: Path) -> None:
    code = (
        'resource "aws_rds_cluster" "c" {\n  engine = "aurora-postgresql"\n}\n'
        'resource "aws_rds_cluster_instance" "one" {\n  cluster_identifier = aws_rds_cluster.c.id\n'
        '  engine = "aurora-postgresql"\n  instance_class = "db.t4g.medium"\n}\n'
    )
    line = _credits(tmp_path, code, {"aws_rds_cluster_instance.one": {"cpu_ms_per_s": 1000}})
    assert float(line.monthly_usd or 0) == pytest.approx(730 * 0.6 * 0.09, abs=0.01)


def test_the_new_families_burst_too(tmp_path: Path) -> None:
    code = 'resource "aws_instance" "a" {\n  ami = "ami-1"\n  instance_type = "t8i.small"\n}\n'
    line = _credits(tmp_path, code, {"aws_instance.a": {"cpu_ms_per_s": 1000}})
    assert float(line.monthly_usd or 0) == pytest.approx(730 * 0.6 * 0.06, abs=0.01)


def test_nodes_pay_for_the_cpu_time_of_their_pods(tmp_path: Path) -> None:
    """Four pods on four nodes that keep 1.6 vCPUs: 3 cores at work are 1.4 above that."""
    (tmp_path / "web.yaml").write_text(POD, encoding="utf-8")
    web = "kubernetes.kubernetes_deployment.default/web"
    quiet = _credits(tmp_path, CLUSTER, {web: {"cpu_ms_per_s": 1000}})
    assert quiet.monthly_usd == Decimal(0)
    busy = _credits(tmp_path, CLUSTER, {web: {"cpu_ms_per_s": 3000}})
    assert busy.address == "aws_eks_node_group.small"
    assert float(busy.monthly_usd or 0) == pytest.approx(730 * 1.4 * 0.05, abs=0.01)
    # A quiet night pays for a busy day: only the average counts.
    day = _credits(tmp_path, CLUSTER, {web: {"cpu_ms_per_s": 1500}}, (0.0,) * 12 + (2.0,) * 12)
    assert day.monthly_usd == Decimal(0)


def test_a_given_figure_wins(tmp_path: Path) -> None:
    usage = {"aws_db_instance.db": {"cpu_credit_vcpu_hours_per_month": 100, "cpu_ms_per_s": 9000}}
    line = _credits(tmp_path, _database("db.t3.small"), usage)
    assert line.monthly_usd == Decimal("7.50")
