"""Hidden-cost rules on minimal graphs.

The rules here are written in the tests to exercise each v1 rule id's shape (resource or
flow scope, conditions, usage keys). The shipped rule files live in the catalog and are
checked by the catalog tests.
"""

from decimal import Decimal
from typing import Any

import pytest
from support.estimating import MemoryPrices, SimpleGraph, attr, hidden_rule, make_catalog, resource

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.hidden import hidden_line_items
from stackweight.estimate.model import Flow, ResourceState
from stackweight.models.values import AttrValue, Source

GIB = 1073741824


def comp(rule_id: str, quantity: str, unit: str = "hour", **extra: Any) -> dict[str, Any]:
    return {
        "id": extra.pop("id", "charge"),
        "unit": unit,
        "quantity": quantity,
        "price": {"service": "Hidden", "filters": {"usagetype": rule_id}},
        **extra,
    }


def gb(rule_id: str, quantity: str = "flow.bytes_per_month / unit_bytes", **extra: Any):
    return comp(rule_id, quantity, "GB", unit_bytes=GIB, **extra)


RULES: dict[str, dict[str, Any]] = {
    "aws.public_ipv4": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_instance", "aws_eip", "aws_nat_gateway", "aws_lb"],
        "when": (
            'resource.type != "aws_instance" || '
            "(has(resource.attrs.associate_public_ip_address) && "
            "resource.attrs.associate_public_ip_address)"
        ),
        "components": [
            comp(
                "aws.public_ipv4",
                '730.0 * (resource.type == "aws_lb" ? double(size(resource.attrs.subnets)) : 1.0)',
            )
        ],
    },
    "aws.nat_data_processing": {
        "provider": "aws",
        "scope": "flow",
        "applies_to": ["*"],
        "when": 'flow.via_type == "aws_nat_gateway"',
        "components": [gb("aws.nat_data_processing")],
    },
    "aws.cross_az_transfer": {
        "provider": "aws",
        "scope": "flow",
        "applies_to": ["*"],
        "when": "flow.crosses_zone",
        "components": [
            gb(
                "aws.cross_az_transfer",
                "2.0 * flow.bytes_per_month * flow.cross_zone_share / unit_bytes",
            )
        ],
    },
    "aws.internet_egress": {
        "provider": "aws",
        "scope": "flow",
        "applies_to": ["*"],
        "when": "flow.leaves_provider",
        "components": [gb("aws.internet_egress")],
    },
    "aws.cloudwatch_logs": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_lambda_function", "aws_ecs_service", "aws_flow_log"],
        "when": "true",
        "components": [
            gb(
                "aws.cloudwatch_logs",
                "usage.log_bytes_per_month / unit_bytes",
                usage_keys=["log_bytes_per_month"],
            )
        ],
    },
    "aws.eks_extended_support": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_eks_cluster"],
        "when": 'resource.attrs.version in ["1.23", "1.24", "1.25", "1.26"]',
        "components": [comp("aws.eks_extended_support", "730")],
    },
    "aws.rds_extended_support": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_db_instance", "aws_rds_cluster"],
        "when": (
            'resource.attrs.engine == "mysql" && resource.attrs.engine_version.startsWith("5.7")'
        ),
        "components": [comp("aws.rds_extended_support", "730.0 * 2.0")],
    },
    "aws.ebs_snapshots": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_backup_plan", "aws_dlm_lifecycle_policy"],
        "when": "true",
        "components": [
            gb(
                "aws.ebs_snapshots",
                "usage.snapshot_bytes / unit_bytes",
                usage_keys=["snapshot_bytes"],
            )
        ],
    },
    "aws.kms_keys": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_kms_key"],
        "when": "!has(resource.attrs.is_enabled) || resource.attrs.is_enabled",
        "components": [
            comp("aws.kms_keys", "1", "key", id="key_month"),
            comp(
                "aws.kms_keys",
                "usage.requests / 10000.0",
                "10k requests",
                id="requests",
                usage_keys=["requests"],
            ),
        ],
    },
    "aws.secrets_manager": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_secretsmanager_secret"],
        "when": "true",
        "components": [comp("aws.secrets_manager", "1", "secret")],
    },
    "aws.ebs_root_volumes": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_instance", "aws_launch_template"],
        "when": "has(resource.attrs.root_block_device)",
        "components": [
            comp(
                "aws.ebs_root_volumes",
                "double(resource.attrs.root_block_device[0].volume_size)",
                "GB",
            )
        ],
    },
    "aws.lb_capacity_units": {
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_lb"],
        "when": 'resource.attrs.load_balancer_type in ["application", "network"]',
        "components": [
            comp(
                "aws.lb_capacity_units",
                "usage.lcu_per_hour * 730.0",
                "LCU-hour",
                usage_keys=["lcu_per_hour"],
            )
        ],
    },
    "azure.public_ip": {
        "provider": "azure",
        "scope": "resource",
        "applies_to": ["azurerm_public_ip"],
        "when": 'resource.attrs.sku == "Standard"',
        "components": [comp("azure.public_ip", "730")],
    },
    "azure.bandwidth_egress": {
        "provider": "azure",
        "scope": "flow",
        "applies_to": ["*"],
        "when": "flow.leaves_provider || flow.crosses_zone",
        "components": [gb("azure.bandwidth_egress")],
    },
    "azure.log_analytics_ingestion": {
        "provider": "azure",
        "scope": "resource",
        "applies_to": ["azurerm_monitor_diagnostic_setting"],
        "when": "has(resource.attrs.log_analytics_workspace_id)",
        "components": [
            gb(
                "azure.log_analytics_ingestion",
                "usage.log_bytes_per_month / unit_bytes",
                usage_keys=["log_bytes_per_month"],
            )
        ],
    },
    "azure.managed_disk_os": {
        "provider": "azure",
        "scope": "resource",
        "applies_to": ["azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine"],
        "when": "!has(resource.attrs.os_managed_disk_id)",
        "components": [comp("azure.managed_disk_os", "1", "disk")],
    },
    "gcp.external_ip": {
        "provider": "gcp",
        "scope": "resource",
        "applies_to": ["google_compute_instance", "google_compute_forwarding_rule"],
        "when": (
            'resource.type == "google_compute_forwarding_rule" ? '
            'resource.attrs.load_balancing_scheme == "EXTERNAL" : '
            "size(resource.attrs.network_interface[0].access_config) > 0"
        ),
        "components": [comp("gcp.external_ip", "730")],
    },
    "gcp.egress": {
        "provider": "gcp",
        "scope": "flow",
        "applies_to": ["*"],
        "when": "flow.leaves_provider || flow.crosses_zone",
        "components": [gb("gcp.egress")],
    },
    "gcp.cloud_logging_ingestion": {
        "provider": "gcp",
        "scope": "resource",
        "applies_to": ["google_cloud_run_v2_service"],
        "when": "usage.log_bytes_per_month / unit_bytes > 50.0",
        "components": [
            gb(
                "gcp.cloud_logging_ingestion",
                "usage.log_bytes_per_month / unit_bytes - 50.0",
                usage_keys=["log_bytes_per_month"],
            )
        ],
    },
    "gcp.boot_disks": {
        "provider": "gcp",
        "scope": "resource",
        "applies_to": ["google_compute_instance", "google_compute_instance_template"],
        "when": "!has(resource.attrs.boot_disk[0].source)",
        "components": [
            comp(
                "gcp.boot_disks",
                "double(resource.attrs.boot_disk[0].initialize_params[0].size)",
                "GB",
            )
        ],
    },
}

