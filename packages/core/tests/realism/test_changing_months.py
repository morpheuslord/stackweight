"""Months whose load changes, worked out by hand line by line.

A year of a shop with a quiet February and a Black Friday, a launch that fades, machines that
follow office hours, commitments that nights leave idle, allowances several services share,
tiers crossed in the middle of a month, and logs, backups and buckets that grow. The loads are
written out as days here, and the bills as arithmetic on the prices of the providers' pages, read
on 24 and 25 December 2026.
"""

from __future__ import annotations

from calendar import monthrange
from decimal import Decimal
from typing import Final

import pytest
from support.bills import (
    AWS_FREE,
    AZURE_FREE,
    GCP_FREE,
    GIB,
    HOURS,
    MILLION,
    Stack,
    assert_bill,
    usd,
)

from stackweight.estimate.derived import UsageContext
from stackweight.estimate.model import Flow

TIB: Final = 1024
"""GiB in a TiB."""
LINUX: Final = {"operating_system": "Linux"}


def tiered(amount: Decimal | int, *steps: tuple[int | None, str]) -> Decimal:
    """Return the cost of ``amount`` over price steps of ``(size, price)``; None is the rest."""
    left, cost = Decimal(amount), Decimal(0)
    for size, price in steps:
        part = left if size is None else min(left, Decimal(size))
        cost += part * usd(price)
        left -= part
    return cost


def office_average(days: int, weekdays: int, hours: int, busy: int, quiet: int) -> Decimal:
    """Return the average instances of a group that is larger in office hours on weekdays."""
    return quiet + Decimal(weekdays * hours * (busy - quiet)) / (days * 24)


# --- a year of a shop, 2027 -------------------------------------------------------------------
# https://aws.amazon.com/ec2/pricing/on-demand/, /ebs/pricing/, /vpc/pricing/,
# /rds/postgresql/pricing/, /cloudfront/pricing/pay-as-you-go/, /s3/pricing/

# TiB to viewers and average machines, month by month: February is the quietest, Black
# Friday and Christmas are six times a usual month.
SEASON: Final = (
    (8, 2),
    (6, 2),
    (7, 2),
    (7, 2),
    (8, 2),
    (9, 2),
    (8, 2),
    (9, 2),
    (10, 3),
    (14, 3),
    (60, 8),
    (45, 6),
)
BUCKET_START: Final = 2000
BUCKET_GROWTH: Final = 150
"""GiB in the bucket on 1 January, and what each month adds."""


