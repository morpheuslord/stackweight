"""Nested arguments of modules, checked against the collections' own documentation.

The names were read on 26 December 2026 in ``plugins/modules`` of
https://github.com/ansible-collections/community.aws (autoscaling_policy,
application_autoscaling_policy),
https://github.com/ansible-collections/amazon.aws (cloudwatch_metric_alarm),
https://github.com/ansible-collections/azure (azure_rm_autoscale, azure_rm_aks) and
https://github.com/ansible-collections/google.cloud (gcp_compute_autoscaler,
gcp_cloudrunv2_service).
"""

from __future__ import annotations

from typing import Any

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.ansible.shapes import SHAPES


def test_target_tracking_has_the_module_s_own_spelling() -> None:
    given = {
        "target_value": 60,
        "disable_scalein": True,
        "predefined_metric_spec": {"predefined_metric_type": "ASGAverageCPUUtilization"},
    }
    assert SHAPES["target_tracking"](given) == [
        {
            "target_value": 60,
            "disable_scale_in": True,
            "predefined_metric_specification": [
                {"predefined_metric_type": "ASGAverageCPUUtilization"}
            ],
        }
    ]


def test_a_rule_of_azure_has_the_defaults_of_the_module() -> None:
    rule: dict[str, Any] = {
        "metric_name": "Percentage CPU",
        "metric_namespace": "microsoft.compute/virtualmachinescalesets",
        "divide_per_instance": True,
        "dimensions": [{"dimension_name": "VMName", "operator": "Equals", "values": ["a"]}],
        "time_window": 10,
        "time_grain": 1,
        "direction": "Increase",
        "type": "ChangeCount",
        "value": "1",
        "cooldown": 5,
    }
    found: Any = SHAPES["autoscale_profiles"]([{"name": "usual", "count": "2", "rules": [rule]}])
    trigger, action = (found[0]["rule"][0][k][0] for k in ("metric_trigger", "scale_action"))
    assert (trigger["operator"], trigger["threshold"]) == ("GreaterThan", 70)
    assert (trigger["statistic"], trigger["time_aggregation"]) == ("Average", "Average")
    assert trigger["divide_by_instance_count"] is True
    assert trigger["dimensions"] == [{"name": "VMName", "operator": "Equals", "values": ["a"]}]
    assert (trigger["time_window"], action["cooldown"]) == ("PT10M", "PT5M")


@pytest.mark.parametrize(
    "names",
    [
        ("min_num_replicas", "max_num_replicas", "cool_down_period_sec", "utilization_target"),
        ("minReplicas", "maxReplicas", "cooldownPeriod", "target"),
    ],
)
def test_an_autoscaler_of_google_with_either_name(names: tuple[str, str, str, str]) -> None:
    least, most, wait, target = names
    policy = {
        least: 2,
        most: 9,
        wait: 90,
        "cpu_utilization": {target: 0.6, "predictive_method": "OPTIMIZE_AVAILABILITY"},
        "scale_in_control": {
            "time_window_sec": 600,
            "max_scaled_in_replicas": {"fixed": 1},
        },
    }
    assert SHAPES["autoscaling_policy"](policy) == [
        {
            "min_replicas": 2,
            "max_replicas": 9,
            "cooldown_period": 90,
            "cpu_utilization": [{"target": 0.6, "predictive_method": "OPTIMIZE_AVAILABILITY"}],
            "scale_in_control": [
                {"time_window_sec": 600, "max_scaled_in_replicas": [{"fixed": 1}]}
            ],
        }
    ]


def test_an_alarm_with_several_metrics() -> None:
    stat = {
        "metric": {
            "namespace": "AWS/SQS",
            "metric_name": "ApproximateNumberOfMessagesVisible",
            "dimensions": [{"name": "QueueName", "value": "jobs"}],
        },
        "period": 60,
        "stat": "Average",
    }
    found = SHAPES["alarm_metrics"](
        [
            {"id": "m1", "metric_stat": stat, "return_data": False},
            {"id": "e1", "expression": "m1 / 2", "return_data": True},
        ]
    )
    assert found == [
        {
            "id": "m1",
            "return_data": False,
            "metric": [
                {
                    "namespace": "AWS/SQS",
                    "metric_name": "ApproximateNumberOfMessagesVisible",
                    "period": 60,
                    "stat": "Average",
                    "dimensions": {"QueueName": "jobs"},
                }
            ],
        },
        {"id": "e1", "expression": "m1 / 2", "return_data": True},
    ]


def test_what_is_not_known_stays_so() -> None:
    assert SHAPES["target_tracking"](Unknown.of("later")) is None
    assert SHAPES["alarm_metrics"](None) is None


def test_an_application_scaling_policy_has_the_names_of_the_api() -> None:
    steps = {
        "AdjustmentType": "ChangeInCapacity",
        "Cooldown": 120,
        "StepAdjustments": [{"MetricIntervalLowerBound": 0, "ScalingAdjustment": 2}],
    }
    assert SHAPES["application_scaling"](steps) == [
        {
            "adjustment_type": "ChangeInCapacity",
            "cooldown": 120,
            "step_adjustment": [{"metric_interval_lower_bound": 0, "scaling_adjustment": 2}],
        }
    ]
    custom = {"MetricName": "Depth", "Dimensions": [{"Name": "Queue", "Value": "jobs"}]}
    assert SHAPES["application_scaling"](
        {"TargetValue": 60, "CustomizedMetricSpecification": custom}
    ) == [
        {
            "target_value": 60,
            "customized_metric_specification": [
                {"metric_name": "Depth", "dimensions": [{"name": "Queue", "value": "jobs"}]}
            ],
        }
    ]


def test_the_default_pool_is_the_first_of_the_system() -> None:
    pools = [
        {"name": "web", "count": 3, "mode": "User"},
        {"name": "base", "count": 2, "mode": "System"},
    ]
    web, base = (
        {"name": "web", "node_count": 3, "mode": "User"},
        {"name": "base", "node_count": 2, "mode": "System"},
    )
    assert SHAPES["default_node_pool"](pools) == [base]
    assert SHAPES["more_node_pools"](pools) == [web]
    assert SHAPES["default_node_pool"](pools[:1]) == [web]
    assert SHAPES["default_node_pool"]([]) is None


def test_settings_inside_settings_are_blocks_and_limits_a_map() -> None:
    given = {
        "scaling": {"max_instance_count": 9, "min_instance_count": None},
        "containers": [{"image": "it:1", "resources": {"limits": {"cpu": "2"}}}],
    }
    assert SHAPES["nested_blocks"](given) == [
        {
            "scaling": [{"max_instance_count": 9}],
            "containers": [{"image": "it:1", "resources": [{"limits": {"cpu": "2"}}]}],
        }
    ]


def test_containers_that_are_not_known_are_no_text() -> None:
    assert SHAPES["containers_text"]([{"name": "it"}]) == '[{"name": "it"}]'
    given = [{"name": "it", "image": Unknown.of("later")}]
    assert SHAPES["containers_text"](given) is given
