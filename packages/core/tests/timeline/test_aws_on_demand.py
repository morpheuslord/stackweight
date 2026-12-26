"""Services that grow on demand, and the machines a capacity provider adds for tasks."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import links_of

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.source import InstanceSpec
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.capacity_provider import ManagedHosts, ManagedScaling, TaskShare
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.readers.aws_tasks import managed_group
from stackweight.timeline.result import LimitSeries, Timeline
from stackweight.timeline.rules import table_scaling

WEB = 'resource "aws_instance" "web" {\n  instance_type = "m6i.large"\n}\n'
SPEC = InstanceSpec(vcpu=2, memory_gib=8, network_gbps=None, ebs_mbps=None)


def play(tmp_path: Path, code: str, rate: float, request: str, profile: str,
         region: str = "us-east-1") -> Timeline:  # fmt: skip
    """Simulate one action, ``go``, at ``rate`` a second."""
    provider = f'provider "aws" {{\n  region = "{region}"\n}}\n'
    (tmp_path / "main.tf").write_text(provider + WEB + code, encoding="utf-8")
    text = f"""
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}}}
actions:
  go:
    rate: drivers.rate
    {request}
"""
    prices = MemoryPrices()
    prices.specs["aws", "m6i.large", region] = SPEC
    prices.add("ec2", "0.1", region=region, instanceType="m6i.large", tenancy="Shared",
               operatingSystem="Linux", preInstalledSw="NA", capacitystatus="Used",
               productFamily="Compute Instance",
               licenseModel="No License required")  # fmt: skip
    prices.add("cpu", "0.064", service="AWSAppRunner", region=region, unit="vCPU-Hours",
               usagetype="AppRunner-vCPU-hours")  # fmt: skip
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile(profile)))
    evaluator = Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin())
    found = evaluator.evaluate(
        parse_stack(tmp_path, ParseOptions()), scenario, compile_definitions(text), with_sweep=False
    )
    assert found.timeline is not None
    return found.timeline


def limit(timeline: Timeline, name: str) -> LimitSeries:
    return next(u for u in timeline.limits if u.limit == name)


# Streams and tables -------------------------------------------------------------------------------

STREAM = """
resource "aws_kinesis_stream" "events" {
  name = "events"
  stream_mode_details {
    stream_mode = "ON_DEMAND"
  }
}
"""
SEND = """request: {at: aws_instance.web, steps: [
        {do: queue_message, to: aws_kinesis_stream.events, wait: 5ms}]}"""


@pytest.mark.follows("aws_kinesis_stream: capacity on demand")
def test_a_stream_on_demand_takes_twice_its_highest_load(tmp_path: Path) -> None:
    """The page's example: 40 MB/s before, so 80 at once; the rest waits for a quarter hour."""
    request = SEND.replace("wait: 5ms", "wait: 5ms, send: 10KB")
    # 4,000 records of 10 KB are 40 MB/s; three times that is 120.
    timeline = play(tmp_path, STREAM, 4000, request, "ramp:to=3,rise=1s,at=1h,duration=3h")
    found = limit(timeline, "queue_message_per_s")
    at = {round(t / 60): n for n, t in enumerate(timeline.times_s)}
    capacity = found.capacity or []
    assert capacity[at[30]] == pytest.approx(80, rel=0.02)
    assert found.lost[at[65]] == pytest.approx(1 - 80 / 120, rel=0.05)
    assert found.lost[at[100]] == 0
    assert capacity[-1] == pytest.approx(200, rel=0.25)


@pytest.mark.parametrize(
    ("send", "times", "lost"),
    # A record is paid for as so many whole KB; what the stream refuses isn't paid for.
    [("100B", 1.0, 0.0), ("1500B", 1.0, 0.0), ("2048B", 6.0, None)],
)
def test_a_stream_on_demand_costs_what_it_takes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, send: str, times: float, lost: float | None
) -> None:
    usual = MemoryPrices

    def priced() -> MemoryPrices:
        found = usual()
        for name, usd, unit in (
            ("StreamHour", "0", "StreamHr"),
            ("BilledIncomingBytes", "8", "GB"),
        ):
            found.add(name, usd, service="AmazonKinesis", unit=unit,
                      productFamily="Kinesis Streams", usagetype=f"OnDemand-{name}")  # fmt: skip
        return found

    monkeypatch.setattr(f"{__name__}.MemoryPrices", priced)
    request = SEND.replace("wait: 5ms", f"wait: 5ms, send: {send}")
    profile = f"ramp:to={times},rise=1s,at=0,duration=10m"
    timeline = play(tmp_path, STREAM, 3000, request, profile)
    found = limit(timeline, "queue_message_per_s").lost
    share = sum(found) / len(found)
    assert (share > 0.2) == (lost is None)
    records = sum(timeline.actions[0].attempts_per_s) / len(found) * 600 * (1 - share)
    size = 1024 if send == "100B" else 2048
    assert timeline.cost is not None
    machine = 0.1 / 6
    assert float(timeline.cost.total_usd) - machine == pytest.approx(
        records * size / 2**30 * 8, rel=0.02
    )