def shop_month(month: int) -> Stack:
    """Month 1 to 12, with its own days, machines, traffic and stored pictures."""
    tib, machines = SEASON[month - 1]
    hours = monthrange(2027, month)[1] * 24
    out_gib, requests = tib * TIB, tib * 12 * MILLION
    pictures = BUCKET_START + (Decimal(month) - Decimal("0.5")) * BUCKET_GROWTH
    # CloudFront: 1 TiB and 10 million requests are free, and the free part is taken off the
    # last tier the month reaches.
    last = usd("0.085") if tib <= 10 else usd("0.080") if tib <= 50 else usd("0.060")
    return Stack(
        name=f"shop-2027-{month:02}",
        resources={
            "aws_autoscaling_group.web": {
                "instance_type": "m5.large",
                "desired_capacity": machines,
                "min_size": 2,
                "root_volume_size": 30,
                "root_volume_type": "gp3",
                **LINUX,
            },
            "aws_nat_gateway.a": {},
            "aws_db_instance.main": {
                "engine": "postgres",
                "engine_version": "16.4",
                "instance_class": "db.m5.large",
                "allocated_storage": 100,
                "storage_type": "gp3",
                "multi_az": True,
                "backup_retention_period": 0,
            },
            "aws_cloudfront_distribution.web": {},
            "aws_s3_bucket.pictures": {},
        },
        usage={
            "aws_cloudfront_distribution.web": {
                "bytes_out_per_month": out_gib * GIB,
                "requests_per_month": requests,
            },
            "aws_s3_bucket.pictures": {
                "stored_bytes": BUCKET_START * GIB,
                "stored_bytes_growth_per_month": BUCKET_GROWTH * GIB,
                "put_requests_per_month": 200_000,
                "get_requests_per_month": 3 * MILLION,
            },
        },
        context=UsageContext(month=month),
        settings={"month_hours": hours},
        bill={
            ("aws_autoscaling_group.web", "instance_hours"): machines * hours * usd("0.096"),
            ("aws_autoscaling_group.web", "root_volumes"): machines * 30 * usd("0.08"),
            ("aws_nat_gateway.a", "hours"): hours * usd("0.045"),
            ("aws_db_instance.main", "instance_hours"): hours * usd("0.356"),
            ("aws_db_instance.main", "storage"): 100 * usd("0.23"),
            ("aws_cloudfront_distribution.web", "data_out"): tiered(
                out_gib, (10 * TIB, "0.085"), (40 * TIB, "0.080"), (None, "0.060")
            ),
            ("aws_cloudfront_distribution.web", "https_requests"): requests * usd("0.000001"),
            AWS_FREE: -(TIB * last + 10 * MILLION * usd("0.000001")),
            ("aws_s3_bucket.pictures", "standard_storage"): pictures * usd("0.023"),
            ("aws_s3_bucket.pictures", "put_requests"): 200 * usd("0.005"),
            ("aws_s3_bucket.pictures", "get_requests"): 3000 * usd("0.0004"),
        },
    )


@pytest.mark.parametrize("month", range(1, 13))
def test_each_month_of_a_year(month: int) -> None:
    assert_bill(shop_month(month))


def test_the_year_adds_up() -> None:
    """The busiest month costs six times the quietest, and the year is not twelve Januaries."""
    months = [assert_bill(shop_month(m)).totals.total_usd for m in range(1, 13)]
    cents = [round(m, 2) for m in months]
    assert cents[1] == min(cents)
    assert cents[10] == max(cents)
    assert (cents[0], cents[1], cents[10]) == (
        Decimal("1214.20"),
        Decimal("976.87"),
        Decimal("6378.46"),
    )
    assert round(sum(months), 2) == Decimal("24352.36")


# --- single months ----------------------------------------------------------------------------


def launch() -> Stack:
    """A launch on day 10: from 1 to 41 million calls a day, half of the jump gone each 3 days."""
    # https://aws.amazon.com/api-gateway/pricing/, /lambda/pricing/, /cloudwatch/pricing/
    jump = [round(40 * MILLION * 0.5 ** ((day - 10) / 3)) for day in range(10, 31)]
    calls = 30 * MILLION + sum(jump)
    assert 200 * MILLION < calls < 300 * MILLION
    gib_s = Decimal(calls) * usd("0.12") / 4  # 120 ms at 256 MB
    logs = Decimal(calls) * 1024 / GIB
    return Stack(
        name="launch-that-fades",
        resources={
            "aws_apigatewayv2_api.api": {"protocol_type": "HTTP"},
            "aws_lambda_function.api": {"memory_size": 256, "architectures": ["x86_64"]},
            "aws_cloudwatch_log_group.api": {"retention_in_days": 365},
        },
        usage={
            "aws_apigatewayv2_api.api": {"requests_per_month": calls},
            "aws_lambda_function.api": {
                "invocations_per_month": calls,
                "avg_duration_ms": 120,
                "log_bytes_ingested_per_month": 0,
            },
            "aws_cloudwatch_log_group.api": {"log_bytes_ingested_per_month": calls * 1024},
        },
        bill={
            ("aws_apigatewayv2_api.api", "http_requests"): calls * usd("0.000001"),
            ("aws_lambda_function.api", "requests"): calls * usd("0.0000002"),
            ("aws_lambda_function.api", "duration_x86"): gib_s * usd("0.0000166667"),
            ("aws_cloudwatch_log_group.api", "ingestion"): logs * usd("0.50"),
            # On average half of the month's logs are there, at 15% of their size.
            ("aws_cloudwatch_log_group.api", "storage"): logs / 2 * usd("0.15") * usd("0.03"),
            AWS_FREE: -(
                usd("0.20") + 400_000 * usd("0.0000166667") + 5 * usd("0.50") + 5 * usd("0.03")
            ),
        },
    )