SPEC_RULE_IDS = {
    "aws.public_ipv4",
    "aws.nat_data_processing",
    "aws.cross_az_transfer",
    "aws.internet_egress",
    "aws.cloudwatch_logs",
    "aws.eks_extended_support",
    "aws.rds_extended_support",
    "aws.ebs_snapshots",
    "aws.kms_keys",
    "aws.secrets_manager",
    "aws.ebs_root_volumes",
    "aws.lb_capacity_units",
    "azure.public_ip",
    "azure.bandwidth_egress",
    "azure.log_analytics_ingestion",
    "azure.managed_disk_os",
    "gcp.external_ip",
    "gcp.egress",
    "gcp.cloud_logging_ingestion",
    "gcp.boot_disks",
}

REGION = {"aws": "us-east-1", "azure": "eastus", "gcp": "us-central1"}


def prices() -> MemoryPrices:
    p = MemoryPrices()
    for rule_id, rule in RULES.items():
        provider = rule["provider"]
        p.add(
            f"SKU-{rule_id}",
            "0.01",
            provider=provider,
            service="Hidden",
            region=REGION[provider],
            unit="Units",
            usagetype=rule_id,
        )
    return p


def items_for(rule_id, items, usage=None, flows=()):
    catalog = make_catalog(hidden=[hidden_rule({"id": rule_id, **RULES[rule_id]})])
    return hidden_line_items(SimpleGraph(items), usage or {}, list(flows), catalog, prices())


