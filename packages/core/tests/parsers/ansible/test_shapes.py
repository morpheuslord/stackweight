"""Nested arguments of modules, checked against the collections' own documentation.

The names were read on 26 December 2026 in ``plugins/modules`` of
https://github.com/ansible-collections/community.aws (autoscaling_policy),
https://github.com/ansible-collections/amazon.aws (cloudwatch_metric_alarm),
https://github.com/ansible-collections/azure (azure_rm_autoscale) and
https://github.com/ansible-collections/google.cloud (gcp_compute_autoscaler).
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