def office_hours() -> Stack:
    """A 31-day month with 23 weekdays: 8 machines from 8 to 20, else 2."""
    # https://aws.amazon.com/ec2/pricing/on-demand/, /ebs/pricing/, /fargate/pricing/
    hours = 31 * 24
    machines = office_average(31, 23, 12, 8, 2)
    tasks = office_average(31, 23, 12, 20, 4)
    machine_hours = 2 * hours + 23 * 12 * 6
    task_hours = 4 * hours + 23 * 12 * 16
    return Stack(
        name="office-hours-31-days",
        resources={
            "aws_autoscaling_group.web": {
                "instance_type": "m5.large",
                "desired_capacity": float(machines),
                "min_size": 2,
                "root_volume_size": 20,
                "root_volume_type": "gp3",
                **LINUX,
            },
            "aws_ecs_service.api": {
                "launch_type": "FARGATE",
                "on_fargate": True,
                "desired_count": float(tasks),
                "task_vcpu": 0.5,
                "task_memory_gib": 1,
                "operating_system": "LINUX",
                "cpu_architecture": "X86_64",
            },
        },
        usage={},
        settings={"month_hours": hours},
        bill={
            ("aws_autoscaling_group.web", "instance_hours"): machine_hours * usd("0.096"),
            ("aws_autoscaling_group.web", "root_volumes"): Decimal(machine_hours)
            / hours
            * 20
            * usd("0.08"),
            ("aws_ecs_service.api", "fargate_vcpu"): Decimal(task_hours) / 2 * usd("0.04048"),
            ("aws_ecs_service.api", "fargate_memory"): task_hours * usd("0.004445"),
        },
    )


def spot_at_night() -> Stack:
    """Two machines all month and a Spot group of 10 that runs 6 hours each night."""
    # https://azure.microsoft.com/pricing/details/virtual-machines/linux/, /managed-disks/
    disk = [{"storage_account_type": "Premium_LRS", "disk_size_gb": 128}]
    return Stack(
        name="azure-spot-at-night",
        resources={
            "azurerm_linux_virtual_machine_scale_set.web": {
                "sku": "Standard_D2s_v5",
                "instances": 2,
                "os_disk": disk,
                "data_disk": [disk[0], disk[0]],
            },
            "azurerm_linux_virtual_machine_scale_set.night": {
                "sku": "Standard_D2s_v5",
                "instances": 2.5,  # 10 machines for a quarter of the day
                "priority": "Spot",
                "os_disk": disk,
            },
        },
        usage={},
        bill={
            ("azurerm_linux_virtual_machine_scale_set.web", "vm_hours"): 2 * HOURS * usd("0.096"),
            ("azurerm_linux_virtual_machine_scale_set.web", "os_disk_months"): 2 * usd("19.71"),
            ("azurerm_linux_virtual_machine_scale_set.web", "data_disk_0_months"): 2 * usd("19.71"),
            ("azurerm_linux_virtual_machine_scale_set.web", "data_disk_1_months"): 2 * usd("19.71"),
            ("azurerm_linux_virtual_machine_scale_set.night", "spot_vm_hours"): usd("2.5")
            * HOURS
            * usd("0.020266"),
            ("azurerm_linux_virtual_machine_scale_set.night", "os_disk_months"): usd("2.5")
            * usd("19.71"),
        },
    )


