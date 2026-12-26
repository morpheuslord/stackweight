"""Functions that keep environments ready, and queues whose readers have limits of their own."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import links_of

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.graph.build import build_graph
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.queueing import erlang_b
from stackweight.timeline.readers.aws_functions import kept_ready, queue_pace
from stackweight.timeline.result import PoolSeries, Timeline
from stackweight.timeline.scaling import NEVER

PROVIDER = 'provider "aws" {\n  region = "us-east-1"\n}\n'
FUNCTION = """
resource "aws_lambda_function" "api" {
  function_name = "api"
  handler       = "app.main"
  runtime       = "python3.13"
  role          = "arn:aws:iam::123456789012:role/api"
  filename      = "api.zip"
  memory_size   = 1024
  publish       = true
}
resource "aws_lambda_alias" "live" {
  name             = "live"
  function_name    = aws_lambda_function.api.function_name
  function_version = aws_lambda_function.api.version
}
"""
KEPT = """
resource "aws_lambda_provisioned_concurrency_config" "live" {
  function_name                     = aws_lambda_alias.live.function_name
  qualifier                         = aws_lambda_alias.live.name
  provisioned_concurrent_executions = %d
}
"""
SCALED = """
resource "aws_appautoscaling_target" "live" {
  min_capacity       = 10
  max_capacity       = 200
  resource_id        = "function:api:${aws_lambda_alias.live.name}"
  scalable_dimension = "lambda:function:ProvisionedConcurrency"
  service_namespace  = "lambda"
}
"""
TRACKED = """
resource "aws_appautoscaling_policy" "live" {
  name               = "live"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.live.resource_id
  scalable_dimension = aws_appautoscaling_target.live.scalable_dimension
  service_namespace  = aws_appautoscaling_target.live.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value = 0.7
    predefined_metric_specification {
      predefined_metric_type = "LambdaProvisionedConcurrencyUtilization"
    }
  }
}
"""
MORNING = """
resource "aws_appautoscaling_scheduled_action" "morning" {
  name               = "morning"
  resource_id        = aws_appautoscaling_target.live.resource_id
  scalable_dimension = aws_appautoscaling_target.live.scalable_dimension
  service_namespace  = aws_appautoscaling_target.live.service_namespace
  schedule           = "cron(0 8 * * ? *)"
  scalable_target_action {
    min_capacity = 50
    max_capacity = 200
  }
}
resource "aws_appautoscaling_scheduled_action" "evening" {
  name               = "evening"
  resource_id        = aws_appautoscaling_target.live.resource_id
  scalable_dimension = aws_appautoscaling_target.live.scalable_dimension
  service_namespace  = aws_appautoscaling_target.live.service_namespace
  schedule           = "cron(0 20 * * ? *)"
  scalable_target_action {
    min_capacity = 0
    max_capacity = 0
  }
}
"""
SAM = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Api:
    Type: AWS::Lambda::Function
    Properties:
      FunctionName: api
      Handler: app.main
      Runtime: python3.13
      MemorySize: 1024
      Role: arn:aws:iam::123456789012:role/api
      Code: {S3Bucket: b, S3Key: k}
  Version:
    Type: AWS::Lambda::Version
    Properties: {FunctionName: !Ref Api}
  Live:
    Type: AWS::Lambda::Alias
    Properties:
      Name: live
      FunctionName: !Ref Api
      FunctionVersion: !GetAtt Version.Version
      ProvisionedConcurrencyConfig: {ProvisionedConcurrentExecutions: 10}
  Target:
    Type: AWS::ApplicationAutoScaling::ScalableTarget
    Properties:
      MinCapacity: 10
      MaxCapacity: 200
      ResourceId: !Sub "function:${Api}:live"
      ScalableDimension: lambda:function:ProvisionedConcurrency
      ServiceNamespace: lambda
  Policy:
    Type: AWS::ApplicationAutoScaling::ScalingPolicy
    Properties:
      PolicyName: live
      PolicyType: TargetTrackingScaling
      ScalingTargetId: !Ref Target
      TargetTrackingScalingPolicyConfiguration:
        TargetValue: 0.7
        PredefinedMetricSpecification:
          PredefinedMetricType: LambdaProvisionedConcurrencyUtilization
"""
REQUEST = "request: {at: aws_lambda_function.api, steps: [{do: compute, time: 1s}]}"
ADDRESS = "aws_lambda_function.api"
KEEPS = "aws_lambda_provisioned_concurrency_config.live"