def test_small_records_use_a_stream_up_by_their_number(tmp_path: Path) -> None:
    request = SEND.replace("wait: 5ms", "wait: 5ms, send: 100B")
    timeline = play(tmp_path, STREAM, 1000, request, "steady")
    # A thousand records are a shard's second, of the four that a new stream has.
    assert limit(timeline, "queue_message_per_s").use[0] == pytest.approx(0.25)


def test_a_stream_stops_at_its_regions_quota(tmp_path: Path) -> None:
    request = SEND.replace("wait: 5ms", "wait: 5ms, send: 100KB")
    timeline = play(tmp_path, STREAM, 3000, request, "steady", region="ap-south-1")
    assert (limit(timeline, "queue_message_per_s").capacity or [0])[-1] == 200


TABLE = """
resource "aws_keyspaces_table" "events" {
  keyspace_name = "app"
  table_name    = "events"
  %s
}
"""
READ = """request: {at: aws_instance.web, steps: [
        {do: db_read, to: aws_keyspaces_table.events, wait: 5ms}]}"""


@pytest.mark.follows("aws_keyspaces_table: throughput")
def test_a_keyspaces_table_scales_like_a_dynamodb_one(tmp_path: Path) -> None:
    code = TABLE % (
        'capacity_specification {\n    throughput_mode = "PROVISIONED"\n'
        "    read_capacity_units = 100\n    write_capacity_units = 10\n  }"
    ) + """
resource "aws_appautoscaling_target" "read" {
  min_capacity       = 100
  max_capacity       = 1000
  resource_id        = "keyspace/app/table/events"
  scalable_dimension = "cassandra:table:ReadCapacityUnits"
  service_namespace  = "cassandra"
}
resource "aws_appautoscaling_policy" "read" {
  name               = "read"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.read.resource_id
  scalable_dimension = aws_appautoscaling_target.read.scalable_dimension
  service_namespace  = aws_appautoscaling_target.read.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value = 70
    predefined_metric_specification {
      predefined_metric_type = "CassandraReadCapacityUtilization"
    }
  }
}
"""  # fmt: skip
    links = links_of(tmp_path / "links", {"terraform": code})
    address = "aws_keyspaces_table.events"
    rule = table_scaling(address, links, "ReadCapacityUnits", "Keyspaces")
    assert rule is not None
    assert (rule.min, rule.max, rule.target) == (100, 1000, 70)
    timeline = play(tmp_path, code, 100, READ, "ramp:to=4,rise=1s,at=60")
    capacity = limit(timeline, "db_read_per_s").capacity or []
    used = limit(timeline, "db_read_per_s").use[-1] * capacity[-1]
    assert capacity[0] < capacity[-1]
    assert used / capacity[-1] == pytest.approx(0.7, abs=0.03)


@pytest.mark.follows("aws_dynamodb_table: provisioned throughput")
def test_a_dynamodb_table_follows_its_target_and_its_price_too(tmp_path: Path) -> None:
    code = """
resource "aws_dynamodb_table" "events" {
  name           = "events"
  billing_mode   = "PROVISIONED"
  hash_key       = "id"
  read_capacity  = 50
  write_capacity = 5
  attribute {
    name = "id"
    type = "S"
  }
}
resource "aws_appautoscaling_target" "read" {
  min_capacity       = 50
  max_capacity       = 500
  resource_id        = "table/${aws_dynamodb_table.events.name}"
  scalable_dimension = "dynamodb:table:ReadCapacityUnits"
  service_namespace  = "dynamodb"
}
resource "aws_appautoscaling_policy" "read" {
  name               = "read"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.read.resource_id
  scalable_dimension = aws_appautoscaling_target.read.scalable_dimension
  service_namespace  = aws_appautoscaling_target.read.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value = 50
    predefined_metric_specification {
      predefined_metric_type = "DynamoDBReadCapacityUtilization"
    }
  }
}
"""
    request = READ.replace("aws_keyspaces_table", "aws_dynamodb_table")
    # An eventually consistent read of up to 4 KB takes half a unit: 400 a second are 200.
    timeline = play(tmp_path, code, 100, request, "ramp:to=4,rise=1s,at=60")
    capacity = limit(timeline, "db_read_per_s").capacity or []
    assert capacity[-1] == pytest.approx(400, rel=0.05)