def idle_commitment() -> Stack:
    """A plan for 6 machines, of which nights and weekends leave 2 hours in 10 unused."""
    # https://aws.amazon.com/savingsplans/compute-pricing/ gives the 27% of a one year plan.
    average = Decimal(8)
    on_demand = average * HOURS * usd("0.096")
    covered = on_demand * usd("0.6")
    paid = covered * usd("0.73") / usd("0.80")
    return Stack(
        name="commitment-partly-used",
        resources={
            "aws_autoscaling_group.web": {
                "instance_type": "m5.large",
                "desired_capacity": 8,
                "min_size": 2,
                "root_volume_size": 20,
                "root_volume_type": "gp3",
                **LINUX,
            },
        },
        usage={},
        settings={
            "commitments": [
                {
                    "provider": "aws",
                    "kind": "savings_plan",
                    "coverage_pct": 60,
                    "term_years": 1,
                    "discount_pct": 27,
                    "used_pct": 80,
                }
            ]
        },
        bill={
            ("aws_autoscaling_group.web", "instance_hours"): on_demand,
            ("aws_autoscaling_group.web", "adjustment:savings_plan"): paid - covered,
            ("aws_autoscaling_group.web", "root_volumes"): 8 * 20 * usd("0.08"),
        },
    )


def shared_allowances() -> Stack:
    """Three functions, two queues and two machines share what one account gets free."""
    function = {"memory_size": 1024, "architectures": ["x86_64"]}
    machine = {
        "instance_type": "m5.large",
        "root_block_device": [{"volume_type": "gp3", "volume_size": 8}],
    }

    def called(times: int) -> dict[str, float]:
        return {
            "invocations_per_month": times,
            "avg_duration_ms": 500,
            "log_bytes_ingested_per_month": 0,
        }

    calls = {"a": 600_000, "b": 500_000, "c": 100_000}
    bill = {
        ("aws_sqs_queue.jobs", "requests"): 700_000 * usd("0.0000004"),
        ("aws_sqs_queue.mail", "requests"): 800_000 * usd("0.0000004"),
        ("aws_instance.one", "instance_hours"): HOURS * usd("0.096"),
        ("aws_instance.one", "root_volume_storage"): 8 * usd("0.08"),
        ("aws_instance.one", "data_out"): 70 * usd("0.09"),
        ("aws_instance.two", "instance_hours"): HOURS * usd("0.096"),
        ("aws_instance.two", "root_volume_storage"): 8 * usd("0.08"),
        ("aws_instance.two", "data_out"): 90 * usd("0.09"),
        # Alone, each queue, each machine and each function but one would have been free.
        AWS_FREE: -(
            MILLION * usd("0.0000002")
            + 400_000 * usd("0.0000166667")
            + MILLION * usd("0.0000004")
            + 100 * usd("0.09")
        ),
    }
    for name, times in calls.items():
        address = f"aws_lambda_function.{name}"
        bill[(address, "requests")] = times * usd("0.0000002")
        bill[(address, "duration_x86")] = Decimal(times) / 2 * usd("0.0000166667")
    return Stack(
        name="allowances-of-one-account",
        resources={
            **{f"aws_lambda_function.{name}": function for name in calls},
            "aws_sqs_queue.jobs": {},
            "aws_sqs_queue.mail": {},
            "aws_instance.one": machine,
            "aws_instance.two": machine,
        },
        usage={
            **{f"aws_lambda_function.{name}": called(times) for name, times in calls.items()},
            "aws_sqs_queue.jobs": {"requests_per_month": 700_000},
            "aws_sqs_queue.mail": {"requests_per_month": 800_000},
        },
        flows=[
            Flow(source="aws_instance.one", target="internet", bytes_per_month=70 * GIB),
            Flow(source="aws_instance.two", target="internet", bytes_per_month=90 * GIB),
        ],
        bill=bill,
    )