def res(address, attrs=None, zone=None, **kw):
    provider = {"azurerm": "azure", "google": "gcp"}.get(address.split("_")[0], "aws")
    return resource(address, attrs=attrs, zone=zone, region=REGION[provider], **kw)


def test_rule_table_covers_every_spec_rule():
    assert set(RULES) == SPEC_RULE_IDS


# (rule id, resources, usage, flows, expected quantities by component id)
POSITIVE = [
    ("aws.public_ipv4", [res("aws_eip.a")], {}, [], {"charge": "730.0"}),
    (
        "aws.nat_data_processing",
        [res("aws_instance.a", zone="a"), res("aws_nat_gateway.n", zone="a")],
        {},
        [
            Flow(
                source="aws_instance.a",
                target="internet",
                bytes_per_month=5 * GIB,
                via="aws_nat_gateway.n",
            )
        ],
        {"charge": "5.0"},
    ),
    (
        "aws.cross_az_transfer",
        [res("aws_instance.a", zone="us-east-1a"), res("aws_db_instance.d", zone="us-east-1b")],
        {},
        [Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=10 * GIB)],
        {"charge": "20.0"},
    ),
    (
        "aws.internet_egress",
        [res("aws_instance.a", zone="a")],
        {},
        [Flow(source="aws_instance.a", target="internet", bytes_per_month=3 * GIB)],
        {"charge": "3.0"},
    ),
    (
        "aws.cloudwatch_logs",
        [res("aws_lambda_function.f")],
        {"aws_lambda_function.f": {"log_bytes_per_month": 2.0 * GIB}},
        [],
        {"charge": "2.0"},
    ),
    (
        "aws.eks_extended_support",
        [res("aws_eks_cluster.k", {"version": "1.24"})],
        {},
        [],
        {"charge": "730"},
    ),
    (
        "aws.rds_extended_support",
        [res("aws_db_instance.d", {"engine": "mysql", "engine_version": "5.7.44"})],
        {},
        [],
        {"charge": "1460.0"},
    ),
    (
        "aws.ebs_snapshots",
        [res("aws_backup_plan.b")],
        {"aws_backup_plan.b": {"snapshot_bytes": 100.0 * GIB}},
        [],
        {"charge": "100.0"},
    ),
    (
        "aws.kms_keys",
        [res("aws_kms_key.k")],
        {"aws_kms_key.k": {"requests": 250000.0}},
        [],
        {"key_month": "1", "requests": "25.0"},
    ),
    ("aws.secrets_manager", [res("aws_secretsmanager_secret.s")], {}, [], {"charge": "1"}),
    (
        "aws.ebs_root_volumes",
        [res("aws_instance.a", {"root_block_device.volume_size": attr(8, Source.DEFAULT)})],
        {},
        [],
        {"charge": "8.0"},
    ),
    (
        "aws.lb_capacity_units",
        [res("aws_lb.l", {"load_balancer_type": "application"})],
        {"aws_lb.l": {"lcu_per_hour": 2.0}},
        [],
        {"charge": "1460.0"},
    ),
    (
        "azure.public_ip",
        [res("azurerm_public_ip.p", {"sku": "Standard"})],
        {},
        [],
        {"charge": "730"},
    ),
    (
        "azure.bandwidth_egress",
        [res("azurerm_linux_virtual_machine.v", zone="1")],
        {},
        [
            Flow(
                source="azurerm_linux_virtual_machine.v", target="internet", bytes_per_month=4 * GIB
            )
        ],
        {"charge": "4.0"},
    ),
    (
        "azure.log_analytics_ingestion",
        [res("azurerm_monitor_diagnostic_setting.d", {"log_analytics_workspace_id": "w"})],
        {"azurerm_monitor_diagnostic_setting.d": {"log_bytes_per_month": 7.0 * GIB}},
        [],
        {"charge": "7.0"},
    ),
    ("azure.managed_disk_os", [res("azurerm_linux_virtual_machine.v")], {}, [], {"charge": "1"}),
    (
        "gcp.external_ip",
        [res("google_compute_instance.i", {"network_interface": [{"access_config": [{}]}]})],
        {},
        [],
        {"charge": "730"},
    ),
    (
        "gcp.egress",
        [
            res("google_compute_instance.i", zone="us-central1-a"),
            res("google_sql_database_instance.d", zone="us-central1-b"),
        ],
        {},
        [
            Flow(
                source="google_compute_instance.i",
                target="google_sql_database_instance.d",
                bytes_per_month=6 * GIB,
            )
        ],
        {"charge": "6.0"},
    ),
    (
        "gcp.cloud_logging_ingestion",
        [res("google_cloud_run_v2_service.s")],
        {"google_cloud_run_v2_service.s": {"log_bytes_per_month": 70.0 * GIB}},
        [],
        {"charge": "20.0"},
    ),
    (
        "gcp.boot_disks",
        [res("google_compute_instance.i", {"boot_disk": [{"initialize_params": [{"size": 20}]}]})],
        {},
        [],
        {"charge": "20.0"},
    ),
]

