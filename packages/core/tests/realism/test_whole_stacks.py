"""Whole stacks with a month of varying load, worked out by hand line by line.

Each stack lists every charge it should have with its arithmetic, from prices on the provider's
pages. The estimate must have exactly these charges: a missing line, an extra one or half a cent
of difference fails. The load of each stack is written out as days and months (busy hours,
weekends, growth), because that is what moves a bill across tiers and free allowances.

The prices are those of the pages named above each stack, read on 24 and 25 December 2026, and are
written here as numbers on purpose: nothing in a bill comes from the code under test.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final

import pytest
from support.realism import estimate

from stackweight.estimate.derived import UsageContext
from stackweight.estimate.model import Flow

GIB: Final = 1024**3
HOURS: Final = 730
MILLION: Final = 1_000_000
AWS_FREE: Final = ("adjustment.aws", "adjustment:free_allowance")
AZURE_FREE: Final = ("adjustment.azure", "adjustment:free_allowance")
GCP_FREE: Final = ("adjustment.gcp", "adjustment:free_allowance")


def usd(price: str) -> Decimal:
    """Return a price as written on a page."""
    return Decimal(price)


@dataclass(frozen=True)
class Stack:
    """A stack, its usage and the bill worked out by hand.

    Attributes:
        name: The test id.
        resources: Attributes by address.
        usage: Usage figures by address.
        bill: Dollars by address and component id, as arithmetic on published prices.
        flows: Data moving between resources or to the internet.
        context: The month of the stack's life and the shape of its day.
        settings: Pricing settings, such as free allowances off.
    """

    name: str
    resources: dict[str, dict[str, Any]]
    usage: dict[str, dict[str, float]]
    bill: dict[tuple[str, str], Decimal]
    flows: Sequence[Flow] = ()
    context: UsageContext = field(default_factory=UsageContext)
    settings: dict[str, Any] = field(default_factory=dict)


# --- AWS: a shop with an evening peak -------------------------------------------------------
# https://aws.amazon.com/ec2/pricing/on-demand/, /ebs/pricing/, /elasticloadbalancing/pricing/,
# /rds/postgresql/pricing/, /vpc/pricing/

# Requests per hour against the day's average: quiet nights, a peak from 17:00 to 21:00.
EVENING_PEAK: Final = (*(0.2,) * 7, *(0.8,) * 10, *(3.0,) * 4, *(1.0,) * 2, 0.6)
# 21 weekdays with 6 million requests and 9 weekend days with 9 million, 60 KB each.
SHOP_REQUESTS: Final = 21 * 6 * MILLION + 9 * 9 * MILLION
SHOP_BYTES_OUT: Final = SHOP_REQUESTS * 60_000


def _shop_capacity_units() -> Decimal:
    """Return the LCU-hours: every hour of the day is billed on its largest dimension."""
    day = [Decimal(str(m)) for m in EVENING_PEAK]
    total = Decimal(0)
    for multiplier in day:
        share = multiplier / sum(day)
        requests = SHOP_REQUESTS * share / (Decimal(HOURS) / 24)  # in this hour, each day
        by_connections = requests / 3600 / 10 / 25  # one new connection for ten requests
        by_bytes = requests * 60_000 / GIB
        total += max(by_connections, by_bytes) * Decimal(HOURS) / 24
    return total


def shop() -> Stack:
    """Two web servers, a load balancer, a standby database and a NAT gateway."""
    server = {
        "instance_type": "m5.large",
        "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
    }
    gib_out = Decimal(SHOP_BYTES_OUT) / GIB
    out_beyond_10_tb = gib_out - 10240
    assert out_beyond_10_tb > 0  # the month crosses the first transfer tier
    daily_change = Decimal(60) * 12 / 365  # GiB a day out of 60 in the month
    return Stack(
        name="aws-shop-evening-peak",
        resources={
            "aws_instance.web1": server,
            "aws_instance.web2": server,
            "aws_lb.main": {"load_balancer_type": "application", "internal": True},
            "aws_db_instance.main": {
                "engine": "postgres",
                "engine_version": "16.4",
                "instance_class": "db.m5.large",
                "allocated_storage": 100,
                "storage_type": "gp3",
                "multi_az": True,
                "backup_retention_period": 7,
            },
            "aws_nat_gateway.a": {},
            "aws_eip.nat": {},
        },
        usage={
            "aws_lb.main": {
                "requests_per_month": SHOP_REQUESTS,
                "active_connections": 0,
                "bytes_processed_per_month": SHOP_BYTES_OUT,
            },
            "aws_nat_gateway.a": {"other_bytes_processed_per_month": 300 * GIB},
            "aws_db_instance.main": {"changed_bytes_per_month": 60 * GIB},
        },
        flows=[Flow(source="aws_lb.main", target="internet", bytes_per_month=SHOP_BYTES_OUT)],
        context=UsageContext(time_profile=EVENING_PEAK),
        bill={
            ("aws_instance.web1", "instance_hours"): HOURS * usd("0.096"),
            ("aws_instance.web1", "root_volume_storage"): 30 * usd("0.08"),
            ("aws_instance.web2", "instance_hours"): HOURS * usd("0.096"),
            ("aws_instance.web2", "root_volume_storage"): 30 * usd("0.08"),
            ("aws_lb.main", "application_hours"): HOURS * usd("0.0225"),
            ("aws_lb.main", "application_lcu"): _shop_capacity_units() * usd("0.008"),
            ("aws_lb.main", "data_out"): 10240 * usd("0.09") + out_beyond_10_tb * usd("0.085"),
            # The free 100 GB are the month's first, so the tiers start after them and what they
            # save is the last tier the month reaches.
            AWS_FREE: -100 * usd("0.085"),
            ("aws_db_instance.main", "instance_hours"): HOURS * usd("0.356"),
            ("aws_db_instance.main", "storage"): 100 * usd("0.23"),
            # A full copy and 7 days of changes; 100 GB of it is free, as much as is provisioned.
            ("aws_db_instance.main", "backup_storage"): 7 * daily_change * usd("0.095"),
            ("aws_nat_gateway.a", "hours"): HOURS * usd("0.045"),
            ("aws_nat_gateway.a", "other_data_processed"): 300 * usd("0.045"),
            ("aws_eip.nat", "address_hours"): HOURS * usd("0.005"),
        },
    )


# --- AWS: a serverless API that grows from month to month -----------------------------------
# https://aws.amazon.com/lambda/pricing/, /api-gateway/pricing/, /dynamodb/pricing/on-demand/,
# /sqs/pricing/, /cloudwatch/pricing/


def _api(name: str, requests: int, stored_gib: int, bill: dict[tuple[str, str], Decimal]) -> Stack:
    return Stack(
        name=name,
        resources={
            "aws_apigatewayv2_api.api": {"protocol_type": "HTTP"},
            "aws_lambda_function.api": {"memory_size": 512, "architectures": ["arm64"]},
            "aws_dynamodb_table.items": {"billing_mode": "PAY_PER_REQUEST"},
            "aws_sqs_queue.jobs": {},
            "aws_cloudwatch_log_group.api": {"retention_in_days": 30},
        },
        usage={
            "aws_apigatewayv2_api.api": {"requests_per_month": requests},
            "aws_lambda_function.api": {
                "invocations_per_month": requests,
                "avg_duration_ms": 80,
                "log_bytes_ingested_per_month": 0,
            },
            "aws_dynamodb_table.items": {
                "read_request_units_per_month": 2 * requests,
                "write_request_units_per_month": requests // 2,
                "stored_bytes": stored_gib * GIB,
            },
            "aws_sqs_queue.jobs": {"requests_per_month": 3 * (requests // 10)},
            "aws_cloudwatch_log_group.api": {
                "log_bytes_ingested_per_month": requests * 2048,
                "log_stored_bytes": 0,
            },
        },
        bill=bill,
    )


def api_unused() -> Stack:
    """Nothing is called: a serverless API costs nothing."""
    return _api("aws-serverless-api-unused", 0, 0, {})


def api_first_month() -> Stack:
    """20 weekdays of 100,000 requests: every free allowance covers it but the API's."""
    requests = 20 * 100_000
    million = usd("1.00")
    reads, writes = usd("0.125"), usd("0.625")
    gib_seconds = Decimal(requests) * usd("0.08") / 2
    assert gib_seconds < 400_000
    log_gib = Decimal(requests) * 2048 / GIB
    assert log_gib < 5
    return _api(
        "aws-serverless-api-first-month",
        requests,
        10,
        {
            ("aws_apigatewayv2_api.api", "http_requests"): 2 * million,
            ("aws_lambda_function.api", "requests"): 2 * usd("0.20"),
            ("aws_lambda_function.api", "duration_arm"): gib_seconds * usd("0.0000133334"),
            ("aws_dynamodb_table.items", "read_requests"): 4 * reads,
            ("aws_dynamodb_table.items", "write_requests"): 1 * writes,
            ("aws_dynamodb_table.items", "storage"): 10 * usd("0.25"),
            ("aws_sqs_queue.jobs", "requests"): usd("0.6") * usd("0.40"),
            ("aws_cloudwatch_log_group.api", "ingestion"): log_gib * usd("0.50"),
            AWS_FREE: -(
                1 * usd("0.20")
                + gib_seconds * usd("0.0000133334")
                + 10 * usd("0.25")
                + usd("0.6") * usd("0.40")
                + log_gib * usd("0.50")
            ),
        },
    )