def bucket_past_a_tier() -> Stack:
    """A bucket that goes from 40 to 70 TiB: on average 55, so 5 of them at the second price."""
    # https://aws.amazon.com/s3/pricing/: the first 50 TB, then the next 450 TB
    return Stack(
        name="bucket-past-a-tier-mid-month",
        resources={"aws_s3_bucket.video": {}},
        usage={
            "aws_s3_bucket.video": {
                "stored_bytes": 40 * TIB * GIB,
                "stored_bytes_growth_per_month": 30 * TIB * GIB,
                "put_requests_per_month": 0,
                "get_requests_per_month": 0,
            }
        },
        bill={
            ("aws_s3_bucket.video", "standard_storage"): 50 * TIB * usd("0.023")
            + 5 * TIB * usd("0.022")
        },
    )


def film_release() -> Stack:
    """25 days of 300 GiB and 5 of 9,000 GiB out of one machine: past 10 TB, then past 50 TB."""
    # https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer
    out = 25 * 300 + 5 * 9000
    assert out > 51200
    return Stack(
        name="release-week-past-two-tiers",
        resources={
            "aws_instance.origin": {
                "instance_type": "m5.large",
                "root_block_device": [{"volume_type": "gp3", "volume_size": 8}],
            }
        },
        usage={},
        flows=[Flow(source="aws_instance.origin", target="internet", bytes_per_month=out * GIB)],
        bill={
            ("aws_instance.origin", "instance_hours"): HOURS * usd("0.096"),
            ("aws_instance.origin", "root_volume_storage"): 8 * usd("0.08"),
            ("aws_instance.origin", "data_out"): tiered(
                out, (10 * TIB, "0.09"), (40 * TIB, "0.085"), (None, "0.07")
            ),
            AWS_FREE: -100 * usd("0.07"),
        },
    )


def logs_kept_two_months(month: int, kept: str) -> Stack:
    """200 GiB of logs a month, kept for 73 days, which is 2.4 months."""
    # https://aws.amazon.com/cloudwatch/pricing/
    return Stack(
        name=f"logs-kept-73-days-month-{month}",
        resources={"aws_cloudwatch_log_group.app": {"retention_in_days": 73}},
        usage={"aws_cloudwatch_log_group.app": {"log_bytes_ingested_per_month": 200 * GIB}},
        context=UsageContext(month=month),
        bill={
            ("aws_cloudwatch_log_group.app", "ingestion"): 200 * usd("0.50"),
            ("aws_cloudwatch_log_group.app", "storage"): 200
            * usd(kept)
            * usd("0.15")
            * usd("0.03"),
            AWS_FREE: -5 * (usd("0.50") + usd("0.03")),
        },
    )


def backups_of_a_busy_database() -> Stack:
    """35 days of backups with 10 GiB written a day, and a snapshot kept by hand."""
    # https://aws.amazon.com/rds/postgresql/pricing/: backups up to the size of the database
    # are free, https://aws.amazon.com/ebs/pricing/ for the snapshot
    written = Decimal(3650) / 12  # 10 GiB a day in an average month
    return Stack(
        name="backups-kept-35-days",
        resources={
            "aws_db_instance.main": {
                "engine": "postgres",
                "engine_version": "16.4",
                "instance_class": "db.m5.large",
                "allocated_storage": 200,
                "storage_type": "gp3",
                "multi_az": False,
                "backup_retention_period": 35,
            },
            "aws_ebs_snapshot.disk": {},
        },
        usage={
            "aws_db_instance.main": {"changed_bytes_per_month": float(written) * GIB},
            # A first copy of 100 GiB, then 30 daily ones of 2 GiB: 15 of them on average.
            "aws_ebs_snapshot.disk": {"snapshot_stored_bytes": (100 + 15 * 2) * GIB},
        },
        bill={
            ("aws_db_instance.main", "instance_hours"): HOURS * usd("0.178"),
            ("aws_db_instance.main", "storage"): 200 * usd("0.115"),
            # The full copy of 200 is the free part, 35 days of changes are not.
            ("aws_db_instance.main", "backup_storage"): 350 * usd("0.095"),
            ("aws_ebs_snapshot.disk", "storage"): 130 * usd("0.05"),
        },
    )


