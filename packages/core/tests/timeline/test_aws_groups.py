"""AWS services that are groups of machines: read alike from every format, and followed."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import links_of, read_scaling

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.source import InstanceSpec
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.facts import value_of
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.result import PoolSeries, Timeline
from stackweight.timeline.rules import scaling_of

PROVIDER = 'provider "aws" {\n  region = "us-east-1"\n}\n'
MACHINES = {"m6i.large": (2, 8), "r6g.large": (2, 16), "m5.xlarge": (4, 16), "r7g.large": (2, 13)}


def target(resource_id: str, dimension: str, low: int, high: int) -> str:
    return f"""
resource "aws_appautoscaling_target" "it" {{
  min_capacity       = {low}
  max_capacity       = {high}
  resource_id        = {resource_id}
  scalable_dimension = "{dimension}"
  service_namespace  = "{dimension.split(":")[0]}"
}}
"""


def policy(metric: str, value: float, more: str = "") -> str:
    return f"""
resource "aws_appautoscaling_policy" "it" {{
  name               = "it"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.it.resource_id
  scalable_dimension = aws_appautoscaling_target.it.scalable_dimension
  service_namespace  = aws_appautoscaling_target.it.service_namespace
  target_tracking_scaling_policy_configuration {{
    target_value = {value}
    {more}
    predefined_metric_specification {{
      predefined_metric_type = "{metric}"
    }}
  }}
}}
"""


def cluster(engine: str, kind: str, readers: int = 1) -> str:
    return f"""
resource "{kind}" "main" {{
  cluster_identifier = "main"
  engine             = "{engine}"
}}
resource "{kind}_instance" "writer" {{
  cluster_identifier = {kind}.main.id
  instance_class     = "db.r6g.large"
  engine             = "{engine}"
}}
resource "{kind}_instance" "readers" {{
  count              = {readers}
  cluster_identifier = {kind}.main.id
  instance_class     = "db.r6g.large"
  engine             = "{engine}"
}}
"""


AURORA = (
    cluster("aurora-postgresql", "aws_rds_cluster")
    + target('"cluster:${aws_rds_cluster.main.cluster_identifier}"',
             "rds:cluster:ReadReplicaCount", 1, 5)
    + policy("RDSReaderAverageCPUUtilization", 60)
)  # fmt: skip
AURORA_CF = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Main:
    Type: AWS::RDS::DBCluster
    Properties: {DBClusterIdentifier: main, Engine: aurora-postgresql}
  Writer:
    Type: AWS::RDS::DBInstance
    Properties: {DBClusterIdentifier: !Ref Main, DBInstanceClass: db.r6g.large,
                 Engine: aurora-postgresql}
  Reader:
    Type: AWS::RDS::DBInstance
    Properties: {DBClusterIdentifier: !Ref Main, DBInstanceClass: db.r6g.large,
                 Engine: aurora-postgresql}
  Target:
    Type: AWS::ApplicationAutoScaling::ScalableTarget
    Properties:
      MinCapacity: 1
      MaxCapacity: 5
      ResourceId: !Sub "cluster:${Main}"
      ScalableDimension: rds:cluster:ReadReplicaCount
      ServiceNamespace: rds
  Policy:
    Type: AWS::ApplicationAutoScaling::ScalingPolicy
    Properties:
      PolicyName: it
      PolicyType: TargetTrackingScaling
      ScalingTargetId: !Ref Target
      TargetTrackingScalingPolicyConfiguration:
        TargetValue: 60
        PredefinedMetricSpecification: {PredefinedMetricType: RDSReaderAverageCPUUtilization}
"""


def prices() -> MemoryPrices:
    """Return a dollar an hour for every machine here, whatever it is for."""
    found = MemoryPrices()
    for name, (cpus, memory) in MACHINES.items():
        spec = InstanceSpec(vcpu=cpus, memory_gib=memory, network_gbps=None, ebs_mbps=None)
        for prefix in ("", "db.", "cache.", "ml."):
            found.specs["aws", prefix + name, "us-east-1"] = spec
    return found


def play(tmp_path: Path, code: str, at: str, rate: float, profile: str) -> Timeline:
    """Simulate one action that takes 5 ms of CPU at ``at``."""
    (tmp_path / "main.tf").write_text(PROVIDER + code, encoding="utf-8")
    text = f"""
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}}}
actions:
  go:
    rate: drivers.rate
    request: {{at: {at}, steps: [{{do: compute, time: 5ms}}]}}
"""
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile(profile)))
    evaluator = Evaluator(Catalog.load_builtin(), prices(), LibraryBenchmarks.load_builtin())
    found = evaluator.evaluate(
        parse_stack(tmp_path, ParseOptions()), scenario, compile_definitions(text), with_sweep=False
    )
    assert found.timeline is not None
    return found.timeline


def only(timeline: Timeline) -> PoolSeries:
    (pool,) = [p for p in timeline.pools if p.scales_by is not None]
    return pool


