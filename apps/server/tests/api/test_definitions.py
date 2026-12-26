"""Definition sets: versions, compile errors as problem details, validation against a scan."""

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import event

from stackweight_server.db.models import Scan, ScenarioRecord

GOOD = """\
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 1, per: users, every: second}
actions:
  call_api:
    rate: "drivers.calls_per_user * drivers.users"
    ops: {api_request: 1}
relations:
  - op: api_request
    to: "aws_instance.api"
"""

UNMATCHED = GOOD.replace('to: "aws_instance.api"', 'to: "aws_instance.missing"')
BROKEN = GOOD.replace("drivers.calls_per_user", "drivers.nope")


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    return await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]


def _url(world: ProjectWorld) -> str:
    assert world.project is not None
    return f"/api/v1/projects/{world.project.id}/definition-sets"


async def test_put_creates_new_version(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.editor) as http:
        created = await http.post(_url(world), json={"name": "main", "source_yaml": GOOD})
        assert created.status_code == 201, created.text
        set_id = created.json()["id"]
        changed = GOOD.replace("value: 100", "value: 200")
        put = await http.put(
            f"/api/v1/definition-sets/{set_id}", json={"source_yaml": changed, "name": "load"}
        )
        first = await http.get(f"/api/v1/definition-sets/{set_id}/versions/1")
        listed = await http.get(_url(world))
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["name"] == "load"
    assert body["latest"]["version"] == 2 and body["latest"]["source_yaml"] == changed
    assert [v["version"] for v in body["versions"]] == [1, 2]
    assert first.json()["source_yaml"] == GOOD
    assert [s["id"] for s in listed.json()] == [set_id]


async def test_invalid_definitions_422_with_diagnostics(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.editor) as http:
        created = await http.post(_url(world), json={"name": "main", "source_yaml": BROKEN})
        listed = await http.get(_url(world))
    assert created.status_code == 422
    problem = created.json()
    assert created.headers["content-type"].startswith("application/problem+json")
    assert problem["code"] == "invalid_definitions"
    assert any(
        d["level"] == "error" and d["path"].startswith("actions.call_api")
        for d in problem["diagnostics"]
    )
    assert listed.json() == []


@pytest.mark.parametrize("value", [r'"\U00110000"', r'"\uD800"', "2026-13-45"])
async def test_definitions_that_cannot_be_read_say_where(
    app: FastAPI, world: ProjectWorld, value: str
) -> None:
    async with client_for(app, world.editor) as http:
        created = await http.post(
            _url(world), json={"name": "main", "source_yaml": f"version: 1\nnote: {value}\n"}
        )
    assert created.status_code == 422
    assert "line 2" in created.json()["diagnostics"][0]["message"]


async def test_put_with_errors_keeps_the_previous_version(
    app: FastAPI, world: ProjectWorld
) -> None:
    async with client_for(app, world.editor) as http:
        set_id = (await http.post(_url(world), json={"name": "m", "source_yaml": GOOD})).json()[
            "id"
        ]
        put = await http.put(f"/api/v1/definition-sets/{set_id}", json={"source_yaml": BROKEN})
        current = await http.get(f"/api/v1/definition-sets/{set_id}")
    assert put.status_code == 422 and put.json()["diagnostics"]
    assert current.json()["latest"]["version"] == 1


async def test_duplicate_name_conflicts(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.editor) as http:
        await http.post(_url(world), json={"name": "main", "source_yaml": GOOD})
        again = await http.post(_url(world), json={"name": "main", "source_yaml": GOOD})
    assert again.status_code == 409