def table_on_office_hours() -> Stack:
    """Provisioned units that follow the week in a 30-day month: 22 weekdays of 10 busy hours."""
    # https://aws.amazon.com/dynamodb/pricing/provisioned/: 25 units of each kind are free
    hours = 30 * 24
    reads = 50 * hours + 22 * 10 * 350
    writes = 20 * hours + 22 * 10 * 180
    return Stack(
        name="table-on-office-hours",
        resources={
            "aws_dynamodb_table.orders": {
                "billing_mode": "PROVISIONED",
                "table_class": "STANDARD",
                "read_capacity": reads / hours,
                "write_capacity": writes / hours,
            }
        },
        usage={"aws_dynamodb_table.orders": {"stored_bytes": 80 * GIB}},
        settings={"month_hours": hours},
        bill={
            ("aws_dynamodb_table.orders", "read_capacity"): reads * usd("0.00013"),
            ("aws_dynamodb_table.orders", "write_capacity"): writes * usd("0.00065"),
            ("aws_dynamodb_table.orders", "storage"): 80 * usd("0.25"),
            AWS_FREE: -(18_600 * (usd("0.00013") + usd("0.00065")) + 25 * usd("0.25")),
        },
    )


def serverless_database() -> Stack:
    """Aurora that idles at half a unit at night, runs at 6 by day and at 16 in one sale week."""
    # https://aws.amazon.com/rds/aurora/pricing/
    units = Decimal(30 * 14) / 2 + 23 * 10 * 6 + 7 * 10 * 16
    stored = 300 + Decimal(40) / 2
    return Stack(
        name="aurora-serverless-sale-week",
        resources={
            "aws_rds_cluster.main": {"engine": "aurora-postgresql", "engine_version": "16.4"},
            "aws_rds_cluster_instance.a": {
                "engine": "aurora-postgresql",
                "engine_version": "16.4",
                "instance_class": "db.serverless",
                "serverless_min_acu": 0.5,
            },
        },
        usage={
            "aws_rds_cluster.main": {
                "stored_bytes": 300 * GIB,
                "stored_bytes_growth_per_month": 40 * GIB,
                "io_requests_per_month": 450 * MILLION,
                "backup_stored_bytes": 0,
            },
            "aws_rds_cluster_instance.a": {"acu_hours_per_month": float(units)},
        },
        settings={"month_hours": 720},
        bill={
            ("aws_rds_cluster_instance.a", "serverless_capacity"): units * usd("0.12"),
            ("aws_rds_cluster.main", "storage"): stored * usd("0.10"),
            ("aws_rds_cluster.main", "io_requests"): 450 * usd("0.20"),
        },
    )


def google_february() -> Stack:
    """Two N1 machines through a February: all of its 672 hours earn the whole discount."""
    # https://cloud.google.com/compute/vm-instance-pricing, /compute/docs/sustained-use-discounts
    machine = {
        "machine_type": "n1-standard-4",
        "boot_disk": [{"initialize_params": [{"size": 50, "type": "pd-balanced"}]}],
    }
    vcpu, memory = 4 * 672 * usd("0.031611"), 15 * 672 * usd("0.004237")
    return Stack(
        name="gcp-february",
        resources={"google_compute_instance.a": machine, "google_compute_instance.b": machine},
        usage={},
        settings={"month_hours": 672},
        bill={
            **{
                (f"google_compute_instance.{name}", part): cost
                for name in "ab"
                for part, cost in (
                    ("vcpu_hours", vcpu),
                    ("memory_hours", memory),
                    ("boot_disk_capacity", 50 * usd("0.10")),
                )
            },
            ("adjustment.gcp", "adjustment:automatic_discount"): -2 * (vcpu + memory) * usd("0.30"),
        },
    )


