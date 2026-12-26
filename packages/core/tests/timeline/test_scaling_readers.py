"""What each platform's reader makes of rules beyond the common ones, and what it says it can't."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from support.estimating import resource
from support.scaling_cases import DEPLOYMENT, read_scaling
from support.scenarios import make_stack

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.kubernetes.quantities import seconds
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.links import Links
from stackweight.timeline.nodes import _habits
from stackweight.timeline.readers import zones
from stackweight.timeline.rules import scaling_of, table_scaling
from stackweight.timeline.scaling import Limit, Plan, Scaling, Step

CATALOG = Catalog.load_builtin()


def links_of(*items: Resource, uses: dict[str, tuple[str, str]] | None = None) -> Links:
    edges = [
        Edge(source=a, target=b, kind=EdgeKind.REFERENCE, attribute=name)
        for a, (b, name) in (uses or {}).items()
    ]
    return Links(build_graph(make_stack(list(items), edges=edges), CATALOG))


# AWS ----------------------------------------------------------------------------------------------


def group(policies: list[dict[str, Any]], alarms: dict[int, dict[str, Any]] | None = None,
          **attrs: Any) -> Scaling:  # fmt: skip
    """Return the scaling of a group of 2 to 10 with policies, found by the group's name."""
    own = {"name": "web", "min_size": 2, "max_size": 10, "desired_capacity": 4, **attrs}
    items = [resource("aws_autoscaling_group.web", attrs=own)]
    uses: dict[str, tuple[str, str]] = {}
    for n, policy in enumerate(policies):
        address = f"aws_autoscaling_policy.p{n}"
        items.append(resource(address, attrs={"autoscaling_group_name": "web", **policy}))
        if alarms and n in alarms:
            alarm = f"aws_cloudwatch_metric_alarm.a{n}"
            items.append(resource(alarm, attrs=alarms[n]))
            uses[alarm] = (address, "alarm_actions")
    found = scaling_of("aws_autoscaling_group.web", links_of(*items, uses=uses))
    assert found is not None
    return found


def tracking(target: float, kind: str | None = None, **custom: Any) -> dict[str, Any]:
    config: dict[str, Any] = {"target_value": target}
    if kind is not None:
        config["predefined_metric_specification"] = [{"predefined_metric_type": kind}]
    else:
        config["customized_metric_specification"] = [custom]
    return {"policy_type": "TargetTrackingScaling", "target_tracking_configuration": [config]}


@pytest.mark.parametrize(
    ("kind", "target", "metric", "expected", "period"),
    [
        ("ASGAverageCPUUtilization", 50, "cpu", 50, 300),
        ("ASGAverageNetworkIn", 3_000_000, "network_in", 10_000, 300),
        ("ASGAverageNetworkOut", 3_000_000, "network_out", 10_000, 300),
        ("ALBRequestCountPerTarget", 6000, "requests", 100, 60),
    ],
)
def test_predefined_metrics_are_read_in_our_units(
    kind: str, target: float, metric: str, expected: float, period: float
) -> None:
    found = group([tracking(target, kind)])
    assert (found.metric, found.target, found.period) == (metric, pytest.approx(expected), period)


def test_every_policy_is_a_rule() -> None:
    found = group(
        [tracking(50, "ASGAverageCPUUtilization"), tracking(600, "ALBRequestCountPerTarget")]
    )
    assert [r.metric for r in found.rules] == ["cpu", "requests"]
    assert found.combine == "most"


def queries(expression: str, count: str = "GroupInServiceInstances") -> list[dict[str, Any]]:
    def stat(name: str, space: str) -> list[dict[str, Any]]:
        return [{"metric": [{"metric_name": name, "namespace": space}], "stat": "Sum"}]

    return [
        {"id": "m1", "metric_stat": stat("ApproximateNumberOfMessagesVisible", "AWS/SQS"),
         "return_data": False},
        {"id": "m2", "metric_stat": stat(count, "AWS/AutoScaling"), "return_data": False},
        {"id": "e1", "expression": expression, "return_data": True},
    ]  # fmt: skip


@pytest.mark.parametrize("expression", ["m1 / m2", "FILL(m1, 0)/FILL(m2,1)", "(m1)/(m2)"])
def test_a_backlog_per_instance_is_followed(expression: str) -> None:
    found = group([tracking(25, metrics=queries(expression))])
    assert (found.metric, found.target, found.whole_group) == ("queue", 25, False)


