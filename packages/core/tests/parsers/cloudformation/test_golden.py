"""Golden tests: full-size templates parse to their reviewed ``expected.parsed.json``.

Regenerate with ``pytest --update-golden`` and review every changed line against the
templates. The two stacks that have a Terraform twin are compared with it instead, in
``test_cloudformation_terraform_parity``.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

import pytest
from support.templates import by_address, codes, types, value

from stackweight.catalog.loader import Catalog
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import StackParser

STACKS = Path(__file__).parents[2] / "fixtures" / "stacks"
FIXED = datetime(2026, 12, 1, tzinfo=UTC)
GOLDEN = "expected.parsed.json"
CASES = (
    "cdk/staged_app",
    "cloudformation/data_pipeline",
    "cloudformation/eks_platform",
    "cloudformation/fargate_service",
    "cloudformation/serverless_app",
    "cloudformation/static_site",
    "cloudformation/three_tier",
)


@cache
def fixture(name: str) -> ParsedStack:
    stack = StackParser(clock=lambda: FIXED).parse(STACKS / name, ParseOptions())
    return stack.model_copy(update={"created_at": FIXED, "tool_version": "test"})


@pytest.mark.parametrize("name", CASES)
def test_golden(name: str, tmp_path: Path, request: pytest.FixtureRequest) -> None:
    work = tmp_path / "stack"
    shutil.copytree(STACKS / name, work, ignore=shutil.ignore_patterns(GOLDEN))
    got = StackParser(clock=lambda: FIXED).parse(work, ParseOptions())
    got = got.model_copy(update={"created_at": FIXED, "tool_version": "test"})
    data = json.loads(got.to_canonical_json())
    golden = STACKS / name / GOLDEN
    if request.config.getoption("--update-golden"):
        golden.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    assert data == json.loads(golden.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", CASES)
def test_nothing_is_warned_about(name: str) -> None:
    stack = fixture(name)
    assert codes(stack) == []
    build_graph(stack, Catalog.load_builtin())


def linked(stack: ParsedStack) -> dict[str, Resource]:
    """Return the resources with what they take from one another."""
    graph = build_graph(stack, Catalog.load_builtin())
    return by_address(stack.model_copy(update={"resources": list(graph.resources.values())}))


def test_three_tier() -> None:
    stack = fixture("cloudformation/three_tier")
    found = linked(stack)
    assert stack.unknowns == []
    assert types(stack).count("aws_nat_gateway") == 2
    fleet = found["aws_autoscaling_group.ServerFleet"]
    assert (value(fleet, "desired_capacity"), value(fleet, "instance_type")) == (2, "m7g.large")
    assert fleet.attributes["instance_type"].source is Source.DERIVED
    zone = found["aws_subnet.PublicSubnet1"].placement.zone
    assert (zone.value, zone.source) == ("eu-west-1a", Source.ASSUMED)
    assert value(found["aws_subnet.DataSubnet2"], "cidr_block") == "10.60.80.0/20"
    cache_nodes = found["aws_elasticache_replication_group.Cache"]
    assert value(cache_nodes, "num_cache_clusters") == 2
    writer = found["aws_rds_cluster_instance.DatabaseWriter"]
    assert value(writer, "engine") == "aurora-postgresql"
    (volume,) = value(found["aws_launch_template.ServerTemplate"], "block_device_mappings")
    assert volume["ebs"] == [{"volume_type": "gp3", "volume_size": 40}]


def test_fargate_service_asks_for_its_network_once() -> None:
    stack = fixture("cloudformation/fargate_service")
    asked = {u.variable for u in stack.unknowns if u.fillable and u.address is None}
    assert asked == {"AWS::Region", "PrivateSubnets", "PublicSubnets", "VpcId"}
    found = by_address(stack)
    worker = found["aws_ecs_task_definition.WorkerTask"]
    assert (value(worker, "cpu"), value(worker, "memory")) == ("512", "1024")
    service = found["aws_ecs_service.WorkerService"]
    assert value(service, "desired_count") == 1
    (strategy,) = value(service, "capacity_provider_strategy")
    assert strategy["capacity_provider"].startswith("FARGATE")
    assert service.attributes["desired_count"].source is Source.DEFAULT
    orders = found["aws_dynamodb_table.Orders"]
    assert (value(orders, "read_capacity"), value(orders, "write_capacity")) == (50, 25)


def test_eks_platform_reads_the_network_stack() -> None:
    found = linked(fixture("cloudformation/eks_platform"))
    cluster = found["cluster.yml:aws_eks_cluster.Cluster"]
    region = cluster.placement.region
    assert (region.value, region.source) == ("eu-north-1", Source.DERIVED)
    nodes = found["cluster.yml:aws_eks_node_group.AppNodes"]
    assert value(nodes, "instance_types") == ["m7i.xlarge"]
    assert (value(nodes, "disk_size"), value(nodes, "capacity_type")) == (100, "SPOT")
    target = found["cluster.yml:aws_efs_mount_target.SharedFilesTarget"]
    assert target.placement.zone.value == "eu-north-1a"


def test_serverless_app_takes_its_settings_from_samconfig() -> None:
    stack = fixture("cloudformation/serverless_app")
    found = by_address(stack)
    assert {r.placement.region.value for r in stack.resources} == {"eu-central-1"}
    logs = found["aws_cloudwatch_log_group.ApiLogs"].attributes["retention_in_days"]
    assert (logs.value, logs.source) == (30, Source.VARIABLE)
    bucket = found["aws_s3_bucket.Uploads"]
    assert value(bucket, "bucket") == "photos-uploads"
    thumbnails = found["aws_lambda_function.MakeThumbnail"]
    assert value(thumbnails, "memory_size") == 2048
    links = {(e.source.partition(".")[2], e.target.partition(".")[2]) for e in stack.edges}
    assert ("aws_s3_bucket.Uploads", "aws_lambda_function.MakeThumbnail") in links


def test_staged_app_keeps_the_stages_apart() -> None:
    stack = fixture("cdk/staged_app")
    found = by_address(stack)
    regions = {r.placement.region.value for a, r in found.items() if ".Prod/" in a}
    assert regions == {"eu-central-1"}
    beta, prod = (found[f"aws_lambda_function.{s}/Shop/Handler"] for s in ("Beta", "Prod"))
    assert (value(beta, "memory_size"), value(prod, "memory_size")) == (512, 1024)
    assert "replica" not in found["aws_dynamodb_table.Prod/Shop/Orders"].attributes
    assert "aws_sqs_queue.Prod/Shop/Reports/Queue" in found