NEGATIVE = [
    ("aws.public_ipv4", [res("aws_instance.a", {"associate_public_ip_address": False})], {}, []),
    (
        "aws.nat_data_processing",
        [res("aws_instance.a", zone="a")],
        {},
        [Flow(source="aws_instance.a", target="internet", bytes_per_month=GIB)],
    ),
    (
        "aws.cross_az_transfer",
        [res("aws_instance.a", zone="us-east-1a"), res("aws_db_instance.d", zone="us-east-1a")],
        {},
        [Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB)],
    ),
    (
        "aws.internet_egress",
        [res("aws_instance.a", zone="a"), res("aws_s3_bucket.b")],
        {},
        [Flow(source="aws_instance.a", target="aws_s3_bucket.b", bytes_per_month=GIB)],
    ),
    ("aws.cloudwatch_logs", [res("aws_instance.a")], {}, []),
    ("aws.eks_extended_support", [res("aws_eks_cluster.k", {"version": "1.31"})], {}, []),
    (
        "aws.rds_extended_support",
        [res("aws_db_instance.d", {"engine": "mysql", "engine_version": "8.0.39"})],
        {},
        [],
    ),
    ("aws.ebs_snapshots", [res("aws_ebs_volume.v")], {}, []),
    ("aws.kms_keys", [res("aws_kms_key.k", {"is_enabled": False})], {}, []),
    ("aws.secrets_manager", [res("aws_secretsmanager_secret_version.v")], {}, []),
    ("aws.ebs_root_volumes", [res("aws_instance.a")], {}, []),
    ("aws.lb_capacity_units", [res("aws_lb.l", {"load_balancer_type": "gateway"})], {}, []),
    ("azure.public_ip", [res("azurerm_public_ip.p", {"sku": "Basic"})], {}, []),
    (
        "azure.bandwidth_egress",
        [res("azurerm_linux_virtual_machine.v", zone="1"), res("azurerm_redis_cache.r", zone="1")],
        {},
        [
            Flow(
                source="azurerm_linux_virtual_machine.v",
                target="azurerm_redis_cache.r",
                bytes_per_month=GIB,
            )
        ],
    ),
    (
        "azure.log_analytics_ingestion",
        [res("azurerm_monitor_diagnostic_setting.d", {"storage_account_id": "s"})],
        {},
        [],
    ),
    (
        "azure.managed_disk_os",
        [res("azurerm_linux_virtual_machine.v", {"os_managed_disk_id": "d"})],
        {},
        [],
    ),
    (
        "gcp.external_ip",
        [res("google_compute_instance.i", {"network_interface": [{"access_config": []}]})],
        {},
        [],
    ),
    (
        "gcp.egress",
        [
            res("google_compute_instance.i", zone="us-central1-a"),
            res("google_sql_database_instance.d", zone="us-central1-a"),
        ],
        {},
        [
            Flow(
                source="google_compute_instance.i",
                target="google_sql_database_instance.d",
                bytes_per_month=GIB,
            )
        ],
    ),
    (
        "gcp.cloud_logging_ingestion",
        [res("google_cloud_run_v2_service.s")],
        {"google_cloud_run_v2_service.s": {"log_bytes_per_month": 10.0 * GIB}},
        [],
    ),
    (
        "gcp.boot_disks",
        [res("google_compute_instance.i", {"boot_disk": [{"source": "disk-1"}]})],
        {},
        [],
    ),
]