def api_after_growth() -> Stack:
    """The same API a year on: 500 million requests, past the API's first volume tier."""
    requests = 500 * MILLION
    gib_seconds = Decimal(requests) * usd("0.08") / 2
    log_gib = Decimal(requests) * 2048 / GIB
    return _api(
        "aws-serverless-api-after-growth",
        requests,
        400,
        {
            ("aws_apigatewayv2_api.api", "http_requests"): 300 * usd("1.00") + 200 * usd("0.90"),
            ("aws_lambda_function.api", "requests"): 500 * usd("0.20"),
            ("aws_lambda_function.api", "duration_arm"): gib_seconds * usd("0.0000133334"),
            ("aws_dynamodb_table.items", "read_requests"): 1000 * usd("0.125"),
            ("aws_dynamodb_table.items", "write_requests"): 250 * usd("0.625"),
            ("aws_dynamodb_table.items", "storage"): 400 * usd("0.25"),
            ("aws_sqs_queue.jobs", "requests"): 150 * usd("0.40"),
            ("aws_cloudwatch_log_group.api", "ingestion"): log_gib * usd("0.50"),
            AWS_FREE: -(
                1 * usd("0.20")
                + 400_000 * usd("0.0000133334")
                + 25 * usd("0.25")
                + 1 * usd("0.40")
                + 5 * usd("0.50")
            ),
        },
    )


