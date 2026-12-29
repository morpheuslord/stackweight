from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from sqlalchemy import text

from stackweight_server.db.models.enums import PriceTerm, SnapshotSource
from stackweight_server.repositories.pricing import PriceRepository, PriceRow
from stackweight_server.services import price_library
from stackweight_server.services.price_library import (
    decode_cursor,
    encode_cursor,
    failure_text,
    next_runs,
)


def _row(sku: str, **kwargs: Any) -> PriceRow:
    values: dict[str, Any] = {
        "provider": "aws",
        "service": "AmazonEC2",
        "sku": sku,
        "region": "ap-south-1",
        "unit": "Hrs",
        "usd_per_unit": Decimal("0.101"),
        "term": PriceTerm.ON_DEMAND,
        "attributes": {
            "instanceType": "m6i.large",
            "usagetype": "APS3-BoxUsage:m6i.large",
            "priceDescription": "$0.101 per On Demand Linux m6i.large Instance Hour",
        },
    } | kwargs
    return PriceRow(**values)


async def _seed(app: FastAPI) -> str:
    rows = [_row(f"EC2SKU{i:02d}.JRTCKXETXF") for i in range(7)]
    rows.append(
        _row(
            "NATSKU.JRTCKXETXF",
            unit="GB",
            usd_per_unit=Decimal("0.056"),
            attributes={"usagetype": "APS3-NatGateway-Bytes", "productFamily": "NAT Gateway"},
        )
    )
    rows.append(_row("S3SKU.T1", service="AmazonS3", region="us-east-1", unit="GB-Mo"))
    rows.append(
        _row(
            "S3SKU.T1",
            service="AmazonS3",
            region="us-east-1",
            unit="GB-Mo",
            tier_start=Decimal(51200),
            usd_per_unit=Decimal("0.022"),
        )
    )
    rows.append(_row("RSVSKU.4NA7Y494T4", term=PriceTerm.RESERVED))
    async with services(app).sessionmaker() as db:
        prices = PriceRepository(db)
        snapshot = await prices.add_snapshot("aws", SnapshotSource.FETCH)
        await prices.add_prices(snapshot.id, rows)
        await prices.activate(snapshot.id)
        failed = await prices.add_snapshot("aws", SnapshotSource.FETCH)
        failed.status = "failed"  # type: ignore[assignment]
        failed.meta = {"error_type": "ConnectError", "reasons": []}
        await db.commit()
    return str(snapshot.id)