@pytest.mark.parametrize(
    ("expression", "count"),
    [("m1 * 2 + m2", "GroupInServiceInstances"), ("m1 / m2", "SomethingElse"), ("m1/m9", "x")],
)
def test_another_sum_is_named_and_never_guessed(expression: str, count: str) -> None:
    found = group([tracking(25, metrics=queries(expression, count))])
    assert not found.acts
    assert "can't be followed" in found.unread[0].why


def test_a_metric_of_ones_own_is_named() -> None:
    found = group([tracking(5, metric_name="Smiles", namespace="Mine", statistic="Average")])
    assert not found.acts
    assert "Smiles" in found.unread[0].why
    assert found.unread[0].source == "aws_autoscaling_policy.p0"


ALARM = {"namespace": "AWS/SQS", "metric_name": "ApproximateNumberOfMessagesVisible",
         "statistic": "Average", "comparison_operator": "GreaterThanThreshold",
         "threshold": 1000, "period": 60, "evaluation_periods": 1}  # fmt: skip


def test_an_alarm_on_a_queue_is_for_the_whole_group() -> None:
    policy = {"adjustment_type": "ExactCapacity", "scaling_adjustment": 8, "cooldown": 60}
    found = group([policy], {0: ALARM})
    assert (found.metric, found.whole_group) == ("queue", True)
    assert found.steps == (Step(1000, to=8),)


def test_the_time_of_answers_is_in_milliseconds() -> None:
    alarm = {**ALARM, "namespace": "AWS/ApplicationELB", "metric_name": "TargetResponseTime",
             "extended_statistic": "p95", "threshold": 0.4}  # fmt: skip
    alarm.pop("statistic")
    found = group([{"adjustment_type": "ChangeInCapacity", "scaling_adjustment": 1}], {0: alarm})
    assert found.metric == "response_time_p95"
    assert found.steps[0].above == pytest.approx(400)


def test_a_policy_without_an_alarm_is_named() -> None:
    found = group([{"adjustment_type": "ChangeInCapacity", "scaling_adjustment": 1}])
    assert not found.acts
    assert "no alarm" in found.unread[0].why


def test_predictive_scaling_only_counts_when_it_scales() -> None:
    spec = {"target_value": 40, "predefined_metric_pair_specification": [
        {"predefined_metric_type": "ASGCPUUtilization"}]}  # fmt: skip
    config = {"mode": "ForecastAndScale", "scheduling_buffer_time": "600",
              "metric_specification": [spec]}  # fmt: skip
    policy = {"policy_type": "PredictiveScaling", "predictive_scaling_configuration": [config]}
    found = group([tracking(50, "ASGAverageCPUUtilization"), policy])
    ahead = found.also[0]
    assert ahead.forecast is not None
    assert (ahead.target, ahead.forecast.ahead, ahead.points_out) == (40, 600, 10**9)
    quiet = {**policy, "predictive_scaling_configuration": [{**config, "mode": "ForecastOnly"}]}
    assert group([tracking(50, "ASGAverageCPUUtilization"), quiet]).also == ()


def test_a_warm_pool_and_a_mix_of_spot() -> None:
    mix = {
        "instances_distribution": [
            {"on_demand_base_capacity": 1, "on_demand_percentage_above_base_capacity": 50}
        ],
        "launch_template": [{"override": [{"instance_type": "m6i.large"}]}],
    }
    pool = {"pool_state": "Stopped", "max_group_prepared_capacity": 9,
            "instance_reuse_policy": [{"reuse_on_scale_in": True}]}  # fmt: skip
    found = group(
        [tracking(50, "ASGAverageCPUUtilization")], mixed_instances_policy=[mix], warm_pool=[pool]
    )
    assert found.warm_pool is not None
    assert (found.warm_pool.prepared, found.warm_pool.paid, found.warm_pool.reuse) == (9, 0, True)
    assert found.spot == pytest.approx(3 * 0.5 / 4)


def test_weights_turn_units_into_instances() -> None:
    mix = {"launch_template": [{"override": [
        {"instance_type": "m6i.large", "weighted_capacity": "2"},
        {"instance_type": "m6i.xlarge", "weighted_capacity": "4"}]}]}  # fmt: skip
    found = group([tracking(50, "ASGAverageCPUUtilization")], mixed_instances_policy=[mix])
    assert (found.min, found.max) == (1, 5)