@pytest.mark.parametrize(
    ("rule_id", "items", "usage", "flows", "expected"), POSITIVE, ids=[c[0] for c in POSITIVE]
)
def test_rule_fires_with_quantity(rule_id, items, usage, flows, expected):
    out = items_for(rule_id, items, usage, flows)
    assert {i.component_id: i.quantity for i in out} == {k: Decimal(v) for k, v in expected.items()}
    for item in out:
        assert item.priced, item.reason
        assert item.category == "hidden"
        assert item.rule_id == rule_id
        assert item.monthly_usd == item.quantity * Decimal("0.01")


@pytest.mark.parametrize(
    ("rule_id", "items", "usage", "flows"), NEGATIVE, ids=[c[0] for c in NEGATIVE]
)
def test_rule_does_not_fire(rule_id, items, usage, flows):
    assert items_for(rule_id, items, usage, flows) == []


def test_public_ipv4_counts_each_address():
    out = items_for(
        "aws.public_ipv4",
        [
            res("aws_lb.l", {"subnets": ["s1", "s2", "s3"]}),
            res("aws_instance.a", {"associate_public_ip_address": True}),
            res("aws_nat_gateway.n"),
        ],
    )
    assert {i.address: i.quantity for i in out} == {
        "aws_lb.l": Decimal("2190.0"),
        "aws_instance.a": Decimal("730.0"),
        "aws_nat_gateway.n": Decimal("730.0"),
    }


def test_cross_az_transfer_fires_only_when_zones_differ():
    items = [
        res("aws_instance.a", zone="us-east-1a"),
        res("aws_instance.b", zone="us-east-1a"),
        res("aws_db_instance.d", zone="us-east-1b"),
    ]
    flows = [
        Flow(source="aws_instance.a", target="aws_instance.b", bytes_per_month=GIB),
        Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB),
    ]
    out = items_for("aws.cross_az_transfer", items, flows=flows)
    assert [(i.flow.target if i.flow else None) for i in out] == ["aws_db_instance.d"]
    assert out[0].address == "aws_instance.a"
    assert out[0].input_sources == {"flow.bytes_per_month": Source.USAGE}


def test_cross_az_transfer_unknown_zone_is_unpriced_with_reason():
    items = [res("aws_instance.a"), res("aws_db_instance.d", zone="us-east-1b")]
    flows = [Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB)]
    (item,) = items_for("aws.cross_az_transfer", items, flows=flows)
    assert not item.priced
    assert item.reason == "unknown_input: zone not set"


def test_cross_az_both_zones_unknown_merges_reasons():
    items = [res("aws_instance.a"), res("aws_db_instance.d")]
    flows = [Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB)]
    (item,) = items_for("aws.cross_az_transfer", items, flows=flows)
    assert item.reason == "unknown_input: zone not set"


def test_eks_extended_support_only_past_standard_version():
    out = items_for(
        "aws.eks_extended_support",
        [
            res("aws_eks_cluster.old", {"version": "1.25"}),
            res("aws_eks_cluster.new", {"version": "1.32"}),
        ],
    )
    assert [i.address for i in out] == ["aws_eks_cluster.old"]