async def test_library_admin_only(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    user = await make_actor(app, "someone@example.com")
    snapshot_id = await _seed(app)
    async with client_for(app) as http:
        assert (await http.get("/api/v1/pricing/library")).status_code == 401
    async with client_for(app, user) as http:
        assert (await http.get("/api/v1/pricing/library")).status_code == 403
        assert (await http.get("/api/v1/pricing/coverage?provider=aws")).status_code == 403
        search = await http.get("/api/v1/pricing/search?provider=aws&service=AmazonEC2")
        assert search.status_code == 403
    async with client_for(app, admin) as http:
        response = await http.get("/api/v1/pricing/library")
    assert response.status_code == 200, response.text
    body = response.json()
    aws = next(p for p in body["providers"] if p["provider"] == "aws")
    gcp = next(p for p in body["providers"] if p["provider"] == "gcp")
    assert aws["active"]["id"] == snapshot_id
    assert aws["active"]["origin"] == "AWS Price List bulk files"
    assert [s["status"] for s in aws["snapshots"]] == ["failed", "active"]
    assert "could not reach" in aws["snapshots"][0]["failure"]
    assert gcp["configured"] is False and "GCP_PRICING_API_KEY" in gcp["not_configured"]
    assert body["schedule"]["cron"] == services(app).settings.pricing_refresh_cron
    assert len(body["schedule"]["next_runs"]) == 3
    assert body["disk"]["total_bytes"] > 0 and aws["estimated_bytes"] > 0


async def test_coverage_counts_and_keeps_counts(app: FastAPI) -> None:
    services(app).settings.pricing_regions = ["ap-south-1", "eu-west-1"]
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    snapshot_id = await _seed(app)
    async with client_for(app, admin) as http:
        response = await http.get("/api/v1/pricing/coverage?provider=aws")
        missing = await http.get("/api/v1/pricing/coverage?provider=azure")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshot_id"] == snapshot_id
    assert {s["name"]: (s["rows"], s["count"]) for s in body["services"]} == {
        "AmazonEC2": (9, 1),
        "AmazonS3": (2, 1),
    }
    assert {r["name"]: r["rows"] for r in body["regions"]} == {"ap-south-1": 9, "us-east-1": 2}
    assert body["missing_regions"] == ["eu-west-1"]
    assert missing.status_code == 404
    async with services(app).sessionmaker() as db:
        meta = (
            await db.execute(text("SELECT meta FROM price_snapshots WHERE status = 'active'"))
        ).scalar_one()
    assert meta["region_rows"]["AmazonS3"] == {"us-east-1": 2}


async def test_search_filters_and_pages(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    await _seed(app)
    base = "/api/v1/pricing/search?provider=aws"
    async with client_for(app, admin) as http:
        broad = await http.get(base)
        first = await http.get(f"{base}&service=AmazonEC2&limit=5")
        cursor = first.json()["next_cursor"]
        second = await http.get(f"{base}&service=AmazonEC2&limit=5&cursor={cursor}")
        nat = await http.get(f"{base}&region=ap-south-1&q=natgateway-bytes")
        reserved = await http.get(f"{base}&service=AmazonEC2&term=reserved")
        by_sku = await http.get(f"{base}&sku=S3SKU.T1")
        bad = await http.get(f"{base}&service=AmazonEC2&cursor=nonsense")
    assert broad.status_code == 422 and broad.json()["code"] == "search_too_broad"
    assert first.status_code == 200, first.text
    page1 = [r["sku"] for r in first.json()["rows"]]
    page2 = [r["sku"] for r in second.json()["rows"]]
    assert len(page1) == 5 and len(page2) == 4 and not set(page1) & set(page2)
    assert page1 == sorted(page1) and second.json()["next_cursor"] is None
    [row] = nat.json()["rows"]
    assert row["sku"] == "NATSKU.JRTCKXETXF" and row["usage_type"] == "APS3-NatGateway-Bytes"
    assert row["key_attributes"]["productFamily"] == "NAT Gateway"
    assert [r["sku"] for r in reserved.json()["rows"]] == ["RSVSKU.4NA7Y494T4"]
    assert len(by_sku.json()["rows"]) == 2
    assert bad.status_code == 400


async def test_search_like_wildcards_are_literal(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    await _seed(app)
    async with client_for(app, admin) as http:
        response = await http.get("/api/v1/pricing/search?provider=aws&service=AmazonEC2&q=%25")
    assert response.status_code == 200 and response.json()["rows"] == []


async def test_search_time_limit(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    snapshot_id = await _seed(app)
    async with services(app).sessionmaker() as db:
        # Enough rows that a text search cannot finish in 50 milliseconds. A limit of one can end
        # while the driver still prepares the query, which it takes for a lost connection.
        await db.execute(
            text(
                "INSERT INTO prices (id, snapshot_id, provider, service, sku, region, unit, "
                "usd_per_unit, term, attributes, created_at, updated_at) "
                "SELECT gen_random_uuid(), CAST(:s AS uuid), 'aws', 'AmazonEC2', 'BULK' || g, "
                "'ap-south-1', 'Hrs', 0.1, 'on_demand', "
                "jsonb_build_object('usagetype', 'BoxUsage:x' || g, 'n', repeat('x', 200)), "
                "now(), now() FROM generate_series(1, 200000) g"
            ),
            {"s": snapshot_id},
        )
        await db.commit()
    monkeypatch.setattr(price_library, "SEARCH_TIMEOUT_MS", 50)
    async with client_for(app, admin) as http:
        response = await http.get(
            "/api/v1/pricing/search?provider=aws&service=AmazonEC2&q=nothing-matches"
        )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "search_timeout"


async def test_rows_for_any_signed_in_user(app: FastAPI) -> None:
    user = await make_actor(app, "someone@example.com")
    snapshot_id = await _seed(app)
    async with client_for(app) as http:
        assert (await http.get("/api/v1/pricing/rows/aws/S3SKU.T1")).status_code == 401
    async with client_for(app, user) as http:
        response = await http.get(f"/api/v1/pricing/rows/aws/S3SKU.T1?snapshot_id={snapshot_id}")
        unknown = await http.get("/api/v1/pricing/rows/aws/NOPE")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshot"]["id"] == snapshot_id
    assert [r["tier_start"] for r in body["rows"]] == [None, "51200.000000"]
    assert unknown.status_code == 404 and unknown.json()["code"] == "price_not_found"


def test_next_runs_and_failure_text() -> None:
    now = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)
    assert next_runs("0 2 * * *", now=now) == [
        datetime(2026, 12, 23, 2, 0, tzinfo=UTC),
        datetime(2026, 12, 24, 2, 0, tzinfo=UTC),
        datetime(2026, 12, 25, 2, 0, tzinfo=UTC),
    ]
    assert next_runs("not cron") == []
    assert "could not be used" in failure_text({"reasons": ["AmazonEC2 has 1 rows"]})
    assert "time limit" in failure_text({"error_type": "TimeLimitExceeded"})


def test_cursor_round_trip() -> None:
    import uuid

    row_id = uuid.uuid4()
    assert decode_cursor(encode_cursor("SKU.1", row_id)) == ("SKU.1", row_id)
