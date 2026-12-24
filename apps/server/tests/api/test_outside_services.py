"""An app with outside services on the server: prices, the diagram, access and requests."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import stored_scan
from server_support.world import build_project_world
from support.platform_prices import PAGE_PROVIDERS, page_fetcher

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight_server.jobs.pricing_job import refresh_provider
from stackweight_server.repositories.load import DefinitionRepository

FIXTURES = Path(__file__).parents[4] / "packages/core/tests/fixtures"
STACK = FIXTURES / "stacks/terraform/outside_app"
DEFINITIONS = FIXTURES / "definitions/outside_app.yaml"


@pytest.fixture
async def world(app: FastAPI) -> tuple[object, object, object]:
    world = await build_project_world(app)
    project = world.project
    assert project is not None
    async with services(app).sessionmaker() as db:
        repo = DefinitionRepository(db)
        dset = await repo.add_set(project.id, "app")
        await repo.add_version(dset.id, DEFINITIONS.read_text(), {}, created_by=None)
        await db.commit()
    scan, baseline = await stored_scan(app, project, parse_stack(STACK, ParseOptions()))
    return world, scan, baseline


# PRICING_REGIONS names cloud regions; the platforms' own prices are kept all the same.
async def test_an_evaluation_holds_requests_and_access(app: FastAPI, world: tuple) -> None:  # type: ignore[type-arg]
    settings = services(app).settings.model_copy(update={"pricing_regions": ["ap-south-1"]})
    for provider in PAGE_PROVIDERS:
        refresh_provider(settings, provider, factory=lambda p, *_: page_fetcher(p))
    who, _, baseline = world
    async with client_for(app, who.viewer) as http:
        body = (await http.post(f"/api/v1/scenarios/{baseline.id}/evaluate")).json()
        stored = (await http.get(f"/api/v1/evaluations/{body['evaluation_id']}")).json()
    items = body["estimate"]["line_items"]
    vercel = [i for i in items if i["address"].startswith(("vercel_", "adjustment.vercel"))]
    assert vercel and all(i["priced"] for i in vercel)
    assert {r["action"] for r in body["load"]["requests"]} >= {"browse", "fulfil", "order"}
    assert body["access"] and stored["access"] == body["access"]
    notes = {n["address"]: n for n in body["unpriced"]}
    assert notes["service.payments"]["code"] == "price_not_published"


async def test_the_diagram_and_the_access_map_hold_named_services(
    app: FastAPI,
    world: tuple,  # type: ignore[type-arg]
) -> None:
    who, scan, _ = world
    async with client_for(app, who.viewer) as http:
        graph = (await http.get(f"/api/v1/scans/{scan.id}/graph")).json()
        access = (await http.get(f"/api/v1/scans/{scan.id}/access")).json()
        unknown = await http.get(
            f"/api/v1/scans/{scan.id}/access",
            params={"definition_set_version_id": "00000000-0000-0000-0000-000000000000"},
        )
    drawn = {r["address"]: r["provider"] for r in graph["resources"]}
    assert drawn["service.payments"] == "outside"
    assert drawn["mongodbatlas_advanced_cluster.catalogue"] == "mongodbatlas"
    reach = {r["address"]: r for r in access["reach"]}
    assert any(r["front"] for r in reach.values())
    assert access["permissions"]
    assert unknown.status_code == 404


async def test_a_scan_is_validated_with_the_services_it_names(app: FastAPI, world: tuple) -> None:  # type: ignore[type-arg]
    who, scan, _ = world
    async with client_for(app, who.owner) as http:
        sent = await http.post(
            "/api/v1/definition-sets/validate",
            json={"source_yaml": DEFINITIONS.read_text(), "scan_id": str(scan.id)},
        )
    assert sent.status_code == 200, sent.text
    assert sent.json()["valid"] is True
    assert not [d for d in sent.json()["diagnostics"] if "service." in d["message"]]