def test_a_keyspaces_table_is_on_demand_unless_it_says_otherwise(tmp_path: Path) -> None:
    timeline = play(tmp_path, TABLE % "", 5000, READ, "steady")
    assert (limit(timeline, "db_read_per_s").capacity or [0])[0] >= 12_000


# Serverless databases -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cluster", "engine"),
    [
        pytest.param("aws_docdb_cluster", "docdb", marks=pytest.mark.follows(
            "aws_docdb_cluster_instance: serverless capacity")),
        pytest.param("aws_neptune_cluster", "neptune", marks=pytest.mark.follows(
            "aws_neptune_cluster_instance: serverless capacity")),
    ],
)  # fmt: skip
def test_a_serverless_database_grows_with_its_load(
    tmp_path: Path, cluster: str, engine: str
) -> None:
    code = f"""
resource "{cluster}" "main" {{
  cluster_identifier = "main"
  engine             = "{engine}"
  serverless_v2_scaling_configuration {{
    min_capacity = 1
    max_capacity = 32
  }}
}}
resource "{cluster}_instance" "main" {{
  cluster_identifier = {cluster}.main.id
  instance_class     = "db.serverless"
  engine             = "{engine}"
}}
"""
    request = f"request: {{at: {cluster}_instance.main, steps: [{{do: compute, time: 10ms}}]}}"
    timeline = play(tmp_path, code, 20, request, "ramp:to=8,rise=1s,at=60,duration=2h")
    pool = next(p for p in timeline.pools if p.address == f"{cluster}_instance.main")
    # 160 a second of 10 ms are 1.6 CPUs, 6.4 units at a quarter of a CPU each, 80% used.
    assert pool.paid[-1] == pytest.approx(8, rel=0.05)
    grown = next(t for t, n in zip(timeline.times_s, pool.paid, strict=True) if n >= 4)
    assert grown == pytest.approx(60 + 2 * 147, rel=0.1), "two doublings"


# App Runner ---------------------------------------------------------------------------------------

RUNNER = """
resource "aws_apprunner_auto_scaling_configuration_version" "web" {
  auto_scaling_configuration_name = "web"
  max_concurrency                 = 10
  min_size                        = 2
  max_size                        = 8
}
resource "aws_apprunner_service" "web" {
  service_name                   = "web"
  auto_scaling_configuration_arn = aws_apprunner_auto_scaling_configuration_version.web.arn
  instance_configuration {
    cpu    = "1 vCPU"
    memory = "2 GB"
  }
}
"""


@pytest.mark.follows("aws_apprunner_service: instances")
def test_app_runner_adds_an_instance_for_every_ten_requests_at_once(tmp_path: Path) -> None:
    request = """request: {at: aws_apprunner_service.web, steps: [
        {do: call, to: service.other, wait: 1s, send: 1, receive: 1}]}
services: {other: {kind: api}}"""
    timeline = play(tmp_path, RUNNER, 5, request, "ramp:to=9,rise=1s,at=60")
    pool = next(p for p in timeline.pools if p.address == "aws_apprunner_service.web")
    assert (pool.paid[0], pool.paid[-1]) == (2, 5), "45 at once, 10 each"
    assert timeline.cost is not None
    over = play(tmp_path, RUNNER, 5, request, "ramp:to=30,rise=1s,at=60")
    assert next(iter(over.pools)).paid[-1] == 8


# Capacity providers -------------------------------------------------------------------------------

SCALING = ManagedScaling("group", 2, 1, 10, per_host=4, ready_after=120)


def test_a_provider_starts_what_its_tasks_need() -> None:
    hosts = ManagedHosts(SCALING)
    share = TaskShare(hosts, 0, 4)
    share.ask(0.0, 8)
    assert hosts.paid == 2
    share.ask(60.0, 17)  # five machines for 17 tasks
    assert hosts.paid == 5
    assert share.room(170.0, 8) == 8
    assert share.room(180.0, 8) == 20
    share.ask(240.0, 30)
    assert hosts.paid == 5, "no more within the warm-up of the first"
    share.ask(360.0, 30)
    assert hosts.paid == 8


def test_a_target_under_100_keeps_machines_ready() -> None:
    rule = ManagedScaling("group", 2, 1, 20, per_host=4, ready_after=120, target=0.5)
    hosts = ManagedHosts(rule)
    TaskShare(hosts, 0, 4).ask(0.0, 16)
    assert hosts.paid == 8, "four are needed, for half of the group"


def test_machines_go_after_a_quarter_of_an_hour_by_halves() -> None:
    hosts = ManagedHosts(ManagedScaling("group", 9, 1, 10, per_host=4, ready_after=120))
    share = TaskShare(hosts, 0, 4)
    counts = []
    for minute in range(20):
        share.ask(minute * 60.0, 4)
        counts.append(hosts.paid)
    assert counts[14] == 9
    assert counts[15:19] == [5, 3, 2, 1]


