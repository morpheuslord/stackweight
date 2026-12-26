"""How many tasks, nodes and instances are paid for, from Terraform and from CloudFormation."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from support.estimating import MemoryPrices
from support.templates import parse

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import LineItem
from stackweight.graph.build import build_graph

CATALOG = Catalog.load_builtin()
REGION = "ap-south-1"


def _lines(tmp_path: Path, files: dict[str, str]) -> dict[str, LineItem]:
    """Return the charges by id, with a price of 1 USD for each unit that is asked for."""
    prices = MemoryPrices()
    price: dict[str, Any] = {"region": REGION}
    for name in ("Fargate-vCPU-Hours:perCPU", "Fargate-GB-Hours"):
        prices.add(name, "1", service="AmazonECS", usagetype=f"APS3-{name}", **price)
    node = "cache.m7g.large"
    prices.add(
        "node",
        "1",
        service="AmazonElastiCache",
        productFamily="Cache Instance",
        instanceType=node,
        cacheEngine="Valkey",
        usagetype=f"APS3-NodeUsage:{node}",
        **price,
    )
    graph = build_graph(parse(tmp_path, files), CATALOG)
    found = EstimateEngine(CATALOG, prices).estimate(graph, {}, PricingAdjustments())
    return {i.component_id: i for i in found.line_items}


TASKS = """
resource "aws_ecs_task_definition" "t" {
  family                   = "t"
  cpu                      = 1024
  memory                   = 2048
  requires_compatibilities = ["FARGATE"]
}
resource "aws_ecs_cluster" "c" { name = "c" }
"""
TEMPLATE = """
Resources:
  T:
    Type: AWS::ECS::TaskDefinition
    Properties: {Cpu: 1024, Memory: 2048, RequiresCompatibilities: [FARGATE]}
"""


def _strategy(entries: list[dict[str, Any]], block: str) -> str:
    names = {"CapacityProvider": "capacity_provider", "Weight": "weight"}
    return "".join(
        f"  {block} {{\n"
        + "".join(
            f'    {names[k]} = "{v}"\n' if isinstance(v, str) else f"    {names[k]} = {v}\n"
            for k, v in entry.items()
        )
        + "  }\n"
        for entry in entries
    )


def _entry(provider: str, weight: int) -> dict[str, Any]:
    return {"CapacityProvider": provider, "Weight": weight}


@pytest.mark.parametrize("on_cluster", [False, True])
@pytest.mark.parametrize("terraform", [False, True])
@pytest.mark.parametrize(
    ("strategy", "on_demand"),
    [
        ([_entry("FARGATE", 1)], 10),
        ([_entry("FARGATE_SPOT", 1)], None),
        ([_entry("machines", 1)], None),
    ],
)
def test_a_service_runs_on_its_own_or_its_clusters_providers(
    tmp_path: Path,
    strategy: list[dict[str, Any]],
    on_demand: int | None,
    terraform: bool,
    on_cluster: bool,
) -> None:
    service = "  desired_count = 10\n  cluster = aws_ecs_cluster.c.id\n"
    service += "  task_definition = aws_ecs_task_definition.t.arn\n"
    if terraform:
        key = "default_capacity_provider_strategy" if on_cluster else "capacity_provider_strategy"
        blocks = _strategy(strategy, key)
        text = f'provider "aws" {{ region = "{REGION}" }}\n{TASKS}'
        if on_cluster:
            text += 'resource "aws_ecs_cluster_capacity_providers" "p" {\n'
            text += f"  cluster_name = aws_ecs_cluster.c.name\n{blocks}}}\n"
            blocks = ""
        text += f'resource "aws_ecs_service" "s" {{\n  name = "s"\n{service}{blocks}}}\n'
        files = {"main.tf": text}
    else:
        own, shared = ("", f"DefaultCapacityProviderStrategy: {strategy}")
        if not on_cluster:
            own, shared = f", CapacityProviderStrategy: {strategy}", ""
        files = {
            "template.yaml": f"""{TEMPLATE}
  C: {{Type: AWS::ECS::Cluster, Properties: {{{shared}}}}}
  S:
    Type: AWS::ECS::Service
    Properties: {{Cluster: !Ref C, TaskDefinition: !Ref T, DesiredCount: 10{own}}}
"""
        }
    lines = _lines(tmp_path, files)
    paid = lines.get("fargate_vcpu")
    assert (paid.quantity if paid else None) == (Decimal(730 * on_demand) if on_demand else None)


def test_a_services_own_providers_win_over_the_clusters(tmp_path: Path) -> None:
    shared = "[{CapacityProvider: FARGATE, Weight: 1}]"
    lines = _lines(
        tmp_path,
        {
            "template.yaml": f"""{TEMPLATE}
  C: {{Type: AWS::ECS::Cluster, Properties: {{DefaultCapacityProviderStrategy: {shared}}}}}
  S:
    Type: AWS::ECS::Service
    Properties:
      Cluster: !Ref C
      TaskDefinition: !Ref T
      CapacityProviderStrategy: [{{CapacityProvider: machines, Weight: 1}}]
"""
        },
    )
    assert "fargate_vcpu" not in lines


def test_a_launch_type_wins_over_the_clusters_providers(tmp_path: Path) -> None:
    strategy = "[{CapacityProvider: FARGATE_SPOT, Weight: 1}]"
    lines = _lines(
        tmp_path,
        {
            "template.yaml": f"""{TEMPLATE}
  C: {{Type: AWS::ECS::Cluster, Properties: {{DefaultCapacityProviderStrategy: {strategy}}}}}
  S:
    Type: AWS::ECS::Service
    Properties: {{Cluster: !Ref C, TaskDefinition: !Ref T, LaunchType: FARGATE}}