# --- AWS: a container platform -------------------------------------------------------------
# https://aws.amazon.com/eks/pricing/, /ec2/pricing/on-demand/, /ebs/pricing/, /s3/pricing/,
# /ecr/pricing/, /efs/pricing/


def container_platform() -> Stack:
    """A cluster with three machines, an object store past 50 TB and shared files."""
    objects_gib = 60 * 1024
    out_gib = 2 * 1024
    return Stack(
        name="aws-container-platform",
        resources={
            "aws_eks_cluster.main": {"version": "1.36"},
            "aws_eks_node_group.main": {
                "instance_types": ["m6i.xlarge"],
                "scaling_config": [{"desired_size": 3, "min_size": 3, "max_size": 6}],
                "disk_size": 50,
            },
            "aws_s3_bucket.media": {},
            "aws_ecr_repository.app": {},
            "aws_efs_file_system.shared": {},
        },
        usage={
            "aws_s3_bucket.media": {
                "stored_bytes": objects_gib * GIB,
                "put_requests_per_month": 30 * MILLION,
                "get_requests_per_month": 900 * MILLION,
            },
            "aws_ecr_repository.app": {"stored_bytes": 40 * GIB},
            "aws_efs_file_system.shared": {"stored_bytes": 200 * GIB},
        },
        flows=[
            Flow(source="aws_s3_bucket.media", target="internet", bytes_per_month=out_gib * GIB)
        ],
        bill={
            ("aws_eks_cluster.main", "cluster_hours"): HOURS * usd("0.10"),
            ("aws_eks_node_group.main", "instance_hours"): 3 * HOURS * usd("0.192"),
            ("aws_eks_node_group.main", "node_volumes"): 3 * 50 * usd("0.08"),
            ("aws_s3_bucket.media", "standard_storage"): 51200 * usd("0.023")
            + (objects_gib - 51200) * usd("0.022"),
            ("aws_s3_bucket.media", "put_requests"): 30_000 * usd("0.005"),
            ("aws_s3_bucket.media", "get_requests"): 900_000 * usd("0.0004"),
            ("aws_s3_bucket.media", "data_out"): out_gib * usd("0.09"),
            AWS_FREE: -100 * usd("0.09"),
            ("aws_ecr_repository.app", "storage"): 40 * usd("0.10"),
            ("aws_efs_file_system.shared", "standard_storage"): 200 * usd("0.30"),
        },
    )