async def test_validate_with_scan_reports_unmatched_targets(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        without = await http.post(
            "/api/v1/definition-sets/validate", json={"source_yaml": UNMATCHED}
        )
        with_scan = await http.post(
            "/api/v1/definition-sets/validate",
            json={"source_yaml": UNMATCHED, "scan_id": str(scan[0].id)},
        )
        broken = await http.post("/api/v1/definition-sets/validate", json={"source_yaml": BROKEN})
    assert without.status_code == 200 and without.json() == {"valid": True, "diagnostics": []}
    body = with_scan.json()
    assert body["valid"] is True
    assert [d["level"] for d in body["diagnostics"]] == ["warning"]
    assert "aws_instance.missing" in body["diagnostics"][0]["message"]
    assert broken.json()["valid"] is False


async def test_validate_scan_of_other_org_is_hidden(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.other_admin) as http:
        response = await http.post(
            "/api/v1/definition-sets/validate",
            json={"source_yaml": GOOD, "scan_id": str(scan[0].id)},
        )
    assert response.status_code == 404


async def test_definitions_permissions(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.editor) as http:
        set_id = (await http.post(_url(world), json={"name": "m", "source_yaml": GOOD})).json()[
            "id"
        ]
    async with client_for(app, world.viewer) as http:
        read = await http.get(f"/api/v1/definition-sets/{set_id}")
        create = await http.post(_url(world), json={"name": "v", "source_yaml": GOOD})
        put = await http.put(f"/api/v1/definition-sets/{set_id}", json={"source_yaml": GOOD})
    async with client_for(app, world.other_admin) as http:
        hidden = await http.get(f"/api/v1/definition-sets/{set_id}")
        hidden_list = await http.get(_url(world))
    async with client_for(app) as http:
        anonymous = await http.get(_url(world))
        anonymous_validate = await http.post(
            "/api/v1/definition-sets/validate", json={"source_yaml": GOOD}
        )
    assert read.status_code == 200
    assert create.status_code == 403 and put.status_code == 403
    assert hidden.status_code == 404 and hidden_list.status_code == 404
    assert anonymous.status_code == 401 and anonymous_validate.status_code == 401


@pytest.mark.parametrize("settings_overrides", [{"max_definitions_bytes": 1024}])
async def test_definitions_over_size_limit_413(app: FastAPI, world: ProjectWorld) -> None:
    big = GOOD + "#" * 2000 + "\n"
    async with client_for(app, world.editor) as http:
        response = await http.post(_url(world), json={"name": "m", "source_yaml": big})
    assert response.status_code == 413


async def test_list_statement_count_does_not_grow_with_sets(
    app: FastAPI, world: ProjectWorld
) -> None:
    engine = services(app).sessionmaker.kw["bind"]
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    async with client_for(app, world.editor) as http:

        async def count() -> tuple[int, list[dict[str, object]]]:
            statements.clear()
            event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                listed = await http.get(_url(world))
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", record)
            assert listed.status_code == 200, listed.text
            return len(statements), listed.json()

        made = await http.post(_url(world), json={"name": "a", "source_yaml": GOOD})
        assert made.status_code == 201, made.text
        one, _ = await count()
        for name in ("b", "c", "d"):
            made = await http.post(_url(world), json={"name": name, "source_yaml": GOOD})
            changed = GOOD.replace("value: 100", "value: 300")
            put = await http.put(
                f"/api/v1/definition-sets/{made.json()['id']}", json={"source_yaml": changed}
            )
            assert put.status_code == 200, put.text
        four, listed = await count()
    assert [s["name"] for s in listed] == ["a", "b", "c", "d"]
    assert [s["latest"]["version"] for s in listed] == [1, 2, 2, 2]
    assert four == one


async def test_a_save_from_an_older_version_is_refused_and_says_so(
    app: FastAPI, world: ProjectWorld
) -> None:
    async with client_for(app, world.editor) as http:
        url = f"/api/v1/definition-sets/{await _first_set(http, world)}"
        mine, theirs = (GOOD.replace("value: 100", f"value: {n}") for n in (200, 300))
        first = await http.put(url, json={"source_yaml": theirs}, headers={"If-Match": '"1"'})
        late = await http.put(url, json={"source_yaml": mine}, headers={"If-Match": '"1"'})
        assert first.status_code == 200, first.text
        assert late.status_code == 409
        assert (late.json()["code"], late.json()["latest"]) == ("not_latest", 2)
        assert "saved while you edited version 1" in late.json()["detail"]
        assert (await http.get(url)).json()["latest"]["source_yaml"] == theirs
        again = await http.put(url, json={"source_yaml": mine}, headers={"If-Match": '"2"'})
        assert again.json()["latest"]["version"] == 3
        # Clients that do not say which version they edited save as before.
        assert (await http.put(url, json={"source_yaml": theirs})).status_code == 200


async def test_of_two_saves_at_the_same_moment_one_is_told(
    app: FastAPI, world: ProjectWorld
) -> None:
    async with client_for(app, world.editor) as http:
        url = f"/api/v1/definition-sets/{await _first_set(http, world)}"
        answers = await asyncio.gather(
            *(
                http.put(
                    url,
                    json={"source_yaml": GOOD.replace("value: 100", f"value: {n}")},
                    headers={"If-Match": '"1"'},
                )
                for n in range(200, 206)
            )
        )
        assert sorted(a.status_code for a in answers) == [200, 409, 409, 409, 409, 409]
        assert (await http.get(url)).json()["latest"]["version"] == 2


async def _first_set(http: AsyncClient, world: ProjectWorld) -> str:
    made = await http.post(_url(world), json={"name": "main", "source_yaml": GOOD})
    return str(made.json()["id"])