def test_the_readers_of_a_cluster_are_the_same_in_every_format(tmp_path: Path) -> None:
    """In a template both are instances; the one called so writes."""
    links = links_of(tmp_path / "tf", {"terraform": AURORA})
    found = scaling_of("aws_rds_cluster_instance.readers[0]", links)
    assert found is not None
    assert (found.min, found.max, found.target, found.metric) == (1, 5, 60, "cpu")
    assert found.cooldown_in == 300
    assert not found.unread
    assert scaling_of("aws_rds_cluster_instance.writer", links) is None
    links = links_of(tmp_path / "cf", {"cloudformation": AURORA_CF})
    each = {a: scaling_of(a, links) for a in links.typed("aws_rds_cluster_instance")}
    (reader,) = [r for r in each.values() if r is not None]
    assert (reader.min, reader.max, reader.target) == (1, 5, 60)


@pytest.mark.follows("aws_rds_cluster_instance: readers")
def test_readers_are_added_at_their_target(tmp_path: Path) -> None:
    at = '"aws_rds_cluster_instance.readers[*]"'
    timeline = play(tmp_path, AURORA, at, 100, "ramp:to=6,rise=1s,at=60,hold=3h")
    pool = only(timeline)
    # 600 a second with 5 ms each are 3 cores; 60% of the 2 of a reader is 1.2, so three of them.
    assert pool.serving[-1] == 3
    first = pool.changes[0]
    assert 60 + 180 <= first[0] <= 60 + 420, "three minutes above the target, and the delay"


@pytest.mark.follows("aws_neptune_cluster_instance: readers")
def test_neptune_scales_like_aurora(tmp_path: Path) -> None:
    code = (
        cluster("neptune", "aws_neptune_cluster")
        + target('"cluster:${aws_neptune_cluster.main.cluster_identifier}"',
                 "neptune:cluster:ReadReplicaCount", 1, 8)
        + policy("NeptuneReaderAverageCPUUtilization", 60)
    )  # fmt: skip
    at = '"aws_neptune_cluster_instance.readers[*]"'
    assert only(play(tmp_path, code, at, 600, "steady")).serving[-1] == 3


def test_a_writer_among_the_readers_is_counted_and_named(tmp_path: Path) -> None:
    code = AURORA.replace('"aws_rds_cluster_instance" "writer"', '"aws_instance" "other"').replace(
        "count              = 1", "count              = 3"
    )
    found = scaling_of(
        "aws_rds_cluster_instance.readers[0]", links_of(tmp_path, {"terraform": code})
    )
    assert found is not None
    assert (found.min, found.max) == (2, 6)
    assert "writer" in found.unread[0].what


CACHE = (
    """
resource "aws_elasticache_replication_group" "main" {
  replication_group_id       = "main"
  description                = "cache"
  node_type                  = "cache.r7g.large"
  num_node_groups            = 10
  replicas_per_node_group    = 1
  automatic_failover_enabled = true
}
"""
    + target('"replication-group/${aws_elasticache_replication_group.main.id}"',
             "elasticache:replication-group:NodeGroups", 5, 40)
    + policy("ElastiCachePrimaryEngineCPUUtilization", 60)
)  # fmt: skip


@pytest.mark.follows("aws_elasticache_replication_group: shards")
def test_shards_come_a_fifth_at_a_time_at_the_least(tmp_path: Path) -> None:
    """The page's own example: 10% over the target adds 20% of the shards, 30% adds 30%."""
    at = "aws_elasticache_replication_group.main"
    # One core works on commands: 10 shards at 55% are 5.5 cores, which is 1,100 of 5 ms a second.
    little = only(play(tmp_path, CACHE, at, 1100, "ramp:to=1.2,rise=1s,at=60"))
    assert little.changes[0][1:3] == (10, 12)  # 66%, a tenth over the target of 60%
    more = only(play(tmp_path, CACHE, at, 1100, "ramp:to=1.41,rise=1s,at=60"))
    assert more.changes[0][1:3] == (10, 13)
    # It keeps its size until the metric is under three quarters of the target.
    assert only(play(tmp_path, CACHE, at, 1100, "ramp:to=0.87,rise=1s,at=60")).changes == []
    assert only(play(tmp_path, CACHE, at, 1100, "ramp:to=0.76,rise=1s,at=60")).changes


def test_a_shard_does_no_more_than_its_one_core(tmp_path: Path) -> None:
    """The nodes have two CPUs. Ten shards need 12 cores for 2,400 commands of 5 ms a second."""
    at = "aws_elasticache_replication_group.main"
    code = CACHE.split('resource "aws_appautoscaling')[0]
    found = play(tmp_path, code, at, 2400, "steady")
    assert found.summary.error_rate == pytest.approx(1 - 10 / 12, rel=0.02)