# --- Azure: two machines and a database ----------------------------------------------------
# https://azure.microsoft.com/pricing/details/virtual-machines/linux/, /managed-disks/,
# /ip-addresses/, /postgresql/flexible-server/, /bandwidth/


def azure_business_app() -> Stack:
    """An application used on weekdays, with a database and reports sent out."""
    out_gib = 21 * 40  # 40 GiB on each weekday, nothing at weekends
    machine = {
        "size": "Standard_D2s_v5",
        "os_disk": [{"storage_account_type": "Premium_LRS", "disk_size_gb": 128}],
    }
    return Stack(
        name="azure-business-app",
        resources={
            "azurerm_linux_virtual_machine.app1": machine,
            "azurerm_linux_virtual_machine.app2": machine,
            "azurerm_public_ip.app": {"sku": "Standard", "allocation_method": "Static"},
            "azurerm_postgresql_flexible_server.db": {
                "sku_name": "GP_Standard_D2s_v3",
                "storage_mb": 131072,
                "version": "16",
            },
        },
        usage={},
        flows=[
            Flow(
                source="azurerm_linux_virtual_machine.app1",
                target="internet",
                bytes_per_month=out_gib * GIB,
            )
        ],
        bill={
            ("azurerm_linux_virtual_machine.app1", "vm_hours"): HOURS * usd("0.096"),
            ("azurerm_linux_virtual_machine.app1", "os_disk_months"): usd("19.71"),
            ("azurerm_linux_virtual_machine.app1", "internet_egress"): out_gib * usd("0.087"),
            ("azurerm_linux_virtual_machine.app2", "vm_hours"): HOURS * usd("0.096"),
            ("azurerm_linux_virtual_machine.app2", "os_disk_months"): usd("19.71"),
            AZURE_FREE: -100 * usd("0.087"),
            ("azurerm_public_ip.app", "address_hours"): HOURS * usd("0.005"),
            ("azurerm_postgresql_flexible_server.db", "vcore_hours"): HOURS * usd("0.171"),
            ("azurerm_postgresql_flexible_server.db", "storage"): 128 * usd("0.115"),
        },
    )


# --- Azure: a serverless intake with a campaign week ---------------------------------------
# https://azure.microsoft.com/pricing/details/functions/, /storage/blobs/, /cosmos-db/,
# /frontdoor/


def azure_campaign() -> Stack:
    """23 quiet days of 50,000 events and a week of 2 million a day."""
    events = 23 * 50_000 + 7 * 2 * MILLION
    gib_seconds = Decimal(events) * usd("0.2") / 4  # 200 ms at 256 MiB
    blobs_gib = 500
    return Stack(
        name="azure-campaign-week",
        resources={
            "azurerm_linux_function_app.intake": {},
            "azurerm_cosmosdb_account.main": {
                "offer_type": "Standard",
                "free_tier_enabled": True,
                "geo_location": [{"location": "East US"}],
            },
            "azurerm_cosmosdb_sql_container.events": {
                "account_name": {"ref": "azurerm_cosmosdb_account.main"},
                "throughput": 4000,
            },
            "azurerm_storage_account.files": {
                "account_tier": "Standard",
                "account_replication_type": "LRS",
                "access_tier": "Hot",
            },
        },
        usage={
            "azurerm_linux_function_app.intake": {
                "executions_per_month": events,
                "avg_duration_ms": 200,
                "memory_gib": 0.25,
            },
            "azurerm_cosmosdb_account.main": {"stored_bytes": 60 * GIB},
            "azurerm_storage_account.files": {
                "stored_bytes": blobs_gib * GIB,
                "write_operations_per_month": events,
                "read_operations_per_month": 2 * events,
            },
        },
        bill={
            ("azurerm_linux_function_app.intake", "executions"): Decimal(events)
            / MILLION
            * usd("0.20"),
            ("azurerm_linux_function_app.intake", "execution_time"): gib_seconds * usd("0.000016"),
            ("azurerm_cosmosdb_sql_container.events", "provisioned_throughput"): 40
            * HOURS
            * usd("0.008"),
            ("azurerm_cosmosdb_account.main", "storage"): 60 * usd("0.25"),
            AZURE_FREE: -(
                1 * usd("0.20")
                + 400_000 * usd("0.000016")
                + 10 * HOURS * usd("0.008")
                + 25 * usd("0.25")
            ),
            ("azurerm_storage_account.files", "blob_capacity"): blobs_gib * usd("0.0208"),
            ("azurerm_storage_account.files", "write_operations"): Decimal(events)
            / 10_000
            * usd("0.05"),
            ("azurerm_storage_account.files", "read_operations"): Decimal(2 * events)
            / 10_000
            * usd("0.004"),
        },
    )