def test_a_launch_configuration_monitors_each_minute_by_default() -> None:
    items = [
        resource("aws_autoscaling_group.web", attrs={"min_size": 1, "max_size": 4}),
        resource("aws_launch_configuration.web", attrs={"instance_type": "m6i.large"}),
        resource("aws_autoscaling_policy.cpu", attrs=tracking(50, "ASGAverageCPUUtilization")),
    ]
    uses = {
        "aws_autoscaling_group.web": ("aws_launch_configuration.web", "launch_configuration"),
        "aws_autoscaling_policy.cpu": ("aws_autoscaling_group.web", "autoscaling_group_name"),
    }
    found = scaling_of("aws_autoscaling_group.web", links_of(*items, uses=uses))
    assert found is not None
    assert found.period == 60


def test_step_scaling_of_a_service_and_a_time_that_cannot_be_followed() -> None:
    target = {
        "min_capacity": 1,
        "max_capacity": 9,
        "scalable_dimension": "ecs:service:DesiredCount",
        "resource_id": "service/main/web",
    }
    steps = {"adjustment_type": "ChangeInCapacity", "cooldown": 60, "step_adjustment": [
        {"metric_interval_lower_bound": "0", "scaling_adjustment": 2}]}  # fmt: skip
    alarm = {**ALARM, "namespace": "AWS/ECS", "metric_name": "CPUUtilization", "threshold": 70}
    links = links_of(
        resource("aws_ecs_service.web", attrs={"name": "web"}),
        resource("aws_appautoscaling_target.web", attrs=target),
        resource(
            "aws_appautoscaling_policy.out",
            attrs={"resource_id": "service/main/web", "step_scaling_policy_configuration": [steps]},
        ),
        resource("aws_cloudwatch_metric_alarm.high", attrs=alarm),
        resource(
            "aws_appautoscaling_scheduled_action.last",
            attrs={"resource_id": "service/main/web", "schedule": "cron(0 8 L * ? *)"},
        ),
        uses={
            "aws_cloudwatch_metric_alarm.high": ("aws_appautoscaling_policy.out", "alarm_actions")
        },
    )
    found = scaling_of("aws_ecs_service.web", links)
    assert found is not None
    assert (found.steps, found.period, found.cooldown_out) == ((Step(70, add=2),), 60, 60)
    assert "cron(0 8 L * ? *)" in found.unread[0].why


def test_a_table() -> None:
    config = {"target_value": 70, "disable_scale_in": True}
    links = links_of(
        resource("aws_dynamodb_table.orders", attrs={"name": "orders"}),
        resource(
            "aws_appautoscaling_target.read",
            attrs={"min_capacity": 5, "max_capacity": 100, "resource_id": "table/orders",
                   "scalable_dimension": "dynamodb:table:ReadCapacityUnits"},
        ),
        resource(
            "aws_appautoscaling_policy.read",
            attrs={"resource_id": "table/orders",
                   "scalable_dimension": "dynamodb:table:ReadCapacityUnits",
                   "target_tracking_scaling_policy_configuration": [config]},
        ),
    )  # fmt: skip
    table = table_scaling("aws_dynamodb_table.orders", links, "ReadCapacityUnits")
    assert table is not None
    assert (table.min, table.max, table.target, table.points_in) == (5, 100, 70, 10**9)


# Google Cloud -------------------------------------------------------------------------------------


def mig(policy: dict[str, Any], backend: dict[str, Any] | None = None) -> Scaling | None:
    address = "google_compute_instance_group_manager.web"
    items = [
        resource(address, attrs={"name": "web"}),
        resource("google_compute_autoscaler.web", attrs={"autoscaling_policy": [
            {"min_replicas": 2, "max_replicas": 10, **policy}]}),
    ]  # fmt: skip
    uses = {"google_compute_autoscaler.web": (address, "target")}
    if backend is not None:
        items.append(resource("google_compute_backend_service.web", attrs={"backend": [backend]}))
        uses["google_compute_backend_service.web"] = (address, "backend")
    return scaling_of(address, links_of(*items, uses=uses))


def test_a_signal_nobody_can_follow_is_never_cpu_at_60_percent() -> None:
    found = mig({"metric": [{"name": "custom.googleapis.com/jobs", "target": 5}]})
    assert found is not None
    assert not found.acts
    assert "custom.googleapis.com/jobs" in found.unread[0].why
    plain = mig({})
    assert plain is not None
    assert (plain.metric, plain.target) == ("cpu", 60), "the default when no signal is named"