def test_two_services_share_the_machines_of_a_provider() -> None:
    hosts = ManagedHosts(SCALING)
    one, two = TaskShare(hosts, 0, 4), TaskShare(hosts, 1, 2)
    one.ask(0.0, 4)
    two.ask(0.0, 2)
    assert hosts.paid == 2
    assert one.room(0.0, 4) == 4
    two.ask(60.0, 6)
    assert hosts.paid == 4


TASKS = """
resource "aws_launch_template" "hosts" {
  name          = "hosts"
  instance_type = "m6i.large"
}
resource "aws_autoscaling_group" "hosts" {
  name             = "hosts"
  min_size         = 1
  max_size         = 10
  desired_capacity = 1
  launch_template {
    id = aws_launch_template.hosts.id
  }
}
resource "aws_ecs_capacity_provider" "hosts" {
  name = "hosts"
  auto_scaling_group_provider {
    auto_scaling_group_arn = aws_autoscaling_group.hosts.arn
    managed_scaling {
      status          = "ENABLED"
      target_capacity = 100
    }
  }
}
resource "aws_ecs_cluster" "main" {
  name = "main"
}
resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = [aws_ecs_capacity_provider.hosts.name]
  default_capacity_provider_strategy {
    capacity_provider = aws_ecs_capacity_provider.hosts.name
    weight            = 1
  }
}
resource "aws_ecs_task_definition" "web" {
  family                = "web"
  cpu                   = 1024
  memory                = 2048
  container_definitions = "[]"
}
resource "aws_ecs_service" "web" {
  name            = "web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.web.arn
  desired_count   = 2
}
resource "aws_appautoscaling_target" "web" {
  min_capacity       = 2
  max_capacity       = 20
  resource_id        = "service/main/web"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}
resource "aws_appautoscaling_policy" "web" {
  name               = "web"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.web.resource_id
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value = 55
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
"""
TASKS_CF = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Template:
    Type: AWS::EC2::LaunchTemplate
    Properties: {LaunchTemplateName: hosts, LaunchTemplateData: {InstanceType: m6i.large}}
  Hosts:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "1"
      MaxSize: "10"
      LaunchTemplate: {LaunchTemplateId: !Ref Template, Version: "1"}
  Provider:
    Type: AWS::ECS::CapacityProvider
    Properties:
      Name: hosts
      AutoScalingGroupProvider:
        AutoScalingGroupArn: !Ref Hosts
        ManagedScaling: {Status: ENABLED, TargetCapacity: 100}
  Main:
    Type: AWS::ECS::Cluster
    Properties: {ClusterName: main}
  Providers:
    Type: AWS::ECS::ClusterCapacityProviderAssociations
    Properties:
      Cluster: !Ref Main
      CapacityProviders: [!Ref Provider]
      DefaultCapacityProviderStrategy: [{CapacityProvider: !Ref Provider, Weight: 1}]
  Web:
    Type: AWS::ECS::Service
    Properties: {ServiceName: web, Cluster: !Ref Main, DesiredCount: 2}
"""


def test_the_provider_of_a_service_is_found_in_every_format(tmp_path: Path) -> None:
    links = links_of(tmp_path / "tf", {"terraform": TASKS})
    assert managed_group("aws_ecs_service.web", links) == (
        "aws_ecs_capacity_provider.hosts",
        "aws_autoscaling_group.hosts",
    )
    links = links_of(tmp_path / "cf", {"cloudformation": TASKS_CF})
    (service,) = links.typed("aws_ecs_service")
    found = managed_group(service, links)
    assert found is not None
    assert found[1] in links.typed("aws_autoscaling_group")


@pytest.mark.follows("aws_ecs_capacity_provider: machines under tasks", "aws_ecs_service: tasks")
def test_tasks_wait_for_the_machines_that_their_provider_adds(tmp_path: Path) -> None:
    request = "request: {at: aws_ecs_service.web, steps: [{do: compute, time: 5ms}]}"
    timeline = play(tmp_path, TASKS, 180, request, "ramp:to=6,rise=1s,at=60,duration=2h")
    pool = next(p for p in timeline.pools if p.address == "aws_ecs_service.web")
    # 1,080 a second of 5 ms are 5.4 CPUs, so ten tasks at 55%: two on each machine.
    assert pool.paid[-1] == 10
    assert (pool.hosts or [0])[0] == 1
    assert (pool.hosts or [0])[-1] == 5
    first = pool.changes[0]
    serves = next(t for t, n in zip(timeline.times_s, pool.serving, strict=True) if n > 2)
    assert serves - first[0] >= 120, "a machine has to start before the task does"
    assert timeline.cost is not None
    assert timeline.cost.average_instances["aws_autoscaling_group.hosts"] > 4
