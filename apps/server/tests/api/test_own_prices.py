"""Prices people enter for a project, and the price library's list of them."""

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent

PRICE: dict[str, Any] = {
    "type": "azurerm_route_server",
    "amount": "0.45",
    "unit": "hour",
    "note": "The Route Server page",
}


async def test_a_maintainer_enters_changes_and_removes_a_price(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/own-prices"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        made = await http.post(url, json=PRICE)
        assert made.status_code == 201, made.text
        price = made.json()
        assert (price["amount"], price["per"], price["replaces"]) == ("0.45", "1", False)
        assert price["entered_by"]
        assert price["entered_on"]
        assert (await http.post(url, json=PRICE)).status_code == 409
        one = f"{url}/{price['id']}"
        changed = await http.put(one, json={**PRICE, "amount": "0.5", "replaces": True})
        assert (changed.json()["amount"], changed.json()["id"]) == ("0.5", price["id"])
        # The settings as a whole keep them and cannot forge who entered one.
        settings = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
        kept = await http.patch(settings, json={"settings": {"month_hours": 700}})
        assert len(kept.json()["settings"]["own_prices"]) == 1
        forged = await http.patch(settings, json={"settings": {"own_prices": []}})
        assert forged.status_code == 422
        assert (await http.delete(one)).status_code == 204
        assert (await http.delete(one)).status_code == 404
        assert (await http.get(url)).json() == []
    async with services(app).sessionmaker() as db:
        actions = set(await db.scalars(select(AuditEvent.action)))
    assert {f"project.own_price.{w}" for w in ("added", "changed", "removed")} <= actions


async def test_a_price_that_cannot_be_used_is_refused_in_words(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/own-prices"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        for change, says in (
            ({"currency": "EUR"}, "needs usd_rate"),
            ({"unit": "GB"}, "for an hour or a month"),
            ({"amount": "-1"}, "must not be negative"),
            ({"type": "Not A Type"}, "pattern"),
        ):
            refused = await http.post(url, json={**PRICE, **change})
            assert refused.status_code == 422, change
            assert says in refused.text


async def test_others_read_or_see_nothing(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/own-prices"  # type: ignore[union-attr]
    async with client_for(app, world.editor) as http:
        assert (await http.get(url)).status_code == 200
        assert (await http.post(url, json=PRICE)).status_code == 403
        assert (await http.get("/api/v1/pricing/own")).status_code == 403
    async with client_for(app, await make_actor(app)) as http:
        assert (await http.get(url)).status_code == 404


async def test_the_library_lists_and_changes_all_of_them(app: FastAPI) -> None:
    world = await build_project_world(app)
    project = world.project.id  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        made = (await http.post(f"/api/v1/projects/{project}/own-prices", json=PRICE)).json()
        path = f"/api/v1/pricing/own/{project}/{made['id']}"
        assert (await http.delete(path)).status_code == 403
    async with client_for(app, await make_actor(app, is_superadmin=True)) as http:
        (listed,) = (await http.get("/api/v1/pricing/own")).json()
        assert (listed["project_id"], listed["id"]) == (str(project), made["id"])
        assert listed["organisation"]
        assert (await http.put(path, json={**PRICE, "amount": "1"})).json()["amount"] == "1"
        assert (await http.delete(path)).status_code == 204
        assert (await http.get("/api/v1/pricing/own")).json() == []
        gone = f"/api/v1/pricing/own/{uuid.uuid4()}/{made['id']}"
        assert (await http.delete(gone)).status_code == 404


async def test_an_evaluation_uses_it_and_says_so(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    url = f"/api/v1/scans/{scan.id}/evaluate"
    async with client_for(app, world.maintainer) as http:
        before = (await http.post(url, json={})).json()
        lines = before["estimate"]["line_items"]
        line = next(i for i in lines if not i["priced"] and i["quantity"] is not None)
        price = {
            "type": line["address"].split(".")[-2],
            "component": line["component_id"],
            "amount": "2",
            "unit": line["unit"],
            "note": "a quote",
        }
        await http.post(f"/api/v1/projects/{world.project.id}/own-prices", json=price)  # type: ignore[union-attr]
        for body in ({}, {"pricing": {"month_hours": 730}}):
            after = (await http.post(url, json=body)).json()
            mine = [i for i in after["estimate"]["line_items"] if i.get("own_price")]
            assert mine, body
            assert mine[0]["own_price"]["note"] == "a quote"
            assert float(mine[0]["monthly_usd"]) == 2 * float(mine[0]["quantity"])