def test_missing_usage_is_unpriced_not_dropped():
    (item,) = items_for("aws.cloudwatch_logs", [res("aws_lambda_function.f")])
    assert not item.priced
    assert item.reason == (
        "unknown_input: usage figure log_bytes_per_month is not set for aws_lambda_function.f"
    )


def test_rule_with_failing_condition_is_unpriced():
    (item,) = items_for("aws.eks_extended_support", [res("aws_eks_cluster.k")])
    assert item.reason is not None
    assert item.reason.startswith("expression_failed")


def test_rule_with_unknown_attribute_is_unpriced():
    (item,) = items_for(
        "azure.public_ip",
        [res("azurerm_public_ip.p", {"sku": AttrValue.unknown("var.sku has no value")})],
    )
    assert item.reason == "unknown_input: var.sku has no value"
    assert item.input_sources == {"sku": Source.UNKNOWN}


def test_flows_touching_excluded_resources_skipped():
    items = [res("aws_instance.a", zone="a"), res("aws_db_instance.d", zone="b")]
    flows = [Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB)]
    catalog = make_catalog(
        hidden=[hidden_rule({"id": "aws.cross_az_transfer", **RULES["aws.cross_az_transfer"]})]
    )
    out = hidden_line_items(
        SimpleGraph(items), {}, flows, catalog, prices(), excluded=frozenset({"aws_db_instance.d"})
    )
    assert out == []


def test_flow_with_no_resource_ends_skipped():
    flows = [Flow(source="internet", target="elsewhere", bytes_per_month=GIB)]
    assert items_for("aws.internet_egress", [], flows=flows) == []


def test_flow_into_stack_from_outside_uses_target():
    items = [res("aws_lb.l", zone="a")]
    flows = [Flow(source="internet", target="aws_lb.l", bytes_per_month=GIB)]
    rule = {**RULES["aws.internet_egress"], "when": "flow.source_type == null"}
    catalog = make_catalog(hidden=[hidden_rule({"id": "aws.internet_egress", **rule})])
    (item,) = hidden_line_items(SimpleGraph(items), {}, flows, catalog, prices())
    assert item.address == "aws_lb.l"
    assert item.quantity == Decimal("1.0")


def test_excluded_resources_get_no_resource_rules():
    catalog = make_catalog(
        hidden=[hidden_rule({"id": "aws.secrets_manager", **RULES["aws.secrets_manager"]})]
    )
    out = hidden_line_items(
        SimpleGraph([res("aws_secretsmanager_secret.s")]),
        {},
        [],
        catalog,
        prices(),
        excluded=frozenset({"aws_secretsmanager_secret.s"}),
    )
    assert out == []


def test_engine_adds_hidden_items_without_changing_states():
    catalog = make_catalog(
        free=["aws_eip"],
        hidden=[hidden_rule({"id": "aws.public_ipv4", **RULES["aws.public_ipv4"]})],
    )
    est = EstimateEngine(catalog, prices()).estimate(
        SimpleGraph([res("aws_eip.a")]), {}, PricingAdjustments()
    )
    assert est.resource_states == {"aws_eip.a": ResourceState.FREE}
    (item,) = est.line_items
    assert item.category == "hidden"
    assert est.totals.by_category == {"hidden": Decimal("7.300")}
    assert est.totals.by_service == {"Hidden": Decimal("7.300")}


def test_derived_nodes_carried_by_parent_get_no_resource_rules():
    catalog = make_catalog(
        hidden=[hidden_rule({"id": "aws.public_ipv4", **RULES["aws.public_ipv4"]})],
        expansions=[
            {
                "id": "aws.lb_nodes",
                "type": "aws_lb",
                "when": "true",
                "derived_type": "aws_lb",
                "name_suffix": "node",
                "placement": "per_subnet_zone",
            }
        ],
    )
    items = [
        res("aws_lb.l", {"subnets": ["a", "b"]}),
        res('aws_lb.l#node["us-east-1a"]', {"subnets": ["a", "b"]}, derived_from="aws_lb.l"),
    ]
    out = hidden_line_items(SimpleGraph(items), {}, [], catalog, prices())
    assert [i.address for i in out] == ["aws_lb.l"]


def _cross_az_with_unless(unless: str):
    rule = {"id": "aws.cross_az_transfer", **RULES["aws.cross_az_transfer"], "unless": unless}
    return make_catalog(hidden=[hidden_rule(rule)])