def test_the_use_of_a_balancer_needs_its_backend() -> None:
    policy = {"load_balancing_utilization": [{"target": 0.8}]}
    alone = mig(policy)
    assert alone is not None
    assert "no backend service" in alone.unread[0].why
    rate = mig(
        policy, {"balancing_mode": "RATE", "max_rate_per_instance": 100, "capacity_scaler": 0.5}
    )
    assert rate is not None
    assert (rate.metric, rate.target, rate.rated) == ("balancer_use", 80, 50)
    use = mig(policy, {"balancing_mode": "UTILIZATION", "max_utilization": 0.7})
    assert use is not None
    assert (use.rated, use.rated_cpu) == (0, pytest.approx(70))


def test_schedules_scale_in_control_and_modes() -> None:
    hours = {"name": "day", "schedule": "0 8 * * 1-5", "time_zone": "Asia/Tokyo",
             "duration_sec": 36000, "min_required_replicas": 50}  # fmt: skip
    slow = {"time_window_sec": 600, "max_scaled_in_replicas": [{"percent": 10}]}
    cpu = [{"target": 0.5, "predictive_method": "OPTIMIZE_AVAILABILITY"}]
    found = mig({"scaling_schedules": [hours], "scale_in_control": [slow], "cpu_utilization": cpu,
                 "cooldown_period": 120})  # fmt: skip
    assert found is not None
    plan = found.plans[0]
    assert (plan.cron, plan.min, plan.lasts) == ("0 8 * * 1-5", 10, 36000), "never over the maximum"
    assert found.in_limits == (Limit(600, share=0.1),)
    assert found.forecast is not None
    assert found.forecast.ahead == 120
    only = mig({"mode": "ONLY_UP", "cpu_utilization": cpu})
    assert only is not None
    assert only.in_select == "off"
    assert mig({"mode": "OFF", "cpu_utilization": cpu}) is None


# Azure --------------------------------------------------------------------------------------------


def setting(*profiles: dict[str, Any]) -> Scaling:
    address = "azurerm_service_plan.web"
    links = links_of(
        resource(address, attrs={"worker_count": 2}),
        resource("azurerm_monitor_autoscale_setting.web", attrs={"profile": list(profiles)}),
        uses={"azurerm_monitor_autoscale_setting.web": (address, "target_resource_id")},
    )
    found = scaling_of(address, links)
    assert found is not None
    return found


def rule(name: str, limit: float, **more: Any) -> dict[str, Any]:
    trigger = {"metric_name": name, "threshold": limit, "operator": "GreaterThan",
               "time_grain": "PT1M", "time_window": "PT10M"}  # fmt: skip
    action = {"direction": "Increase", "type": "ChangeCount", "value": "1", "cooldown": "PT5M"}
    return {
        "metric_trigger": [{**trigger, **{k: v for k, v in more.items() if k not in action}}],
        "scale_action": [{**action, **{k: v for k, v in more.items() if k in action}}],
    }


BOUNDS = {"minimum": 2, "maximum": 8, "default": 2}


def test_rules_of_a_plan_on_several_metrics() -> None:
    found = setting(
        {
            "capacity": [BOUNDS],
            "rule": [
                rule("CpuPercentage", 70),
                rule("CpuPercentage", 90, value="50", type="PercentChangeCount"),
                rule("HttpQueueLength", 100),
                rule("BytesReceived", 6_000_000),
                rule("ActiveMessageCount", 500, type="ExactCount", value="6"),
                rule("Http5xx", 5),
                rule("CpuPercentage", 10),
                rule("CpuPercentage", 95, statistic="Max"),
            ],
        }
    )
    by_metric = {r.metric: r for r in found.rules}
    assert [s.above for s in by_metric["cpu"].steps] == [10, 70, 90]
    assert by_metric["cpu"].steps[-1].percent == 50
    assert by_metric["waiting"].steps == (Step(100, add=1),)
    assert by_metric["network_in"].steps[0].above == pytest.approx(100_000)
    assert (by_metric["queue"].whole_group, by_metric["queue"].steps[0].to) == (True, 6)
    whys = " ".join(u.why for u in found.unread)
    assert "Http5xx" in whys
    assert "max of the instances" in whys


