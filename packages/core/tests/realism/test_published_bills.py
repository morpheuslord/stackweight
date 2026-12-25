"""Bills people published, built again from the usage they published.

Each part of a bill is a stack with the usage its author gives and the amount they were charged.
``now`` is what the estimate says with the price lists of December 2026, worked out by hand, and
``why`` is the reason where the two differ. Nothing was fitted: a figure the author leaves out is
left out here, and what cannot be compared is listed in ``docs/reference/pricing-gaps.md``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from typing import Any, Final

import pytest
from support.bills import GIB, MILLION
from support.realism import REALISM, dollars, estimate

from stackweight.estimate.model import Flow
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource

FEBRUARY_2020: Final = 29 * 24
ONE_YEAR: Final = {"provider": "aws", "kind": "reserved", "coverage_pct": 100, "term_years": 1}


@dataclass(frozen=True)
class Part:
    """One amount of a published bill and the stack that caused it.

    Attributes:
        name: The test id: whose bill, and which part of it.
        source: The page the usage and the amount are on.
        billed: What the author was charged.
        now: What the same usage costs today, by hand.
        why: Why the two differ, or why they agree.
        stack: Attributes by address.
        usage: Usage figures by address.
        region: Where it ran.
        only: Component ids the amount covers, when the stack has others.
        flows: Data sent to the internet.
        settings: The month's hours and commitments.
    """

    name: str
    source: str
    billed: str
    now: str
    why: str
    stack: dict[str, dict[str, Any]]
    usage: dict[str, dict[str, float]] = field(default_factory=dict)
    region: str | None = None
    only: tuple[str, ...] = ()
    flows: tuple[Flow, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)


GEOCODIO: Final = "https://new.geocod.io/code-and-coordinates/2025-11-18-the-1000-aws-mistake"
SHORT: Final = "https://chrisshort.net/the-aws-bill-heard-around-the-world"
ALESTIC: Final = "https://alestic.com/2016/12/aws-invoice-example/"
EGILSSON: Final = (
    "https://einaregilsson.com/serverless-15-percent-slower-and-eight-times-more-expensive/"
)
KIT: Final = "https://engineering.kit.com/2020/03/29/february-aws-bill"
NETWORK: Final = (
    "https://builder.aws.com/content/3AROLYFrMwNW6yihwol1kXbZQNQ/why-is-my-aws-bill-so-high-easily-"
    "finding-nat-gateway-data-transfer-networking-and-other-costs-with-cur-and-athena-and-kiro"
)
HUNT: Final = (
    "https://www.troyhunt.com/serverless-to-the-max-doing-big-things-for-small-dollars-with-"
    "cloudflare-workers-and-azure-functions/"
)
FIREBASE: Final = "https://tech-en.netlify.app/articles/en532624/"
RISINGWAVE: Final = (
    "https://dev.to/risingwavelabs/"
    "bigquerys-ridiculous-pricing-model-cost-us-10000-in-just-22-seconds-4c43"
)


def _group(instance_type: str, machines: int) -> dict[str, dict[str, Any]]:
    return {
        "aws_autoscaling_group.g": {
            "instance_type": instance_type,
            "desired_capacity": machines,
            "min_size": machines,
            "operating_system": "Linux",
            "root_volume_size": 0,
            "root_volume_type": "gp2",
        }
    }


def _database(instance_class: str, *, multi_az: bool) -> dict[str, dict[str, Any]]:
    return {
        "aws_db_instance.d": {
            "engine": "mysql",
            "engine_version": "8.4",
            "instance_class": instance_class,
            "allocated_storage": 100,
            "storage_type": "gp2",
            "multi_az": multi_az,
            "backup_retention_period": 0,
        }
    }


RESERVED: Final = ("instance_hours", "adjustment:reserved")

PARTS: Final = [
    Part(
        name="geocodio-nat-gateway-2025",
        source=GEOCODIO,
        billed="907.53",
        now="907.53",
        why="20,167.32 GB in one day at 0.045",
        stack={"aws_nat_gateway.n": {}},
        usage={"aws_nat_gateway.n": {"other_bytes_processed_per_month": 20167.32 * GIB}},
        only=("other_data_processed",),
    ),
    Part(
        name="chris-short-public-bucket-2020",
        source=SHORT,
        billed="2657.68",
        now="2465.07",
        why="the author says more than 30.6 TB, read as 30.6 x 10^12 bytes, and the bill has other "
        "small charges, about 23 a month",
        stack={"aws_s3_bucket.cdn": {}},
        usage={
            "aws_s3_bucket.cdn": {
                "stored_bytes": 0,
                "put_requests_per_month": 0,
                "get_requests_per_month": 2700 + 4400,
            }
        },
        region="us-east-2",
        flows=(Flow(source="aws_s3_bucket.cdn", target="internet", bytes_per_month=30.6e12),),
    ),
    Part(
        name="alestic-api-gateway-2016",
        source=ALESTIC,
        billed="7.41",
        now="7.35",
        why="the author rounds the requests to 2.1 million",
        stack={"aws_api_gateway_rest_api.a": {}},
        usage={"aws_api_gateway_rest_api.a": {"requests_per_month": 2_100_000}},
    ),
    Part(
        name="alestic-functions-2016",
        source=ALESTIC,
        billed="0.22",
        now="0.22",
        why="the first million is free, and so are all 320,000 GB-seconds",
        stack={"aws_lambda_function.f": {"memory_size": 1024, "architectures": ["x86_64"]}},
        usage={
            "aws_lambda_function.f": {
                "invocations_per_month": 2_100_000,
                "avg_duration_ms": 320_000 / 2_100_000 * 1000,
                "log_bytes_ingested_per_month": 0,
            }
        },
    ),
    Part(
        name="alestic-dns-2016",
        source=ALESTIC,
        billed="1.09",
        now="1.09",
        why="two zones at 0.50 and 226,000 queries at 0.40 a million",
        stack={
            "aws_route53_zone.a": {},
            "aws_route53_zone.b": {},
            "aws_route53_record.r": {"type": "A"},
        },
        usage={"aws_route53_record.r": {"queries_per_month": 226_000}},
    ),
    Part(
        name="alestic-alarms-2016",
        source=ALESTIC,
        billed="0.73",
        now="0.00",
        why="eight alarms at 0.10, some for part of the month; the first ten are free today",
        stack={f"aws_cloudwatch_metric_alarm.a{n}": {"period": 300} for n in range(8)},
    ),
    Part(
        name="alestic-bucket-2016",
        source=ALESTIC,
        billed="0.07",
        now="0.07",
        why="13,000 writes at 0.005 a thousand; 64 MB and 222 reads round to nothing",
        stack={"aws_s3_bucket.b": {}},
        usage={
            "aws_s3_bucket.b": {
                "stored_bytes": 0.064 * GIB,
                "put_requests_per_month": 13_000,
                "get_requests_per_month": 222,
            }
        },
    ),
    Part(
        name="egilsson-api-gateway-2019",
        source=EGILSSON,
        billed="35",
        now="35.00",
        why="one day of 10 million requests at 3.50 a million",
        stack={"aws_api_gateway_rest_api.a": {}},
        usage={"aws_api_gateway_rest_api.a": {"requests_per_month": 10 * MILLION}},
        region="us-west-2",
    ),
    Part(
        name="network-endpoints-2026",
        source=NETWORK,
        billed="161.28",
        now="161.28",
        why="eight endpoints in three zones for the 672 hours of February at 0.01",
        stack={
            f"aws_vpc_endpoint.e{n}": {
                "vpc_endpoint_type": "Interface",
                "subnet_ids": ["a", "b", "c"],
            }
            for n in range(8)
        },
        usage={f"aws_vpc_endpoint.e{n}": {"bytes_processed_per_month": 0} for n in range(8)},
        region="us-west-2",
        settings={"month_hours": 672},
    ),
    Part(
        name="network-nat-gateway-2026",
        source=NETWORK,
        billed="30.24",
        now="30.24",
        why="672 hours at 0.045",
        stack={"aws_nat_gateway.n": {}},
        only=("hours",),
        settings={"month_hours": 672},
    ),
    # Kit names the machine and the amount of each line but not how many machines there were. The
    # numbers here are the whole ones that fit February's 696 hours.
    Part(
        name="kit-database-replica-2020",
        source=KIT,
        billed="2672.64",
        now="2672.64",
        why="one db.r4.8xlarge on demand at 3.84",
        stack=_database("db.r4.8xlarge", multi_az=False),
        region="us-east-2",
        only=("instance_hours",),
        settings={"month_hours": FEBRUARY_2020},
    ),
    Part(
        name="kit-reserved-database-2020",
        source=KIT,
        billed="4630.35",
        now="4630.35",
        why="one db.r5.12xlarge with a standby, reserved for a year with no upfront, at 6.6528",
        stack=_database("db.r5.12xlarge", multi_az=True),
        region="us-east-2",
        only=RESERVED,
        settings={"month_hours": FEBRUARY_2020, "commitments": [ONE_YEAR]},
    ),
    Part(
        name="kit-reserved-storage-machines-2020",
        source=KIT,
        billed="8340.86",
        now="8340.86",
        why="28 reserved i3.2xlarge at 0.428",
        stack=_group("i3.2xlarge", 28),
        region="us-east-2",
        only=RESERVED,
        settings={"month_hours": FEBRUARY_2020, "commitments": [ONE_YEAR]},
    ),
    Part(
        name="kit-reserved-web-machines-2020",
        source=KIT,
        billed="1804.03",
        now="1787.33",
        why="12 reserved c5.2xlarge: the rate was 0.216 and is 0.214 now",
        stack=_group("c5.2xlarge", 12),
        region="us-east-2",
        only=RESERVED,
        settings={"month_hours": FEBRUARY_2020, "commitments": [ONE_YEAR]},
    ),
    Part(
        name="troy-hunt-pwned-passwords-2018",
        source=HUNT,
        billed="0.62",
        now="0.60",
        why="reads cost 0.0044 for ten thousand then and 0.004 now; the functions stay free",
        stack={
            "azurerm_storage_account.s": {
                "account_tier": "Standard",
                "account_replication_type": "LRS",
                "access_tier": "Hot",
            },
            "azurerm_linux_function_app.f": {},
        },
        usage={
            # 114,710 calls in seven days, a month of 30.4 days.
            "azurerm_storage_account.s": {
                "stored_bytes": 19.27 * GIB,
                "write_operations_per_month": 0,
                "read_operations_per_month": 114_710 * 30.4 / 7,
            },
            "azurerm_linux_function_app.f": {
                "executions_per_month": 114_710 * 30.4 / 7,
                "avg_duration_ms": 100,
                "memory_gib": 0.125,
            },
        },
    ),
    Part(
        name="firebase-reads-2020",
        source=FIREBASE,
        billed="69600",
        now="69599.09",
        why="116 billion reads at 0.06 for 100,000; the estimate takes off a month of free reads",
        stack={"google_firestore_database.d": {}},
        usage={
            "google_firestore_database.d": {
                "document_reads_per_month": 116e9,
                "document_writes_per_month": 0,
                "document_deletes_per_month": 0,
                "stored_bytes": 0,
            }
        },
        region="nam5",
    ),
    Part(
        name="risingwave-bigquery-2025",
        source=RISINGWAVE,
        billed="9847.24",
        now="9847.25",
        why="1,576.56 TB at 6.25, the first one free",
        stack={"google_bigquery_dataset.d": {}},
        usage={
            "google_bigquery_dataset.d": {
                "scanned_bytes_per_month": 1576.56 * 1024**4,
                "stored_bytes": 0,
            }
        },
        region="us",
    ),
]


@cache
def _prices() -> SnapshotPriceSource:
    lines = (REALISM / "prices" / "bills.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [
        PriceRow.model_validate({"effective_from": date(2026, 12, 25), **json.loads(line)})
        for line in lines[1:]
    ]
    headers = {
        provider: SnapshotHeader(
            provider=provider,
            source="realism",
            created_at=datetime(2026, 12, 25, tzinfo=UTC),
            row_count=len(rows),
            sha256_of_rows="0" * 64,
        )
        for provider in ("aws", "azure", "gcp")
    }
    return SnapshotPriceSource(headers, rows)


@pytest.mark.parametrize("part", PARTS, ids=lambda part: part.name)
def test_a_published_bill_built_again(part: Part) -> None:
    est = estimate(
        part.stack,
        part.usage,
        region=part.region,
        flows=part.flows,
        source=_prices(),
        **part.settings,
    )
    wanted = [i for i in est.line_items if not part.only or i.component_id in part.only]
    assert all(i.priced for i in wanted)
    found = dollars(est.line_items, part.only)
    assert abs(found - Decimal(part.now)) < Decimal("0.0051")


def test_how_close_the_bills_are() -> None:
    """All but three parts are within 1%, and the reason of each of the three is written down."""
    apart = {
        part.name: round(abs(Decimal(part.now) / Decimal(part.billed) - 1) * 100, 1)
        for part in PARTS
    }
    assert {name: off for name, off in apart.items() if off > 1} == {
        "chris-short-public-bucket-2020": Decimal("7.2"),
        "alestic-alarms-2016": Decimal("100.0"),
        "troy-hunt-pwned-passwords-2018": Decimal("3.2"),
    }