def prices() -> MemoryPrices:
    """Return the published prices of us-east-1, read 2026-12-26."""
    found = MemoryPrices()
    for name, group, usd, unit in (
        ("Request", "AWS-Lambda-Requests", "0.0000002", "Requests"),
        ("Lambda-GB-Second", "AWS-Lambda-Duration", "0.0000166667", "Lambda-GB-Second"),
        ("Lambda-Provisioned-GB-Second", "AWS-Lambda-Duration-Provisioned", "0.0000097222",
         "Lambda-GB-Second"),
        ("Lambda-Provisioned-Concurrency", "AWS-Lambda-Provisioned-Concurrency", "0.0000041667",
         "Lambda-GB-Second"),
    ):  # fmt: skip
        found.add(name, usd, service="AWSLambda", unit=unit, usagetype=name, group=group)
    return found


def play(tmp_path: Path, code: str, rate: float, profile: str, request: str = REQUEST) -> Timeline:
    """Simulate one action at ``rate`` a second on a function that takes a second."""
    (tmp_path / "main.tf").write_text(PROVIDER + code, encoding="utf-8")
    text = f"""
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}}}
actions:
  go:
    rate: drivers.rate
    {request}
"""
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile(profile)))
    evaluator = Evaluator(Catalog.load_builtin(), prices(), LibraryBenchmarks.load_builtin())
    found = evaluator.evaluate(
        parse_stack(tmp_path, ParseOptions()), scenario, compile_definitions(text), with_sweep=False
    )
    assert found.timeline is not None
    return found.timeline


def function(timeline: Timeline) -> PoolSeries:
    return next(p for p in timeline.pools if p.address == ADDRESS)


def test_every_format_gives_the_same(tmp_path: Path) -> None:
    terraform = links_of(tmp_path / "tf", {"terraform": FUNCTION + KEPT % 10 + SCALED + TRACKED})
    template = links_of(tmp_path / "cf", {"cloudformation": SAM})
    for links in (terraform, template):
        (address,) = links.typed("aws_lambda_function")
        kept = kept_ready(address, links)
        assert kept is not None
        assert kept.count == 10
        assert len(kept.paid_by) == 1
        rule = kept.scaling
        assert rule is not None
        assert (rule.min, rule.max, rule.metric) == (10, 200, "places")
        assert rule.target == pytest.approx(70)
        assert not kept.unread


def test_what_is_kept_ready_starts_nothing(tmp_path: Path) -> None:
    pool = function(play(tmp_path, FUNCTION + KEPT % 100, 50, "steady"))
    assert max(pool.cold_share or [1]) < 1e-6
    without = function(play(tmp_path, FUNCTION, 50, "steady"))
    assert min(without.cold_share or [0]) >= 0.005


@pytest.mark.follows("aws_lambda_function: provisioned concurrency")
def test_requests_beyond_it_go_on_demand_and_cost_more(tmp_path: Path) -> None:
    """Ten environments, ten requests at once: Erlang's formula says how many find none free."""
    timeline = play(tmp_path, FUNCTION + KEPT % 10, 10, "steady")
    beyond = erlang_b(10, 10.0)
    assert beyond == pytest.approx(0.2146, abs=1e-4)
    pool = function(timeline)
    assert max(pool.cold_share or [0]) == pytest.approx(0.005 * beyond, rel=0.02)
    seconds = 730 * 3600.0
    # Ten a second for a second each, with 1 GB. AWS gives none free with it.
    ran = 10 * seconds
    paid = (
        ran * 0.0000002
        + ran * (1 - beyond) * 0.0000097222
        + ran * beyond * 0.0000166667
        + 10 * seconds * 0.0000041667
    )
    assert timeline.cost is not None
    assert float(timeline.cost.usd_per_month or 0) == pytest.approx(paid, rel=0.002)