def google_viral_weekend() -> Stack:
    """28 days of 50,000 requests and a weekend of 30 million, 400 ms each, 20 at once."""
    # https://cloud.google.com/run/pricing
    requests = 28 * 50_000 + 2 * 15 * MILLION
    seconds = Decimal(requests) * usd("0.4") / 20
    return Stack(
        name="gcp-viral-weekend",
        resources={
            "google_cloud_run_v2_service.app": {
                "template": [
                    {
                        "containers": [
                            {
                                "resources": [
                                    {"cpu_idle": True, "limits": {"cpu": "1", "memory": "1Gi"}}
                                ]
                            }
                        ]
                    }
                ]
            }
        },
        usage={
            "google_cloud_run_v2_service.app": {
                "requests_per_month": requests,
                "instance_seconds_per_month": float(seconds),
                "log_bytes_ingested_per_month": 0,
            }
        },
        bill={
            ("google_cloud_run_v2_service.app", "requests"): requests * usd("0.0000004"),
            ("google_cloud_run_v2_service.app", "vcpu_seconds"): seconds * usd("0.000024"),
            ("google_cloud_run_v2_service.app", "memory_seconds"): seconds * usd("0.0000025"),
            GCP_FREE: -(
                2 * MILLION * usd("0.0000004")
                + 180_000 * usd("0.000024")
                + 360_000 * usd("0.0000025")
            ),
        },
    )


def azure_report_season() -> Stack:
    """A machine that sends out 200 GiB on 24 days and 3 TiB on 6: past the first 10 TB."""
    # https://azure.microsoft.com/pricing/details/bandwidth/: 100 GB free, 10 TB at 0.087, then
    # 40 TB at 0.083. The price list starts 0.083 at 10,335 GB with the free 100 counted in.
    out = 24 * 200 + 6 * 3 * TIB
    return Stack(
        name="azure-reports-past-a-tier",
        resources={
            "azurerm_linux_virtual_machine.reports": {
                "size": "Standard_D2s_v5",
                "os_disk": [{"storage_account_type": "Premium_LRS", "disk_size_gb": 128}],
            }
        },
        usage={},
        flows=[
            Flow(
                source="azurerm_linux_virtual_machine.reports",
                target="internet",
                bytes_per_month=out * GIB,
            )
        ],
        bill={
            ("azurerm_linux_virtual_machine.reports", "vm_hours"): HOURS * usd("0.096"),
            ("azurerm_linux_virtual_machine.reports", "os_disk_months"): usd("19.71"),
            ("azurerm_linux_virtual_machine.reports", "internet_egress"): tiered(
                out, (10_235, "0.087"), (None, "0.083")
            ),
            AZURE_FREE: -100 * usd("0.083"),
        },
    )


MONTHS: Final = [
    launch(),
    office_hours(),
    spot_at_night(),
    idle_commitment(),
    shared_allowances(),
    bucket_past_a_tier(),
    film_release(),
    # Half a month's logs on average, then one and a half. The third month starts with 2 and is
    # full at 2.4 when 0.4 of it has passed: 0.4 x 2.2 + 0.6 x 2.4 = 2.32.
    logs_kept_two_months(1, "0.5"),
    logs_kept_two_months(2, "1.5"),
    logs_kept_two_months(3, "2.32"),
    logs_kept_two_months(9, "2.4"),
    backups_of_a_busy_database(),
    table_on_office_hours(),
    serverless_database(),
    google_february(),
    google_viral_weekend(),
    azure_report_season(),
]


@pytest.mark.parametrize("stack", MONTHS, ids=lambda stack: stack.name)
def test_a_month_is_billed_as_worked_out_by_hand(stack: Stack) -> None:
    assert_bill(stack)
