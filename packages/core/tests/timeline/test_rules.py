"""How groups scale and how large they are, read from the stack's code."""

from typing import Any

import pytest
from support.estimating import MemoryPrices, resource
from support.scenarios import make_stack

from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.infra import read_group
from stackweight.timeline.links import Links
from stackweight.timeline.rules import scaling_of, table_scaling
from stackweight.timeline.schema import RuntimeDef

CATALOG = Catalog.load_builtin()


def graph_of(*items: Resource, uses: dict[str, str] | None = None) -> StackGraph:
    edges = [
        Edge(source=a, target=b, kind=EdgeKind.REFERENCE, attribute=None)
        for a, b in (uses or {}).items()
    ]
    return build_graph(make_stack(list(items), edges=edges), CATALOG)


ASG = resource("aws_autoscaling_group.api", attrs={"min_size": 2, "max_size": 9})


def policy(**extra: Any) -> Resource:
    tracking = {
        "target_value": 50,
        "predefined_metric_specification": [{"predefined_metric_type": "ASGAverageCPUUtilization"}],
    }
    attrs = {"policy_type": "TargetTrackingScaling", "target_tracking_configuration": [tracking]}
    return resource("aws_autoscaling_policy.cpu", attrs={**attrs, **extra})


def test_target_tracking_on_an_auto_scaling_group() -> None:
    graph = graph_of(ASG, policy(), uses={"aws_autoscaling_policy.cpu": ASG.address})
    found = scaling_of(ASG.address, Links(graph))
    assert found is not None
    assert (found.min, found.max, found.metric, found.target) == (2, 9, "cpu", 50)
    assert found.period == 300, "basic monitoring reports every five minutes"
    assert found.warm_up == 300
    assert "asg.metric_period_s" in found.facts


def test_an_own_warm_up_wins() -> None:
    graph = graph_of(
        ASG, policy(estimated_instance_warmup=60), uses={"aws_autoscaling_policy.cpu": ASG.address}
    )
    found = scaling_of(ASG.address, Links(graph))
    assert found is not None
    assert found.warm_up == 60


def test_step_scaling_takes_the_threshold_from_the_alarm() -> None:
    steps = [
        {"metric_interval_lower_bound": 0, "scaling_adjustment": 1},
        {"metric_interval_lower_bound": 20, "scaling_adjustment": 3},
    ]
    step_policy = resource(
        "aws_autoscaling_policy.steps",
        attrs={
            "policy_type": "StepScaling",
            "adjustment_type": "ChangeInCapacity",
            "step_adjustment": steps,
        },
    )
    alarm = resource(
        "aws_cloudwatch_metric_alarm.high",
        attrs={
            "metric_name": "CPUUtilization",
            "threshold": 60,
            "period": 60,
            "evaluation_periods": 2,
        },
    )
    stack = make_stack(
        [ASG, step_policy, alarm],
        edges=[
            Edge(source=step_policy.address, target=ASG.address, kind=EdgeKind.REFERENCE),
            Edge(
                source=alarm.address,
                target=step_policy.address,
                kind=EdgeKind.REFERENCE,
                attribute="alarm_actions",
            ),
        ],
    )
    found = scaling_of(ASG.address, Links(build_graph(stack, CATALOG)))
    assert found is not None
    assert [(s.above, s.add) for s in found.steps] == [(60, 1), (80, 3)]
    assert found.points_out == 2


def test_ecs_and_table_scaling_need_their_own_dimension() -> None:
    service = resource("aws_ecs_service.web", attrs={"desired_count": 2})
    target = resource(
        "aws_appautoscaling_target.web",
        attrs={
            "min_capacity": 2,
            "max_capacity": 20,
            "scalable_dimension": "ecs:service:DesiredCount",
        },
    )
    tracking = {
        "target_value": 70,
        "scale_out_cooldown": 30,
        "predefined_metric_specification": [
            {"predefined_metric_type": "ECSServiceAverageMemoryUtilization"}
        ],
    }
    rule = resource(
        "aws_appautoscaling_policy.web",
        attrs={"target_tracking_scaling_policy_configuration": [tracking]},
    )
    uses = {target.address: service.address, rule.address: target.address}
    links = Links(graph_of(service, target, rule, uses=uses))
    found = scaling_of(service.address, links)
    assert found is not None
    assert (found.metric, found.target, found.cooldown_out, found.cooldown_in) == (
        "memory",
        70,
        30,
        300,
    )
    assert table_scaling(service.address, links, "ReadCapacityUnits") is None


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        ([{"kind": "cpu_utilization", "value": 65}], ("cpu", 65)),
        # Half a core each, of pods that ask for a quarter.
        ([{"kind": "cpu_average", "value": 0.5}], ("cpu", 200)),
        ([{"kind": "memory_utilization", "value": 70}], ("memory", 70)),
        ([{"kind": "pods", "name": "http_requests", "value": 100}], ("requests", 100)),
        ([{"kind": "external", "name": "queue_depth", "value": 5}], ("queue", 5)),
        ([{"kind": "external", "name": "sun_height", "value": 5}], None),
    ],
)
def test_a_pod_autoscaler_is_read_from_the_workload(
    metrics: list[dict[str, object]], expected: tuple[str, float] | None
) -> None:
    attributes = {
        "scaled_by": "kubernetes_horizontal_pod_autoscaler.web",
        "min_replicas": 3,
        "max_replicas": 30,
        "scaling_metrics": metrics,
        "pod_cpu_request": 0.25,
    }
    workload = resource("kubernetes_deployment.web", attrs=attributes)
    found = scaling_of(workload.address, Links(graph_of(workload)))
    assert found is not None
    if expected is None:
        assert not found.acts, "a metric nobody can read gets no other rule in its place"
        assert "sun_height" in found.unread[0].why
        return
    assert (found.min, found.max, found.period, found.window_in) == (3, 30, 15, 300)
    assert (found.metric, found.target) == expected