def test_a_dated_profile_with_rules_of_its_own() -> None:
    dated = {
        "name": "sale",
        "capacity": [{"minimum": 5, "maximum": 9}],
        "fixed_date": [
            {"timezone": "UTC", "start": "2026-11-27T00:00:00Z", "end": "2026-11-30T00:00:00Z"}
        ],
        "rule": [rule("CpuPercentage", 40)],
    }
    found = setting({"capacity": [BOUNDS], "rule": [rule("CpuPercentage", 70)]}, dated)
    plan = found.plans[0]
    assert (plan.once, plan.until, plan.min, plan.max) == (
        "2026-11-27T00:00:00Z", "2026-11-30T00:00:00Z", 5, 9)  # fmt: skip
    assert plan.rules is not None
    assert (plan.rules.steps, plan.rules.max) == ((Step(40, add=1),), 9)


def test_every_zone_of_the_table_exists() -> None:
    for name in zones._NAMES.values():
        assert ZoneInfo(name)
    assert zones.iana_zone("Nowhere Standard Time") is None
    assert zones.iana_zone("Europe/Paris") == "Europe/Paris"


# Kubernetes ---------------------------------------------------------------------------------------


def scaled(tmp_path: Path, *objects: str) -> Scaling:
    text = "---".join([DEPLOYMENT, *objects])
    return read_scaling(tmp_path, {"yaml": text}, "kubernetes_deployment")


def keda(triggers: str, more: str = "") -> str:
    return f"""
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: {{name: web, namespace: shop}}
spec:
  scaleTargetRef: {{name: web}}
  maxReplicaCount: 40
{more}  triggers:
{triggers}"""


@pytest.mark.parametrize(
    ("trigger", "metric", "target"),
    [
        ("aws-sqs-queue, metadata: {queueURL: https://sqs/x, queueLength: '20'}", "backlog", 20),
        ("azure-servicebus, metadata: {queueName: q, messageCount: '7'}", "backlog", 7),
        ("rabbitmq, metadata: {queueName: q, mode: QueueLength, value: '30'}", "queue", 30),
        ("kafka, metadata: {topic: t, consumerGroup: g, lagThreshold: '50'}", "backlog", 50),
        ("redis, metadata: {listName: l, listLength: '12'}", "queue", 12),
        ("gcp-pubsub, metadata: {subscriptionName: s, value: '15'}", "backlog", 15),
        (
            "aws-sqs-queue, metadata: {queueURL: x, queueLength: '9', scaleOnInFlight: 'false'}",
            "queue",
            9,
        ),
        (
            "rabbitmq, metadata: {host: 'http://mq:15672/v', queueName: q, mode: QueueLength, "
            "value: '30'}",
            "backlog",
            30,
        ),
        ("rabbitmq, metadata: {queueName: q, mode: MessageRate, value: '30'}", "requests", 30),
        ("nats-jetstream, metadata: {stream: s, consumer: c, lagStrategy: pending}", "queue", 10),
        ("redis-streams, metadata: {stream: s, consumerGroup: g, lagCount: '8'}", "queue", 8),
        (
            "solace-event-queue, metadata: {queueName: q, messageReceiveRateTarget: '6'}",
            "requests",
            6,
        ),
        (
            "prometheus, metadata: {query: 'sum(rate(http_requests_total[2m]))', threshold: '90'}",
            "requests",
            90,
        ),
        (
            "prometheus, metadata: {query: 'sum(increase(http_requests[2m]))', threshold: '240'}",
            "requests",
            2,
        ),
        (
            "prometheus, metadata: {query: 'sum(nginx_requests_in_flight)', threshold: '9'}",
            "concurrency",
            9,
        ),
    ],
)
def test_triggers_of_keda(tmp_path: Path, trigger: str, metric: str, target: float) -> None:
    found = scaled(tmp_path, keda(f"    - {{type: {trigger}}}\n"))
    assert (found.name, found.metric, found.target) == ("KEDA", metric, pytest.approx(target))
    assert (found.min, found.max, found.whole_group) == (1, 40, False)
    assert found.idle is not None, "KEDA goes to zero unless told otherwise"
    assert (found.idle.after, found.idle.poll) == (300, 30)