# --- Google Cloud: machines that run all month ----------------------------------------------
# https://cloud.google.com/compute/vm-instance-pricing, /compute/disks-image-pricing,
# /sql/pricing, /load-balancing/pricing, /nat/pricing


def gcp_web_app() -> Stack:
    """Two N1 machines behind a load balancer, a database and a NAT gateway."""
    machine = {
        "machine_type": "n1-standard-4",
        "boot_disk": [{"initialize_params": [{"size": 50, "type": "pd-balanced"}]}],
    }
    inbound_gib = 800
    vcpu = 4 * HOURS * usd("0.031611")
    memory = 15 * HOURS * usd("0.004237")
    return Stack(
        name="gcp-web-app",
        resources={
            "google_compute_instance.web1": machine,
            "google_compute_instance.web2": machine,
            "google_compute_global_forwarding_rule.https": {"load_balancing_scheme": "EXTERNAL"},
            "google_sql_database_instance.db": {
                "database_version": "POSTGRES_16",
                "settings": [
                    {
                        "edition": "ENTERPRISE",
                        "tier": "db-custom-2-7680",
                        "disk_size": 100,
                        "disk_type": "PD_SSD",
                    }
                ],
            },
            "google_compute_router_nat.out": {},
        },
        usage={
            "google_compute_global_forwarding_rule.https": {
                "bytes_processed_per_month": inbound_gib * GIB
            },
            # Both machines have no address of their own, so the gateway serves both.
            "google_compute_router_nat.out": {"bytes_processed_per_month": 50 * GIB},
            "google_sql_database_instance.db": {"backup_bytes": 120 * GIB},
        },
        bill={
            ("google_compute_instance.web1", "vcpu_hours"): vcpu,
            ("google_compute_instance.web1", "memory_hours"): memory,
            ("google_compute_instance.web1", "boot_disk_capacity"): 50 * usd("0.10"),
            ("google_compute_instance.web2", "vcpu_hours"): vcpu,
            ("google_compute_instance.web2", "memory_hours"): memory,
            ("google_compute_instance.web2", "boot_disk_capacity"): 50 * usd("0.10"),
            ("adjustment.gcp", "adjustment:automatic_discount"): -(vcpu + memory) * 2 * usd("0.30"),
            ("google_compute_global_forwarding_rule.https", "rule_hours"): HOURS * usd("0.025"),
            ("google_compute_global_forwarding_rule.https", "data_processed"): inbound_gib
            * usd("0.008"),
            ("google_sql_database_instance.db", "vcpu_hours"): 2 * HOURS * usd("0.0413"),
            ("google_sql_database_instance.db", "memory_hours"): usd("7.5") * HOURS * usd("0.007"),
            ("google_sql_database_instance.db", "storage"): 100 * usd("0.17"),
            ("google_sql_database_instance.db", "backups"): 120 * usd("0.08"),
            ("google_compute_router_nat.out", "gateway_uptime"): 2 * HOURS * usd("0.0014"),
            ("google_compute_router_nat.out", "data_processed"): 50 * usd("0.045"),
            ("google_compute_router_nat.out", "address_hours"): HOURS * usd("0.005"),
        },
    )


# --- Google Cloud: a serverless pipeline ---------------------------------------------------
# https://cloud.google.com/run/pricing, /storage/pricing, /pubsub/pricing, /secret-manager/pricing