def test_an_azure_scale_set_and_a_managed_instance_group() -> None:
    vmss = resource("azurerm_linux_virtual_machine_scale_set.web", attrs={"instances": 2})
    rule = {
        "metric_trigger": [
            {"metric_name": "Percentage CPU", "threshold": 75, "time_window": "PT10M"}
        ],
        "scale_action": [{"direction": "Increase", "type": "ChangeCount", "value": "2"}],
    }
    profile = {"capacity": [{"minimum": 2, "maximum": 8}], "rule": [rule]}
    setting = resource("azurerm_monitor_autoscale_setting.web", attrs={"profile": [profile]})
    mig = resource("google_compute_instance_group_manager.web", attrs={"target_size": 2})
    scaler = resource(
        "google_compute_autoscaler.web",
        attrs={
            "autoscaling_policy": [
                {
                    "min_replicas": 2,
                    "max_replicas": 6,
                    "cooldown_period": 90,
                    "cpu_utilization": [{"target": 0.55}],
                }
            ]
        },
    )
    stack = make_stack(
        [vmss, setting, mig, scaler],
        edges=[
            Edge(
                source=setting.address,
                target=vmss.address,
                kind=EdgeKind.REFERENCE,
                attribute="target_resource_id",
            ),
            Edge(
                source=scaler.address,
                target=mig.address,
                kind=EdgeKind.REFERENCE,
                attribute="target",
            ),
        ],
    )
    links = Links(build_graph(stack, CATALOG))
    azure, google = scaling_of(vmss.address, links), scaling_of(mig.address, links)
    assert azure is not None
    assert google is not None
    assert [(s.above, s.add) for s in azure.steps] == [(75, 2)]
    assert (google.target, google.warm_up, google.max) == (pytest.approx(55), 90, 6)


def test_a_group_nothing_scales_has_no_rule() -> None:
    fixed = resource("aws_autoscaling_group.fixed", attrs={"min_size": 3, "max_size": 3})
    assert scaling_of(fixed.address, Links(graph_of(fixed))) is None
    assert scaling_of(ASG.address, Links(graph_of(ASG))) is None


def group(item: Resource, **runtime: Any) -> Any:
    settings = [RuntimeDef(target=item.address, **runtime)] if runtime else []
    return read_group(item.address, Links(graph_of(item)), MemoryPrices(), settings)


def test_burstable_sizes_bring_credits() -> None:
    t3 = group(resource("aws_instance.a", attrs={"instance_type": "t3.medium"}))
    assert (t3.cpu_credits.baseline, t3.unlimited) == (0.2, True)
    t2 = group(resource("aws_instance.b", attrs={"instance_type": "t2.micro"}))
    assert not t2.unlimited
    limited = group(
        resource("aws_instance.c", attrs={"instance_type": "t3.medium"}), unlimited_credits=False
    )
    assert not limited.unlimited


def test_volumes_bring_their_limits() -> None:
    db = {"allocated_storage": 100, "storage_type": "gp2", "engine": "postgres"}
    gp2 = group(resource("aws_db_instance.a", attrs=db))
    assert (gp2.disk_io.baseline, gp2.disk_io.ceiling, gp2.disk_io.credits) == (300, 3000, 5.4e6)
    gp3 = group(resource("aws_db_instance.b", attrs={**db, "storage_type": "gp3"}))
    assert gp3.disk_io.baseline == 3000
    striped = {**db, "storage_type": "gp3", "allocated_storage": 400}
    assert group(resource("aws_db_instance.c", attrs=striped)).disk_io.baseline == 12000


def test_serverless_platforms_grow_by_themselves() -> None:
    function = group(resource("aws_lambda_function.a"))
    assert (function.elastic.kind, function.elastic.high, function.elastic.grow) == (
        "function",
        1000,
        100,
    )
    reserved = resource("aws_lambda_function.b", attrs={"reserved_concurrent_executions": 20})
    assert group(reserved).elastic.hard_limit == "reserved concurrency"
    aurora = resource(
        "aws_rds_cluster.a",
        attrs={"serverlessv2_scaling_configuration": [{"min_capacity": 0.5, "max_capacity": 16}]},
    )
    assert (group(aurora).elastic.kind, group(aurora).instances) == ("acu", 0.5)


def test_settings_replace_what_the_code_says() -> None:
    found = group(
        resource("aws_instance.a"),
        instances=3,
        vcpus=2,
        memory="4GiB",
        ready_after="90s",
        scaling={"min": 3, "max": 9, "target": 60},
    )
    assert (found.instances, found.vcpus, found.memory) == (3, 2, 4 * 1024**3)
    assert (found.ready_after, found.scaling.max, found.scaling.target) == (90, 9, 60)


def test_pods_read_their_limits() -> None:
    attributes = {
        "replicas": 2,
        "pod_cpu_limit": 1.0,
        "pod_cpu_request": 0.5,
        "pod_memory_limit_gib": 0.5,
    }
    found = group(resource("kubernetes_deployment.a", attrs=attributes))
    assert (found.vcpus, found.memory, found.instances) == (1.0, 512 * 1024**2, 2)
    assert found.vcpus_requested == 0.5, "autoscalers compare CPU use with the request"