def test_unless_rules_a_flow_out_before_its_zones_are_read():
    catalog = _cross_az_with_unless("flow.target_type in ['aws_s3_bucket']")
    items = [res("aws_instance.a"), res("aws_s3_bucket.b"), res("aws_db_instance.d")]
    flows = [
        Flow(source="aws_instance.a", target="aws_s3_bucket.b", bytes_per_month=GIB),
        Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB),
    ]
    out = hidden_line_items(SimpleGraph(items), {}, flows, catalog, prices())
    # The bucket has no zone, yet nothing is reported for it; the database flow still is.
    assert [(i.flow.target if i.flow else None, i.priced) for i in out] == [
        ("aws_db_instance.d", False)
    ]


def test_unknown_unless_leaves_the_decision_to_when():
    catalog = _cross_az_with_unless("flow.source_attrs.kind == 'x'")
    items = [res("aws_instance.a", zone="us-east-1a"), res("aws_instance.b", zone="us-east-1b")]
    flows = [Flow(source="aws_instance.a", target="aws_instance.b", bytes_per_month=GIB)]
    (item,) = hidden_line_items(SimpleGraph(items), {}, flows, catalog, prices())
    assert item.priced


def test_builtin_cross_az_skips_regional_services_and_load_balancers():
    from stackweight.catalog.loader import Catalog

    catalog = Catalog.load_builtin()
    items = [
        res("aws_instance.a", zone="us-east-1a"),
        res("aws_instance.b", zone="us-east-1b"),
        res("aws_s3_bucket.s"),
        res("aws_sqs_queue.q"),
        res("aws_cloudwatch_log_group.l"),
        res("aws_lb.edge", {"load_balancer_type": "application"}),
    ]
    flows = [
        Flow(source="aws_instance.a", target=t, bytes_per_month=GIB)
        for t in ("aws_s3_bucket.s", "aws_sqs_queue.q", "aws_cloudwatch_log_group.l")
    ]
    flows += [
        Flow(source="aws_lb.edge", target="aws_instance.a", bytes_per_month=GIB),
        Flow(source="aws_instance.a", target="aws_instance.b", bytes_per_month=GIB),
    ]
    out = hidden_line_items(SimpleGraph(items), {}, flows, catalog, MemoryPrices())
    cross = [i for i in out if i.rule_id == "aws.cross_az_transfer"]
    assert [(i.flow.source, i.flow.target) for i in cross if i.flow] == [
        ("aws_instance.a", "aws_instance.b")
    ]


@pytest.mark.parametrize(
    "service",
    [
        "aws_kinesis_stream",
        "aws_kinesis_firehose_delivery_stream",
        "aws_sfn_state_machine",
        "aws_apigatewayv2_api",
        "aws_secretsmanager_secret",
        "aws_ecr_repository",
        "aws_dsql_cluster",
        "aws_cognito_user_pool",
        "aws_vpc_endpoint",
    ],
)
def test_builtin_cross_az_skips_every_service_of_a_whole_region(service):
    """A service without zones has no end in another zone, and data to an endpoint is free."""
    from stackweight.catalog.loader import Catalog

    items = [
        res("aws_instance.a", zone="us-east-1a"),
        res("aws_instance.b", zone="us-east-1b"),
        res(f"{service}.s"),
    ]
    flows = [
        Flow(source="aws_instance.a", target=f"{service}.s", bytes_per_month=GIB),
        Flow(source=f"{service}.s", target="aws_instance.b", bytes_per_month=GIB),
    ]
    out = hidden_line_items(SimpleGraph(items), {}, flows, Catalog.load_builtin(), MemoryPrices())
    assert [i for i in out if i.rule_id == "aws.cross_az_transfer"] == []