def gcp_pipeline() -> Stack:
    """A service that is busy at night, a topic, a bucket and its secrets."""
    requests = 30 * 400_000
    seconds = 30 * 5 * 3600 * 4  # four instances for five hours each night
    return Stack(
        name="gcp-nightly-pipeline",
        resources={
            "google_cloud_run_v2_service.worker": {
                "template": [
                    {
                        "containers": [
                            {
                                "resources": [
                                    {"cpu_idle": True, "limits": {"cpu": "1", "memory": "512Mi"}}
                                ]
                            }
                        ]
                    }
                ]
            },
            "google_storage_bucket.data": {"location": "US-CENTRAL1", "storage_class": "STANDARD"},
            "google_secret_manager_secret.key": {},
        },
        usage={
            "google_cloud_run_v2_service.worker": {
                "requests_per_month": requests,
                "instance_seconds_per_month": seconds,
                "log_bytes_ingested_per_month": 60 * GIB,
            },
            "google_storage_bucket.data": {
                "stored_bytes": 2048 * GIB,
                "class_a_operations_per_month": 5 * MILLION,
                "class_b_operations_per_month": 50 * MILLION,
            },
            "google_secret_manager_secret.key": {"access_operations_per_month": 50_000},
        },
        bill={
            ("google_cloud_run_v2_service.worker", "requests"): 12 * usd("0.40"),
            ("google_cloud_run_v2_service.worker", "vcpu_seconds"): seconds * usd("0.000024"),
            ("google_cloud_run_v2_service.worker", "memory_seconds"): Decimal(seconds)
            / 2
            * usd("0.0000025"),
            ("google_cloud_run_v2_service.worker", "log_ingestion"): 60 * usd("0.50"),
            ("google_storage_bucket.data", "storage"): 2048 * usd("0.020"),
            ("google_storage_bucket.data", "class_a_operations"): 5000 * usd("0.005"),
            ("google_storage_bucket.data", "class_b_operations"): 50_000 * usd("0.0004"),
            ("google_secret_manager_secret.key", "active_versions"): usd("0.06"),
            ("google_secret_manager_secret.key", "access_operations"): 5 * usd("0.03"),
            GCP_FREE: -(
                2 * usd("0.40")
                + 180_000 * usd("0.000024")
                + 360_000 * usd("0.0000025")
                + 50 * usd("0.50")
                + 1 * usd("0.03")
                + 1 * usd("0.06")
            ),
        },
    )


# --- Two clouds: a base on AWS with a stage on Azure ----------------------------------------


def two_clouds() -> Stack:
    """Each cloud keeps its own free allowance and its own tiers."""
    return Stack(
        name="aws-base-azure-stage",
        resources={
            "aws_instance.base": {
                "instance_type": "m5.large",
                "root_block_device": [{"volume_type": "gp3", "volume_size": 20}],
            },
            "azurerm_linux_virtual_machine.stage": {
                "size": "Standard_D2s_v5",
                "os_disk": [{"storage_account_type": "Premium_LRS", "disk_size_gb": 128}],
            },
        },
        usage={},
        flows=[
            Flow(source="aws_instance.base", target="internet", bytes_per_month=150 * GIB),
            Flow(
                source="azurerm_linux_virtual_machine.stage",
                target="internet",
                bytes_per_month=130 * GIB,
            ),
        ],
        bill={
            ("aws_instance.base", "instance_hours"): HOURS * usd("0.096"),
            ("aws_instance.base", "root_volume_storage"): 20 * usd("0.08"),
            ("aws_instance.base", "data_out"): 150 * usd("0.09"),
            AWS_FREE: -100 * usd("0.09"),
            ("azurerm_linux_virtual_machine.stage", "vm_hours"): HOURS * usd("0.096"),
            ("azurerm_linux_virtual_machine.stage", "os_disk_months"): usd("19.71"),
            ("azurerm_linux_virtual_machine.stage", "internet_egress"): 130 * usd("0.087"),
            AZURE_FREE: -100 * usd("0.087"),
        },
    )


STACKS: Final = [
    shop(),
    api_unused(),
    api_first_month(),
    api_after_growth(),
    container_platform(),
    azure_business_app(),
    azure_campaign(),
    gcp_web_app(),
    gcp_pipeline(),
    two_clouds(),
]


@pytest.mark.parametrize("stack", STACKS, ids=lambda stack: stack.name)
def test_every_charge_is_the_one_worked_out_by_hand(stack: Stack) -> None:
    est = estimate(
        stack.resources,
        stack.usage,
        flows=stack.flows,
        context=stack.context,
        **stack.settings,
    )
    unpriced = [f"{i.address} {i.component_id}: {i.reason}" for i in est.line_items if not i.priced]
    assert not unpriced
    charged: dict[tuple[str, str], Decimal] = {}
    for item in est.line_items:
        if item.monthly_usd:
            key = (item.address, item.component_id)
            charged[key] = charged.get(key, Decimal(0)) + item.monthly_usd
    by_hand = {key: cost for key, cost in stack.bill.items() if cost}
    assert charged.keys() == by_hand.keys()
    half_a_cent = Decimal("0.005")
    apart = {
        k: (charged[k], by_hand[k]) for k in by_hand if abs(charged[k] - by_hand[k]) > half_a_cent
    }
    assert not apart
    assert abs(est.totals.total_usd - sum(by_hand.values())) < Decimal("0.01")
