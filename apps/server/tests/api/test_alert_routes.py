"""Who may set up alerts, what is refused, and what is written to the audit log."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from server_support.actors import Actor, client_for, services
from server_support.scans import agent_token, bearer
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent
from stackweight_server.rbac.permissions import AgentKeyScope

HOOK = {"kind": "webhook", "name": "Ops", "url": "https://hooks.example.com/a/s3cr3t"}
BUDGET = {"kind": "budget", "amount": "100"}


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


async def call(
    app: FastAPI, who: Actor | None, method: str, path: str, body: object = None
) -> tuple[int, Any]:
    async with client_for(app, who) as http:
        response = await http.request(method, f"/api/v1/{path}", json=body)
    return response.status_code, response.json() if response.content else None


async def test_only_maintainers_set_alerts_up(app: FastAPI, world: ProjectWorld) -> None:
    assert world.project is not None
    home = f"projects/{world.project.id}/alerts"
    _, rule = await call(app, world.maintainer, "POST", f"{home}/rules", BUDGET)
    _, made = await call(app, world.maintainer, "POST", f"{home}/channels", HOOK)
    writes = [
        ("POST", f"{home}/rules", BUDGET),
        ("POST", f"{home}/channels", HOOK),
        ("PATCH", f"alert-rules/{rule['id']}", {"enabled": False}),
        ("PATCH", f"alert-channels/{made['channel']['id']}", {"enabled": False}),
        ("POST", f"alert-channels/{made['channel']['id']}/test", None),
        ("DELETE", f"alert-rules/{rule['id']}", None),
        ("DELETE", f"alert-channels/{made['channel']['id']}", None),
    ]
    for who, status in ((None, 401), (world.editor, 403), (world.stranger, 404)):
        for method, path, body in writes:
            assert (await call(app, who, method, path, body))[0] == status, (path, status)
    for path in (home, f"{home}/history"):
        assert (await call(app, None, "GET", path))[0] == 401
        assert (await call(app, world.other_admin, "GET", path))[0] == 404
        assert (await call(app, world.viewer, "GET", path))[0] == 200
    _, seen = await call(app, world.viewer, "GET", home)
    assert (seen["channels"], seen["can_change"], len(seen["rules"])) == (None, False, 1)
    _, seen = await call(app, world.maintainer, "GET", home)
    assert [c["host"] for c in seen["channels"]] == ["hooks.example.com"]
    assert seen["mail"] is False


async def test_a_key_reads_alerts_and_changes_none(app: FastAPI, world: ProjectWorld) -> None:
    assert world.project is not None
    token = await agent_token(app, world.project, (AgentKeyScope.RESULTS_READ,))
    home = f"/api/v1/projects/{world.project.id}/alerts"
    async with bearer(app, token) as http:
        assert (await http.get(home)).json()["channels"] is None
        assert (await http.post(f"{home}/rules", json=BUDGET)).status_code == 403


@pytest.mark.parametrize(
    ("path", "body", "code"),
    [
        ("rules", {"kind": "budget"}, "amount_needed"),
        ("rules", {"kind": "budget", "amount": "5", "percent": True}, "no_percent"),
        ("rules", {"kind": "budget", "amount": "0"}, None),
        ("rules", {"kind": "budget", "amount": "NaN"}, None),
        ("rules", {"kind": "weather"}, None),
        ("channels", {"kind": "email", "name": "Us"}, "no_address"),
        ("channels", {"kind": "email", "name": "Us", "emails": ["x@evil.test"]}, "not_a_member"),
        ("channels", {"kind": "slack", "name": "Us"}, "no_address"),
        ("channels", HOOK | {"url": "http://hooks.example.com"}, "bad_address"),
        ("channels", HOOK | {"url": "https://169.254.169.254/latest"}, "bad_address"),
        ("channels", HOOK | {"url": "https://redis:6379/"}, "bad_address"),
        ("channels", HOOK | {"name": "  "}, None),
    ],
)
async def test_what_is_refused(
    app: FastAPI, world: ProjectWorld, path: str, body: dict[str, Any], code: str | None
) -> None:
    assert world.project is not None
    url = f"projects/{world.project.id}/alerts/{path}"
    status, problem = await call(app, world.maintainer, "POST", url, body)
    assert status == 422
    assert problem.get("code") == code


async def test_there_is_a_most(app: FastAPI, world: ProjectWorld) -> None:
    assert world.project is not None
    home = f"projects/{world.project.id}/alerts"
    budgets = [BUDGET | {"amount": str(amount)} for amount in range(1, 22)]
    for path, bodies, most in (("rules", budgets, 20), ("channels", [HOOK] * 11, 10)):
        codes = [
            (await call(app, world.maintainer, "POST", f"{home}/{path}", body))[0]
            for body in bodies
        ]
        assert codes == [201] * most + [409]


async def test_a_channel_is_changed_without_showing_it(app: FastAPI, world: ProjectWorld) -> None:
    assert world.project is not None
    home = f"projects/{world.project.id}/alerts"
    _, made = await call(app, world.maintainer, "POST", f"{home}/channels", HOOK)
    path = f"alert-channels/{made['channel']['id']}"
    status, kept = await call(app, world.maintainer, "PATCH", path, {"name": "On call"})
    assert (status, kept["channel"]["name"], kept["signing_key"]) == (200, "On call", None)
    _, fresh = await call(app, world.maintainer, "PATCH", path, {"new_signing_key": True})
    assert fresh["signing_key"] not in (None, made["signing_key"])
    status, problem = await call(app, world.maintainer, "PATCH", path, {"emails": ["a@b.c"]})
    assert (status, problem["code"]) == (422, "wrong_kind")
    assert (await call(app, world.maintainer, "DELETE", path))[0] == 204
    assert (await call(app, world.maintainer, "DELETE", path))[0] == 404
    async with services(app).sessionmaker() as db:
        events = (await db.execute(select(AuditEvent))).scalars().all()
    told = [e for e in events if e.action.startswith("alert_channel.")]
    assert [e.action.split(".")[1] for e in told] == ["created", "updated", "updated", "deleted"]
    assert "s3cr3t" not in "".join(str(e.data) for e in told)
    assert fresh["signing_key"] not in "".join(str(e.data) for e in told)