"""
        },
    )
    assert lines["fargate_vcpu"].quantity == 730


@pytest.mark.parametrize(
    ("given", "nodes"),
    [
        ("", 1),
        ("NumCacheClusters: 3", 3),
        ("NumNodeGroups: 2, ReplicasPerNodeGroup: 1", 4),
        ("ReplicasPerNodeGroup: 2", 3),
        ("NodeGroupConfiguration: [{ReplicaCount: 1}, {ReplicaCount: 1}]", 4),
        ("NodeGroupConfiguration: [{ReplicaCount: 1}, {ReplicaCount: 3}]", 6),
        ("NodeGroupConfiguration: [{ReplicaCount: 1}, {}]", None),
    ],
)
def test_every_node_of_a_cache_is_paid_for(tmp_path: Path, given: str, nodes: int | None) -> None:
    common = "Engine: valkey, CacheNodeType: cache.m7g.large, ReplicationGroupDescription: c"
    own = f"{{{common}, {given}}}"
    text = (
        f"Resources:\n  G:\n    Type: AWS::ElastiCache::ReplicationGroup\n    Properties: {own}\n"
    )
    line = _lines(tmp_path, {"template.yaml": text})["node_hours"]
    assert line.quantity == (730 * nodes if nodes else None)


def test_replicas_without_a_number_of_shards_belong_to_one(tmp_path: Path) -> None:
    text = f"""
provider "aws" {{ region = "{REGION}" }}
resource "aws_elasticache_replication_group" "g" {{
  replication_group_id    = "g"
  description             = "g"
  engine                  = "valkey"
  node_type               = "cache.m7g.large"
  replicas_per_node_group = 2
}}
"""
    assert _lines(tmp_path, {"main.tf": text})["node_hours"].quantity == 730 * 3


def test_a_global_table_reads_at_its_own_replicas_capacity(tmp_path: Path) -> None:
    text = """
Resources:
  T:
    Type: AWS::DynamoDB::GlobalTable
    Properties:
      BillingMode: PROVISIONED
      WriteProvisionedThroughputSettings: &write
        WriteCapacityAutoScalingSettings: {MinCapacity: 40, MaxCapacity: 80}
      GlobalSecondaryIndexes:
        - {IndexName: a, WriteProvisionedThroughputSettings: *write}
        - {IndexName: b, WriteProvisionedThroughputSettings: *write}
      Replicas:
        - Region: us-east-1
          ReadProvisionedThroughputSettings: {ReadCapacityUnits: 900}
        - Region: ap-south-1
          ReadProvisionedThroughputSettings:
            ReadCapacityAutoScalingSettings: {MinCapacity: 50, MaxCapacity: 80}
          GlobalSecondaryIndexes:
            - {IndexName: b, ReadProvisionedThroughputSettings: {ReadCapacityUnits: 30}}
"""
    stack = parse(tmp_path, {"template.yaml": text})
    (table,) = stack.resources
    found = {k: v.value for k, v in table.attributes.items()}
    assert (found["read_capacity"], found["write_capacity"]) == (50, 40)
    assert found["replica"] == [{"region_name": "us-east-1"}]
    assert found["global_secondary_index"] == [
        {"name": "a", "write_capacity": 40},
        {"name": "b", "write_capacity": 40, "read_capacity": 30},
    ]


@pytest.mark.parametrize(
    ("written", "engine"),
    [("MySQL", "mysql"), ("aurora", "aurora-mysql"), ("postgres", "postgres")],
)
def test_an_engine_is_the_same_in_capitals(tmp_path: Path, written: str, engine: str) -> None:
    own = f"{{Engine: {written}, DBInstanceClass: db.m6i.large}}"
    text = f"Resources:\n  D: {{Type: AWS::RDS::DBInstance, Properties: {own}}}\n"
    (database,) = parse(tmp_path, {"template.yaml": text}).resources
    assert database.attributes["engine"].value == engine


@pytest.mark.parametrize(
    ("type_", "properties", "charge", "quantity"),
    [
        (
            "AWS::WAFv2::WebACL",
            "Rules: [{Name: b, Priority: 1, Statement: {ManagedRuleGroupStatement: "
            "{VendorName: AWS, Name: AWSManagedRulesBotControlRuleSet}}}]",
            "bot_control",
            1,
        ),
        (
            "AWS::AppRunner::Service",
            "SourceConfiguration: {AutoDeploymentsEnabled: true, CodeRepository: {}}",
            "automatic_deployments",
            1,
        ),
        (
            "AWS::KafkaConnect::Connector",
            "Capacity: {AutoScaling: {McuCount: 2, MinWorkerCount: 3, MaxWorkerCount: 5}}",
            "unit_hours",
            730 * 6,
        ),
    ],
)
def test_charges_that_hang_on_an_inner_setting(
    tmp_path: Path, type_: str, properties: str, charge: str, quantity: int
) -> None:
    text = f"Resources:\n  X: {{Type: {type_}, Properties: {{{properties}}}}}\n"
    graph = build_graph(parse(tmp_path, {"template.yaml": text}), CATALOG)
    (resource,) = graph.resources.values()
    model = CATALOG.cost_model(resource.type)
    assert model is not None
    (component,) = (c for c in model.components if c.id == charge)
    prices = MemoryPrices()
    name = component.price.filters.get("usagetype_name", "")
    prices.add("one", "1", service=component.price.service, region=REGION, usagetype=f"APS3-{name}")
    found = EstimateEngine(CATALOG, prices).estimate(graph, {}, PricingAdjustments())
    lines = {i.component_id: i for i in found.line_items}
    assert lines[charge].quantity == quantity
