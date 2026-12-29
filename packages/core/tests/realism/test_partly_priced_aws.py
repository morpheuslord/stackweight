"""AWS types with a charge that no price list holds: the rest worked out by hand, the gap named."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from support.realism import estimate

EVALUATION = "aws_bedrockagentcore_online_evaluation_config.e"

CASES: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, str], set[str]]] = [
    # 5 million tokens read at 0.20 a million, half a million written at 1.00.
    (
        EVALUATION,
        {"online_evaluation_config_name": "e"},
        {"input_tokens_per_month": 5_000_000, "output_tokens_per_month": 500_000},
        {"input_tokens": "1.00", "output_tokens": "0.50"},
        {"tasks"},
    ),
    # Twenty Lite users at 3 a month and five Pro users at 20.
    (
        "aws_qbusiness_application.q",
        {"display_name": "q"},
        {"lite_users": 20, "pro_users": 5},
        {"lite_users": "60.00", "pro_users": "100.00"},
        {"index"},
    ),
    # Four servers for 730 hours at 0.028.
    (
        "aws_drs_replication_configuration_template.t",
        {"replication_server_instance_type": "t3.small"},
        {"replicating_servers": 4},
        {"replicating_servers": "81.76"},
        {"staging_area"},
    ),
    # One task of one vCPU and 2 GB, the provider's defaults: 730 x 0.04048 and 1,460 x 0.004445.
    (
        "aws_ecs_express_gateway_service.x86",
        {"service_name": "s"},
        {},
        {"vcpu_hours": "29.55", "memory_hours": "6.49"},
        {"load_balancer"},
    ),
    # Three Arm tasks of half a vCPU and 1 GB: 1,095 x 0.03238 and 2,190 x 0.00356.
    (
        "aws_ecs_express_gateway_service.arm",
        {
            "cpu": "512",
            "memory": "1024",
            "cpu_architecture": "ARM64",
            "scaling_target": [{"min_task_count": 3}],
        },
        {},
        {"vcpu_hours": "35.46", "memory_hours": "7.80"},
        {"load_balancer"},
    ),
    # 1,000 objects at 0.08; what the workers of a public workforce get comes on top.
    (
        "aws_sagemaker_labeling_job.l",
        {"human_task_config": [{"public_workforce_task_price": [{"amount_in_usd": [{}]}]}]},
        {"labeled_objects_per_month": 1000},
        {"labeled_objects": "80.00"},
        {"public_workforce"},
    ),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_the_priced_part_is_right_and_the_gap_is_named(
    case: tuple[str, dict[str, Any], dict[str, Any], dict[str, str], set[str]],
) -> None:
    address, attributes, usage, lines, gaps = case
    items = estimate({address: attributes}, {address: usage}).line_items
    priced = {i.component_id: i.monthly_usd for i in items if i.priced}
    assert {k: round(v or Decimal(0), 2) for k, v in priced.items()} == {
        k: Decimal(v) for k, v in lines.items()
    }
    assert {i.component_id for i in items if not i.priced} == gaps