ENDPOINT = """
resource "aws_sagemaker_endpoint_configuration" "model" {
  name = "model"
  production_variants {
    variant_name           = "main"
    model_name             = "model"
    instance_type          = "ml.m5.xlarge"
    initial_instance_count = 2
  }
}
resource "aws_sagemaker_endpoint" "model" {
  name                 = "model"
  endpoint_config_name = aws_sagemaker_endpoint_configuration.model.name
}
""" + target(
    '"endpoint/${aws_sagemaker_endpoint.model.name}/variant/main"',
    "sagemaker:variant:DesiredInstanceCount", 2, 9,
)  # fmt: skip


@pytest.mark.follows("aws_sagemaker_endpoint: instances of a variant")
def test_an_endpoint_follows_its_invocations_a_minute(tmp_path: Path) -> None:
    code = ENDPOINT + policy("SageMakerVariantInvocationsPerInstance", 6000)
    timeline = play(
        tmp_path, code, "aws_sagemaker_endpoint.model", 100, "ramp:to=4.5,rise=1s,at=60"
    )
    pool = only(timeline)
    # 450 a second are 27,000 a minute, for 6,000 on each instance.
    assert pool.serving[-1] == 5
    # While an endpoint is being updated it takes no other change.
    first, second = pool.changes[0], pool.changes[1]
    assert first[1:3] == (2, 5)
    assert second[0] - first[0] >= value_of("sagemaker.instance_ready_s")
    assert timeline.gaps == [g for g in timeline.gaps if g[1] != "scaling"]


FLEET = """
resource "aws_spot_fleet_request" "jobs" {
  iam_fleet_role  = "arn:aws:iam::123456789012:role/fleet"
  target_capacity = 2
  launch_specification {
    ami           = "ami-0123456789abcdef0"
    instance_type = "m6i.large"
  }
}
""" + target(
    '"spot-fleet-request/${aws_spot_fleet_request.jobs.id}"',
    "ec2:spot-fleet-request:TargetCapacity", 2, 10,
)  # fmt: skip


@pytest.mark.follows("aws_spot_fleet_request: instances")
def test_a_spot_fleet_follows_its_cpu(tmp_path: Path) -> None:
    code = FLEET + policy("EC2SpotFleetRequestAverageCPUUtilization", 55)
    links = links_of(tmp_path / "links", {"terraform": code})
    found = scaling_of("aws_spot_fleet_request.jobs", links)
    assert found is not None
    assert found.spot == 1.0
    timeline = play(tmp_path, code, "aws_spot_fleet_request.jobs", 200, "ramp:to=5,rise=1s,at=60")
    assert only(timeline).serving[-1] == 5, "5 cores, at 55% of 2 on each"


def beanstalk(**options: object) -> str:
    spaces = {"InstanceTypes": "aws:ec2:instances", "MinSize": "aws:autoscaling:asg",
              "MaxSize": "aws:autoscaling:asg", "Cooldown": "aws:autoscaling:asg",
              "EnvironmentType": "aws:elasticbeanstalk:environment"}  # fmt: skip
    settings = "".join(
        f"""
  setting {{
    namespace = "{spaces.get(name, "aws:autoscaling:trigger")}"
    name      = "{name}"
    value     = "{value}"
  }}"""
        for name, value in options.items()
    )
    return f"""
resource "aws_elastic_beanstalk_environment" "web" {{
  name        = "web"
  application = "web"{settings}
}}
"""


CPU_TRIGGER = {"InstanceTypes": "m6i.large,m5.large", "MinSize": 2, "MaxSize": 6,
               "MeasureName": "CPUUtilization", "Unit": "Percent", "UpperThreshold": 70,
               "LowerThreshold": 30, "UpperBreachScaleIncrement": 2}  # fmt: skip


def test_the_usual_trigger_of_an_environment_is_its_traffic(tmp_path: Path) -> None:
    found = read_scaling(tmp_path, {"terraform": beanstalk()}, "aws_elastic_beanstalk_environment")
    assert (found.min, found.max, found.metric, found.period) == (1, 4, "network_out", 300)
    # 6,000,000 and 2,000,000 bytes in five minutes, on each instance.
    assert found.steps[0].above == pytest.approx(20_000)
    assert found.in_steps[0].under == pytest.approx(6_000_000 / 900)
    assert (found.cooldown_out, found.cooldown_in) == (360, 360)


def test_a_single_instance_does_not_scale(tmp_path: Path) -> None:
    links = links_of(tmp_path, {"terraform": beanstalk(EnvironmentType="SingleInstance")})
    assert scaling_of("aws_elastic_beanstalk_environment.web", links) is None


@pytest.mark.follows("aws_elastic_beanstalk_environment: instances")
def test_an_environment_follows_its_trigger(tmp_path: Path) -> None:
    code = beanstalk(**CPU_TRIGGER)
    at = "aws_elastic_beanstalk_environment.web"
    pool = only(play(tmp_path, code, at, 100, "ramp:to=7,rise=1s,at=60"))
    # 3.5 cores on two machines of 2 are 87%; two more come, and 44% is between the thresholds.
    assert pool.serving[0] == 2
    assert pool.serving[-1] == 4