@pytest.mark.parametrize(
    ("kind", "spreads", "share"),
    [("network", True, 0.5), ("network", None, None), ("application", None, None)],
)
def test_builtin_cross_az_charges_a_network_load_balancer_that_spreads(kind, spreads, share):
    """https://aws.amazon.com/blogs/networking-and-content-delivery/exploring-data-transfer-costs-for-aws-network-load-balancers/"""
    from stackweight.catalog.loader import Catalog

    zones = ["us-east-1a", "us-east-1b"]
    balancer = {"load_balancer_type": kind}
    if spreads is not None:
        balancer["enable_cross_zone_load_balancing"] = spreads
    items = [
        res("aws_lb.edge", balancer),
        res("aws_instance.a", zone=zones[0]),
        res("aws_instance.b", zone=zones[1]),
    ]
    flows = [
        Flow(source="aws_lb.edge", target="aws_instance.a", bytes_per_month=GIB),
        Flow(source="aws_instance.a", target="aws_lb.edge", bytes_per_month=GIB),
    ]
    out = hidden_line_items(SimpleGraph(items), {}, flows, Catalog.load_builtin(), MemoryPrices())
    cross = [i for i in out if i.rule_id == "aws.cross_az_transfer"]
    assert [i.quantity for i in cross] == ([] if share is None else [2 * share] * 2)


@pytest.mark.parametrize(
    ("network", "other", "charged"),
    [
        ([{"subnet_ids": ["a"]}], "aws_db_instance.other", True),
        ([{"subnet_ids": ["a"]}], "aws_instance.other", False),
        (None, "aws_db_instance.other", False),
    ],
)
def test_builtin_cross_az_charges_a_function_in_a_network_for_its_database(network, other, charged):
    """https://aws.amazon.com/lambda/pricing/: VPC traffic is charged as on the EC2 page."""
    from stackweight.catalog.loader import Catalog

    attrs = {"vpc_config": network} if network else {}
    items = [
        res("aws_lambda_function.f", attrs, zone="us-east-1a"),
        res(other, zone="us-east-1b"),
    ]
    flows = [Flow(source=other, target="aws_lambda_function.f", bytes_per_month=GIB)]
    out = hidden_line_items(SimpleGraph(items), {}, flows, Catalog.load_builtin(), MemoryPrices())
    assert any(i.rule_id == "aws.cross_az_transfer" for i in out) is charged


def test_a_gateway_charges_at_the_price_of_its_own_region():
    """Data from Ireland through a gateway in Virginia is processed at Virginia's price."""
    from stackweight.catalog.loader import Catalog

    prices = MemoryPrices()
    for region, usd in (("us-east-1", "0.045"), ("eu-west-1", "0.048")):
        prices.add(
            f"NAT-{region}",
            usd,
            service="AmazonEC2",
            region=region,
            unit="GB",
            productFamily="NAT Gateway",
            operation="NatGateway",
            usagetype="NatGateway-Bytes",
        )
    items = [
        resource("aws_instance.far", region="eu-west-1"),
        res("aws_instance.near", zone="us-east-1a"),
        res("aws_nat_gateway.n", zone="us-east-1a"),
    ]
    flow = Flow(
        source="aws_instance.far",
        target="aws_instance.near",
        via="aws_nat_gateway.n",
        bytes_per_month=GIB,
    )
    out = hidden_line_items(SimpleGraph(items), {}, [flow], Catalog.load_builtin(), prices)
    (line,) = [i for i in out if i.rule_id == "aws.nat_data_processing"]
    assert str(line.monthly_usd) == "0.045"


def test_cross_az_transfer_charges_the_expected_share_when_the_provider_picks_the_zone():
    items = [
        res("aws_instance.a", zone="us-east-1a"),
        res("aws_instance.b", zone="us-east-1b"),
        res("aws_db_instance.d", zone=["us-east-1a", "us-east-1b"]),
        res("aws_elasticache_cluster.c"),
    ]
    flows = [
        Flow(source="aws_instance.a", target="aws_db_instance.d", bytes_per_month=GIB),
        Flow(source="aws_instance.b", target="aws_elasticache_cluster.c", bytes_per_month=GIB),
    ]
    out = items_for("aws.cross_az_transfer", items, flows=flows)
    # Half the time the database or cache sits in the other zone: 2 x 1 GiB x 0.5 each.
    assert [i.quantity for i in out] == [Decimal("1.0"), Decimal("1.0")]
    assert all(i.input_sources["zone"] is Source.ASSUMED for i in out)
