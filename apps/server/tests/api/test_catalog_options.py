"""Allowed attribute values from the active price snapshot."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from server_support.actors import client_for
from server_support.world import ProjectWorld, build_project_world

from stackweight.pricing.fetchers.base import PriceRow
from stackweight_server.pricing.snapshot_service import SnapshotService
from stackweight_server.settings import Settings

COMPUTE = {
    "productFamily": "Compute Instance",
    "operatingSystem": "Linux",
    "tenancy": "Shared",
    "preInstalledSw": "NA",
    "capacitystatus": "Used",
    "licenseModel": "No License required",
}
OFFERS = [
    ("us-east-1", "t3.micro", COMPUTE),
    ("us-east-1", "m5.large", COMPUTE),
    ("us-east-1", "r5.large", {**COMPUTE, "capacitystatus": "UnusedCapacityReservation"}),
    ("eu-west-1", "c6g.large", COMPUTE),
]


class Fetcher:
    provider = "aws"

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        for i, (region, instance_type, attributes) in enumerate(OFFERS):
            yield PriceRow(
                provider="aws",
                service="AmazonEC2",
                sku=f"SKU{i}",
                region=region,
                unit="Hrs",
                usd_per_unit=Decimal("0.1"),
                term="on_demand",
                attributes={**attributes, "instanceType": instance_type},
                effective_from=date(2026, 12, 1),
            )


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
def prices(settings: Settings) -> None:
    SnapshotService(settings.database_url_sync).refresh(
        "aws", Fetcher(), services={"AmazonEC2"}, force=True
    )


def _params(attribute: str, region: str | None = "us-east-1") -> dict[str, str]:
    params = {"provider": "aws", "type": "aws_instance", "attribute": attribute}
    if region is not None:
        params["region"] = region
    return params


async def test_catalog_options_instance_types_for_region(
    app: FastAPI, world: ProjectWorld, prices: None
) -> None:
    async with client_for(app, world.viewer) as http:
        types = await http.get("/api/v1/catalog/options", params=_params("instance_type"))
        regions = await http.get("/api/v1/catalog/options", params=_params("region", None))
        ami = await http.get("/api/v1/catalog/options", params=_params("ami"))
    assert types.status_code == 200, types.text
    body = types.json()
    assert body["values"] == ["m5.large", "t3.micro"]
    assert body["snapshot_id"] and body["reason"] is None and body["truncated"] is False
    assert regions.json()["values"] == ["eu-west-1", "us-east-1"]
    assert ami.json()["values"] == [] and "ami" in ami.json()["reason"]


async def test_catalog_options_without_snapshot_or_model(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.viewer) as http:
        none = await http.get("/api/v1/catalog/options", params=_params("instance_type"))
        unknown = await http.get(
            "/api/v1/catalog/options",
            params={"provider": "aws", "type": "aws_made_up", "attribute": "size"},
        )
        wrong = await http.get(
            "/api/v1/catalog/options",
            params={"provider": "gcp", "type": "aws_instance", "attribute": "instance_type"},
        )
    async with client_for(app) as http:
        anonymous = await http.get("/api/v1/catalog/options", params=_params("instance_type"))
    assert none.json()["values"] == [] and "snapshot" in none.json()["reason"]
    assert unknown.json()["values"] == [] and "aws_made_up" in unknown.json()["reason"]
    assert wrong.status_code == 422
    assert anonymous.status_code == 401