@pytest.mark.parametrize(
    ("trigger", "why"),
    [
        (
            "prometheus, metadata: {query: 'sum(cups_of_tea)', threshold: '9'}",
            "nothing in its name",
        ),
        ("rabbitmq, metadata: {queueName: q, mode: DeliverGetRate, value: '30'}", "rabbitmq"),
        ("redis-streams, metadata: {stream: s, consumerGroup: g}", "pendingEntriesCount"),
        ("mysql, metadata: {query: 'SELECT 1', queryValue: '4'}", "mysql"),
        ("solace-event-queue, metadata: {queueName: q}", "not known"),
        (
            "prometheus, metadata: {query: 'rate(requests{code=~\"5..\"}[1m])', threshold: '1'}",
            "failures",
        ),
    ],
)
def test_triggers_that_are_named(tmp_path: Path, trigger: str, why: str) -> None:
    found = scaled(tmp_path, keda(f"    - {{type: {trigger}}}\n"))
    assert not found.acts
    assert why in found.unread[0].why


@pytest.mark.parametrize(
    ("trigger", "target"),
    [
        ("activemq", 10),
        ("apache-kafka", 10),
        ("artemis-queue", 10),
        ("aws-sqs-queue", 5),
        ("azure-eventhub", 64),
        ("azure-queue", 5),
        ("azure-servicebus", 5),
        ("gcp-pubsub", 10),
        ("ibmmq", 20),
        ("kafka", 10),
        ("nats-jetstream", 10),
        ("nsq", 10),
        ("pulsar", 10),
        ("rabbitmq", 20),
        ("redis", 5),
        ("redis-streams", 5),
        ("temporal", 5),
    ],
)
def test_a_trigger_without_a_figure_has_the_one_of_keda(
    tmp_path: Path, trigger: str, target: float
) -> None:
    """The defaults stand in the ``keda:"...default="`` tags of pkg/scalers/*_scaler.go."""
    found = scaled(tmp_path, keda(f"    - {{type: {trigger}, metadata: {{queueName: q}}}}\n"))
    assert found.target == target
    assert found.metric in ("queue", "backlog")


def test_cpu_alone_never_goes_to_zero(tmp_path: Path) -> None:
    text = keda("    - {type: cpu, metricType: Utilization, metadata: {value: '70'}}\n")
    found = scaled(tmp_path, text)
    assert (found.min, found.idle, found.target) == (1, None, 70)
    assert "KEDA refuses" in found.unread[0].why


def test_cached_figures_and_ways_that_are_paused(tmp_path: Path) -> None:
    text = keda("    - {type: kafka, useCachedMetrics: true, metadata: {topic: t}}\n")
    text = text.replace(
        "namespace: shop}",
        "namespace: shop, annotations: {autoscaling.keda.sh/paused-scale-in: 'true'}}",
    )
    found = scaled(tmp_path, text)
    assert (found.period, found.delay) == (30, 0)
    assert (found.in_select, found.out_select) == ("off", "most")


def test_a_query_is_the_average_of_its_range(tmp_path: Path) -> None:
    trigger = "prometheus, metadata: {query: 'sum(rate(http_requests_total[2m]))', threshold: '9'}"
    assert scaled(tmp_path, keda(f"    - {{type: {trigger}}}\n")).window == 120


def test_keda_by_the_clock_beside_a_queue(tmp_path: Path) -> None:
    triggers = """    - type: aws-sqs-queue
      metadata: {queueURL: x, queueLength: "10", activationQueueLength: "5"}
    - type: cron
      metadata: {timezone: Europe/Paris, start: 0 8 * * *, end: 0 20 * * *, desiredReplicas: "12"}
"""
    more = (
        "  pollingInterval: 10\n  cooldownPeriod: 60\n  minReplicaCount: 3\n  idleReplicaCount: 0\n"
    )
    found = scaled(tmp_path, keda(triggers, more))
    assert found.min == 3
    assert found.idle is not None
    assert (found.idle.after, found.idle.wakes_at, found.idle.poll) == (60, 5, 10)
    assert found.plans == (
        Plan(cron="0 8 * * *", until="0 20 * * *", timezone="Europe/Paris", min=12),
    )
    kept = scaled(tmp_path / "kept", keda(triggers, "  minReplicaCount: 2\n"))
    assert (kept.min, kept.idle) == (2, None)


def hpa(metric: str, name: str = "web", low: int = 2) -> str:
    return f"""
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {{name: {name}, namespace: shop}}
spec:
  scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: web}}
  minReplicas: {low}
  maxReplicas: 20
  metrics:
    - {metric}
"""