@pytest.mark.parametrize("kept", ["none", "terraform", "sam"])
def test_a_function_that_keeps_environments_ready_has_no_free_tier(
    tmp_path: Path, kept: str
) -> None:
    """The page on prices: the free tier doesn't apply to functions enabling it."""
    other = (FUNCTION.split("}\n")[0] + "}\n").replace('"api"', '"other"')
    if kept == "sam":
        (tmp_path / "template.yaml").write_text(SAM, encoding="utf-8")
    else:
        code = FUNCTION + other + (KEPT % 10 if kept == "terraform" else "")
        (tmp_path / "main.tf").write_text(PROVIDER + code, encoding="utf-8")
    graph = build_graph(parse_stack(tmp_path, ParseOptions()), Catalog.load_builtin())
    names = [a for a, r in graph.resources.items() if r.type == "aws_lambda_function"]
    usage = {a: {"invocations_per_month": 600_000.0, "avg_duration_ms": 1000.0} for a in names}
    found = EstimateEngine(Catalog.load_builtin(), prices()).estimate(
        graph, usage, PricingAdjustments()
    )
    free = {i.rule_id: float(i.quantity or 0) for i in found.line_items
            if i.component_id == "adjustment:free_allowance"}  # fmt: skip
    # 600,000 runs of a second at 1 GB each: two functions use up what is free, and one of them
    # all but the million requests.
    expected = {"none": (1_000_000, 400_000), "terraform": (600_000, 400_000), "sam": (0, 0)}
    covered = tuple(free.get(f"aws.free.lambda_{k}", 0) for k in ("requests", "duration"))
    assert covered == expected[kept]


@pytest.mark.parametrize("kept", [0, 10])
def test_what_is_refused_costs_nothing(tmp_path: Path, kept: int) -> None:
    """Twenty runs at once for a function that may have ten: Erlang refuses 53.8% of them."""
    code = FUNCTION.replace("publish", "reserved_concurrent_executions = 10\n  publish", 1)
    timeline = play(tmp_path, code + (KEPT % kept if kept else ""), 20, "steady")
    ran = 20 * (1 - erlang_b(10, 20.0)) * 730 * 3600
    each, free = (0.0000097222, 0) if kept else (0.0000166667, 400_000)
    paid = (ran - 1e6) * 0.0000002 + (ran - free) * each
    paid += kept * 730 * 3600 * 0.0000041667
    assert timeline.cost is not None
    assert float(timeline.cost.usd_per_month or 0) == pytest.approx(paid, rel=0.005)


def test_its_scaling_waits_for_the_alarm_and_the_preparation(tmp_path: Path) -> None:
    code = FUNCTION + KEPT % 10 + SCALED + TRACKED
    timeline = play(tmp_path, code, 7, "ramp:to=10,rise=1s,at=60,hold=1h")
    pool = function(timeline)
    first = pool.changes[0]
    # Three minutes above the target and the delay of the metric, as at every AWS alarm.
    assert 60 + 180 <= first[0] <= 60 + 420
    # Three times 7 / 0.7 at the first reading: a full metric can't say more than 100%.
    assert first[2] == pytest.approx(15, abs=1)
    assert pool.changes[-1][2] >= 100
    cold = pool.cold_share or []
    assert cold[-1] < 1e-3 < max(cold)
    assert timeline.cost is not None
    assert timeline.cost.average_instances[KEEPS] > 10
    assert timeline.gaps == [g for g in timeline.gaps if g[1] != "scaling"]


def test_a_schedule_prepares_it_for_the_day(tmp_path: Path) -> None:
    timeline = play(tmp_path, FUNCTION + KEPT % 10 + SCALED + MORNING, 10, "day:peak=1.5")
    by_hour = [(round(c[0] / 3600), c[2]) for c in function(timeline).changes]
    assert (8, 50) in by_hour
    assert (20, 0) in by_hour
    assert timeline.cost is not None
    assert timeline.cost.average_instances[KEEPS] == pytest.approx(25, abs=1)