def test_totals_and_averages_of_a_pod_autoscaler(tmp_path: Path) -> None:
    outside = (
        "{type: External, external: {metric: {name: sqs_messages_visible}, target: {type: %s}}}"
    )
    each = scaled(tmp_path / "a", hpa(outside % 'AverageValue, averageValue: "30"'))
    assert (each.metric, each.target, each.whole_group) == ("queue", 30, False)
    total = scaled(tmp_path / "b", hpa(outside % 'Value, value: "500"', low=0))
    assert (total.metric, total.target, total.whole_group) == ("queue", 500, True)
    assert total.idle is not None, "a plain autoscaler with no least pods goes to zero too"
    assert total.min == 1
    cpu = (
        "{type: Resource, resource: {name: cpu, target: {type: AverageValue, averageValue: 500m}}}"
    )
    assert scaled(tmp_path / "c", hpa(cpu)).target == pytest.approx(200), "half a core of 250m"


CPU = "{type: Resource, resource: {name: cpu, target: {type: Utilization, averageUtilization: 60}}}"


def test_two_autoscalers_stop_each_other(tmp_path: Path) -> None:
    found = scaled(tmp_path, hpa(CPU), hpa(CPU, "other"))
    assert not found.acts
    assert "stops scaling" in found.unread[0].why


def test_a_vertical_autoscaler_is_named_and_warned_about_beside_another(tmp_path: Path) -> None:
    vertical = """
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  targetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
  updatePolicy: {updateMode: %s}
"""
    both = scaled(tmp_path / "a", hpa(CPU), vertical % "Recreate")
    assert (both.metric, both.target) == ("cpu", 60)
    assert ["mode Recreate" in u.why or "advises against" in u.why for u in both.unread] == [
        True,
        True,
    ]
    off = scaled(tmp_path / "b", hpa(CPU), vertical % '"Off"')
    assert off.unread == ()


def test_the_http_add_on(tmp_path: Path) -> None:
    found = scaled(
        tmp_path,
        """
apiVersion: http.keda.sh/v1alpha1
kind: HTTPScaledObject
metadata: {name: web, namespace: shop}
spec:
  scaleTargetRef: {name: web, kind: Deployment, apiVersion: apps/v1, service: web, port: 80}
  replicas: {min: 0, max: 15}
  scaledownPeriod: 120
  scalingMetric: {requestRate: {targetValue: 25}}
""",
    )
    assert (found.metric, found.target, found.max) == ("requests", 25, 15)
    assert found.idle is not None
    assert (found.idle.after, found.idle.holds, found.idle.poll) == (120, True, 0.2)
    assert found.window == 60


ROUTE = """
apiVersion: http.keda.sh/v1beta1
kind: InterceptorRoute
metadata: {name: web, namespace: shop}
spec:
  target: {service: web, port: 80}
  scalingMetric: {concurrency: {targetValue: 40}, requestRate: {targetValue: 25, window: 30s}}
"""


VPA = """---
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  targetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
"""


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ("", "CPU and memory while it runs, each time with a new pod"),
        ("  updatePolicy: {updateMode: InPlace}\n", "without a restart (mode InPlace)"),
        ("  updatePolicy: {updateMode: 'Off'}\n", None),
        (
            "  resourcePolicy: {containerPolicies: [{containerName: web, mode: 'Off'}]}\n",
            None,
        ),
        (
            "  resourcePolicy: {containerPolicies: [{containerName: side, mode: 'Off'}]}\n",
            "CPU and memory",
        ),
        (
            "  resourcePolicy: {containerPolicies: [{containerName: '*', controlledResources: "
            "[memory], maxAllowed: {memory: 2Gi}}]}\n",
            "in memory while it runs, each time with a new pod in the place of the old one (mode "
            "Recreate) (web up to 2 GiB)",
        ),
    ],
)
def test_what_a_vertical_autoscaler_would_change(
    tmp_path: Path, more: str, said: str | None
) -> None:
    text = hpa("{type: Resource, resource: {name: cpu, target: {averageUtilization: 60}}}")
    found = scaled(tmp_path, text + VPA + more)
    whys = [u.why for u in found.unread if u.what == "a VerticalPodAutoscaler"]
    assert len(whys) == int(said is not None)
    assert said is None or said in whys[0]


def test_the_http_add_on_with_a_route_of_its_own(tmp_path: Path) -> None:
    trigger = "    - {type: external-push, metadata: {scalerAddress: x, interceptorRoute: web}}\n"
    found = scaled(tmp_path, keda(trigger) + "---" + ROUTE)
    assert [(r.metric, r.target, r.window) for r in found.rules] == [
        ("requests", 25, 30), ("concurrency", 40, 0)
    ]  # fmt: skip
    assert found.idle is not None
    assert found.idle.holds
    assert found.unread == ()


@pytest.mark.parametrize(
    ("given", "expected"),
    [("10m", 600), ("1h30m", 5400), ("1.5s", 1.5), ("Never", None), ("", None), (10, None)],
)
def test_durations_of_go(given: object, expected: float | None) -> None:
    assert seconds(given) == expected


def test_the_habits_of_a_node_autoscaler() -> None:
    profile = {"scan_interval": "20s", "scale_down_unneeded": "5m"}
    found = _habits({"auto_scaler_profile": [profile]}, None)
    assert (found.scan, found.keeps, found.pace) == (20, 300, 20)
    usual = _habits({}, None)
    assert (usual.scan, usual.keeps, usual.after_add, usual.threshold) == (10, 600, 600, 0.5)
    told = {"scale-down-unneeded-time": "2m", "scale-down-utilization-threshold": "0.7"}
    own = _habits({}, None, told)
    assert (own.keeps, own.threshold, own.at_once(40)) == (120, 0.7, 1)


# Azure Container Apps -----------------------------------------------------------------------------

_APP = """
resource "azurerm_container_app" "work" {
  name          = "work"
  revision_mode = "Single"
  template {
    max_replicas = 9
    container {
      name   = "work"
      image  = "work:1"
      cpu    = 0.5
      memory = "1Gi"
    }
    %s
  }
}
"""
_CUSTOM = """custom_scale_rule {
      name             = "q"
      custom_rule_type = "%s"
      metadata         = { %s }
    }"""
_BUILT_IN = """azure_queue_scale_rule {
      name         = "q"
      queue_name   = "jobs"
      queue_length = 20
      authentication {
        secret_name       = "s"
        trigger_parameter = "connection"
      }
    }"""


@pytest.mark.parametrize(
    ("rule", "metric", "target"),
    [
        (_BUILT_IN, "backlog", 20),
        (_CUSTOM % ("azure-queue", 'queueName = "jobs", queueLength = "20"'), "backlog", 20),
        (_CUSTOM % ("azure-queue", 'queueLength = "20", queueLengthStrategy = "visibleonly"'),
         "queue", 20),
        (_CUSTOM % ("azure-servicebus", 'queueName = "jobs"'), "backlog", 5),
        (_CUSTOM % ("aws-sqs-queue", 'queueLength = "7", scaleOnInFlight = "false"'), "queue", 7),
        (_CUSTOM % ("rabbitmq", 'mode = "MessageRate", value = "30"'), "requests", 30),
        (_CUSTOM % ("http", 'concurrentRequests = "40"'), "requests", 40),
        (_CUSTOM % ("tcp", 'concurrentConnections = "60"'), "concurrency", 60),
        (_CUSTOM % ("tcp", ""), "concurrency", 10),
    ],
)  # fmt: skip
def test_the_rules_of_a_container_app_count_as_keda_does(
    tmp_path: Path, rule: str, metric: str, target: float
) -> None:
    """``queueLengthStrategy`` is ``all`` unless set: pkg/scalers/azure_queue_scaler.go."""
    found = read_scaling(tmp_path, {"terraform": _APP % rule}, "azurerm_container_app")
    assert (found.metric, found.target, found.unread) == (metric, target, ())


def test_a_queue_rule_in_a_template_counts_the_same(tmp_path: Path) -> None:
    text = """
resource work 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'work'
  location: 'westeurope'
  properties: { template: {
    containers: [
      { name: 'work', image: 'work:1', resources: { cpu: json('0.5'), memory: '1Gi' } }
    ]
    scale: {
      maxReplicas: 9
      rules: [ { name: 'q', azureQueue: { queueName: 'jobs', queueLength: 20 } } ]
    }
  } }
}
"""
    found = read_scaling(tmp_path / "bicep", {"bicep": text}, "azurerm_container_app")
    same = read_scaling(tmp_path / "tf", {"terraform": _APP % _BUILT_IN}, "azurerm_container_app")
    assert (found.metric, found.target) == (same.metric, same.target) == ("backlog", 20)