def test_nothing_is_removed_while_nothing_comes(tmp_path: Path) -> None:
    """Lambda publishes no use of it without requests, so the alarm that removes never fires."""
    code = FUNCTION + KEPT % 100 + SCALED + TRACKED
    used_little = function(play(tmp_path, code, 5, "ramp:to=1.5,rise=1s,at=60,hold=1h"))
    assert used_little.changes == []
    (tmp_path / "main.tf").unlink()
    idle = function(play(tmp_path, code, 1, "ramp:begin=0,to=0"))
    assert idle.changes == []


SOURCE = """
resource "aws_sqs_queue" "jobs" {{
  name = "jobs"
}}
resource "aws_lambda_event_source_mapping" "jobs" {{
  event_source_arn = aws_sqs_queue.jobs.arn
  function_name    = aws_lambda_function.api.arn
  batch_size       = 1
  {settings}
}}
"""


@pytest.mark.parametrize(
    ("settings", "start", "per_min", "most"),
    [
        ("", 5, 300, 1250),
        ("scaling_config {\n maximum_concurrency = 40\n }", 5, 300, 40),
        ("scaling_config {\n maximum_concurrency = 2\n }", 2, 300, 2),
        ("provisioned_poller_config {\n minimum_pollers = 5\n maximum_pollers = 30\n }",
         50, 1000, 300),
        ("provisioned_poller_config {\n minimum_pollers = 5\n }", 50, 1000, 2000),
    ],
)  # fmt: skip
def test_the_pace_of_a_queues_readers(
    tmp_path: Path, settings: str, start: float, per_min: float, most: float
) -> None:
    links = links_of(tmp_path, {"terraform": FUNCTION + SOURCE.format(settings=settings)})
    pace = queue_pace(ADDRESS, links)
    assert (pace.start, pace.per_min, pace.most) == (start, per_min, most)


@pytest.mark.follows("aws_lambda_function: runs that read a queue")
def test_a_queue_never_gets_more_runs_than_its_maximum(tmp_path: Path) -> None:
    code = FUNCTION + SOURCE.format(settings="scaling_config {\n maximum_concurrency = 40\n }")
    request = """runs_on: aws_lambda_function.api
    request: {steps: [{do: queue_message, to: aws_sqs_queue.jobs, wait: 0ms},
                      {do: compute, time: 1s}]}"""
    timeline = play(tmp_path, code, 20, "ramp:to=4,rise=1s,at=60,hold=30m", request)
    pool = function(timeline)
    assert max(pool.serving) == pytest.approx(40, rel=0.02)
    assert max(pool.oldest_s or [0]) > 600, "80 a second come and 40 are done"


def test_a_queue_waits_while_its_runs_grow(tmp_path: Path) -> None:
    """From 40 runs to 400 at 300 a minute takes 72 s, in which half of the 360 are missing."""
    request = """runs_on: aws_lambda_function.api
    request: {steps: [{do: queue_message, to: aws_sqs_queue.jobs, wait: 0ms},
                      {do: compute, time: 1s}]}"""
    code = FUNCTION + SOURCE.format(settings="")
    timeline = play(tmp_path, code, 40, "ramp:to=10,rise=1s,at=590,duration=30m,step=60s", request)
    assert max(function(timeline).waiting or [0]) == pytest.approx(360 * 72 / 2, rel=0.15)


def test_target_tracking_that_never_removes(tmp_path: Path) -> None:
    kept = TRACKED.replace("target_value = 0.7", "target_value = 0.7\n    disable_scale_in = true")
    links = links_of(tmp_path, {"terraform": FUNCTION + KEPT % 10 + SCALED + kept})
    found = kept_ready(ADDRESS, links)
    assert found is not None
    assert found.scaling is not None
    assert found.scaling.points_in == NEVER
