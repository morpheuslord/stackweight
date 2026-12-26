"""Signing in with a code from a machine, and what the key it gets may do."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp
import pytest
import time_machine
from fastapi import FastAPI
from httpx import AsyncClient
from server_support.actors import Actor, client_for, services
from server_support.history import LOAD, Repo, code, run_jobs, server
from server_support.scans import bearer
from sqlalchemy import select, update

from stackweight_server.auth.tokens import hash_token
from stackweight_server.auth.totp import TotpService
from stackweight_server.db.models import (
    AgentKey,
    AuditEvent,
    DeviceSignIn,
    Organisation,
    OrgMember,
    ProjectGrant,
    User,
)
from stackweight_server.rbac.permissions import OrgRole, ProjectRole
from stackweight_server.services.device import LETTERS


async def _start(
    http: AsyncClient, name: str = "laptop", *, changes: bool = False
) -> dict[str, Any]:
    body_in = {"client_name": name, "allow_changes": changes}
    response = await http.post("/api/v1/auth/device", json=body_in)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _ask(http: AsyncClient, codes: dict[str, Any]) -> Any:
    return await http.post("/api/v1/auth/device/token", json={"device_code": codes["device_code"]})


async def _decide(app: FastAPI, actor: Actor | None, code_: str, **more: Any) -> Any:
    async with client_for(app, actor) as http:
        return await http.post(
            "/api/v1/auth/device/decide", json={"user_code": code_, "approve": True, **more}
        )


async def _signed_in(
    app: FastAPI, actor: Actor | None, name: str = "laptop", *, changes: bool = False
) -> dict[str, Any]:
    async with client_for(app) as machine:
        codes = await _start(machine, name, changes=changes)
        done = await _decide(app, actor, codes["user_code"], allow_changes=changes)
        assert done.status_code == 204, done.text
        answer = await _ask(machine, codes)
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def test_a_machine_signs_in(repo: Repo) -> None:
    app, editor = repo.app, repo.world.editor
    async with client_for(app) as machine:
        codes = await _start(machine, "ada's  laptop\n")
        assert re.fullmatch(f"[{LETTERS}]{{4}}-[{LETTERS}]{{4}}", codes["user_code"])
        assert codes["verify_url"] == "https://sw.test/activate"
        assert (codes["interval"], codes["expires_in"]) == (5, 600)
        waiting = await _ask(machine, codes)
        assert (waiting.status_code, waiting.json()) == (202, {"status": "pending", "interval": 5})
        async with client_for(app, editor) as http:
            typed = codes["user_code"].lower().replace("-", " ")
            seen = await http.post("/api/v1/auth/device/lookup", json={"user_code": typed})
        assert seen.json()["client_name"] == "ada's laptop"
        assert seen.json()["needs_totp"] is False
        decided = await _decide(app, editor, typed, expires_in_days=7)
        assert decided.status_code == 204, decided.text
        got = await _ask(machine, codes)
        assert got.status_code == 200, got.text
        # It is handed out once.
        assert (await _ask(machine, codes)).status_code == 410
    body = got.json()
    assert body["user"] == "editor"
    assert body["scopes"] == ["history.write", "results.read", "scan.submit"]
    left = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6) < left <= timedelta(days=7)
    (project,) = body["projects"]
    assert (project["slug"], project["role"], project["can_push"]) == ("api", "editor", True)
    async with services(app).sessionmaker() as db:
        actions = list((await db.execute(select(AuditEvent.action))).scalars())
    assert actions[-2:] == ["device.approved", "agent_key.created"]


async def test_no_code_or_key_is_stored_as_it_is(repo: Repo) -> None:
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
        await _decide(repo.app, repo.world.editor, codes["user_code"])
        key = (await _ask(machine, codes)).json()["key"]
    async with services(repo.app).sessionmaker() as db:
        attempt = (await db.execute(select(DeviceSignIn))).scalar_one()
        keys = list((await db.execute(select(AgentKey))).scalars())
        events = list((await db.execute(select(AuditEvent.data))).scalars())
    stored = [str(vars(x)) for x in (attempt, *keys)] + [str(events)]
    for secret in (codes["device_code"], codes["user_code"], codes["user_code"].replace("-", "")):
        assert not any(secret in text for text in stored)
    assert not any(key in text for text in stored)
    assert attempt.device_code_hash == hash_token(codes["device_code"])


async def test_a_refused_sign_in(repo: Repo) -> None:
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
        refused = await _decide(repo.app, repo.world.editor, codes["user_code"], approve=False)
        assert refused.status_code == 204
        answer = await _ask(machine, codes)
        assert (answer.status_code, answer.json()["code"]) == (403, "device_refused")
        assert (await _ask(machine, codes)).status_code == 410
        # Nobody can change it afterwards.
        again = await _decide(repo.app, repo.world.editor, codes["user_code"])
        assert again.status_code == 404
    async with services(repo.app).sessionmaker() as db:
        assert list((await db.execute(select(AgentKey.name))).scalars()) == ["ci"]


async def test_codes_end_after_ten_minutes(repo: Repo) -> None:
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
        approved = await _start(machine)
        await _decide(repo.app, repo.world.editor, approved["user_code"])
        async with services(repo.app).sessionmaker() as db:
            await db.execute(
                update(DeviceSignIn).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await db.commit()
        for found in (codes, approved):
            answer = await _ask(machine, found)
            assert (answer.status_code, answer.json()["code"]) == (410, "device_code_ended")
        late = await _decide(repo.app, repo.world.editor, codes["user_code"])
        assert (late.status_code, late.json()["code"]) == (404, "device_code_unknown")
        unknown = await _ask(machine, {"device_code": "x" * 43})
        assert unknown.status_code == 410


async def test_only_a_signed_in_person_decides(repo: Repo) -> None:
    key = await _signed_in(repo.app, repo.world.editor)
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
    assert (await _decide(repo.app, None, codes["user_code"])).status_code == 401
    body = {"user_code": codes["user_code"], "approve": True}
    for token in (repo.token, key["key"]):
        async with bearer(repo.app, token) as http:
            for path in ("decide", "lookup"):
                sent = body if path == "decide" else {"user_code": codes["user_code"]}
                refused = await http.post(f"/api/v1/auth/device/{path}", json=sent)
                assert (refused.status_code, refused.json()["code"]) == (
                    403,
                    "agent_key_not_allowed",
                )
    assert repo.world.editor is not None
    forged = Actor(repo.world.editor.user, repo.world.editor.token, "wrong")
    async with client_for(repo.app, forged) as http:
        no_csrf = await http.post("/api/v1/auth/device/decide", json=body)
    assert no_csrf.status_code == 403


async def _enrol(app: FastAPI, actor: Actor) -> str:
    svc = services(app)
    async with svc.sessionmaker() as db:
        user = await db.get(User, actor.id)
        assert user is not None
        totp = TotpService(db, svc.secret_box, svc.redis)
        uri, _ = await totp.begin_enrolment(user)
        user.totp_enabled = True
        await db.commit()
    return pyotp.parse_uri(uri).secret


async def test_approving_needs_the_second_factor(repo: Repo) -> None:
    editor = repo.world.editor
    assert editor is not None
    secret = await _enrol(repo.app, editor)
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
        without = await _decide(repo.app, editor, codes["user_code"])
        assert (without.status_code, without.json()["code"]) == (403, "totp_required")
        wrong = await _decide(repo.app, editor, codes["user_code"], totp_code="000000")
        assert (wrong.status_code, wrong.json()["code"]) == (403, "totp_invalid")
        assert (await _ask(machine, codes)).status_code == 202
        now = pyotp.TOTP(secret).now()
        right = await _decide(repo.app, editor, codes["user_code"], totp_code=now)
        assert right.status_code == 204, right.text
        # The same code does not approve another machine.
        second = await _start(machine)
        replayed = await _decide(repo.app, editor, second["user_code"], totp_code=now)
        assert replayed.json()["code"] == "totp_invalid"
        # Refusing needs none.
        refused = await _decide(repo.app, editor, second["user_code"], approve=False)
        assert refused.status_code == 204


async def test_short_codes_cannot_be_guessed(repo: Repo) -> None:
    async with client_for(repo.app, repo.world.editor) as http:
        statuses = [
            (
                await http.post("/api/v1/auth/device/lookup", json={"user_code": "BCDF-BCDF"})
            ).status_code
            for _ in range(21)
        ]
    assert statuses == [404] * 20 + [429]


async def test_starting_and_asking_are_limited(repo: Repo) -> None:
    async with client_for(repo.app) as machine:
        codes = await _start(machine)
        answers = [await _ask(machine, codes) for _ in range(21)]
        assert [a.status_code for a in answers] == [202] * 20 + [429]
        assert int(answers[-1].headers["Retry-After"]) >= 1
        for _ in range(19):
            await _start(machine)
        more = await machine.post("/api/v1/auth/device", json={"client_name": "x"})
        assert more.status_code == 429
        assert (
            await machine.post("/api/v1/auth/device", json={"client_name": ""})
        ).status_code == (422)


async def test_what_a_personal_key_may_do(repo: Repo) -> None:
    await repo.commit(code(server()))
    key = (await _signed_in(repo.app, repo.world.editor))["key"]
    pushed = await repo.push(code(server(size="t3.small")), token=key, load_yaml=LOAD)
    assert pushed.status_code == 202, pushed.text
    assert pushed.json()["author"] == {"name": "editor", "kind": "user"}
    await run_jobs(repo.app)
    async with bearer(repo.app, key) as http:
        assert (await http.get(repo.url("history"))).status_code == 200
        me = (await http.get("/api/v1/agent/whoami")).json()
        assert (me["project_id"], me["user"], me["key_name"]) == (None, "editor", "laptop")
        # No scope is about any of these, so the key cannot, although the person can.
        for method, path, body in (
            ("DELETE", f"/api/v1/scans/{pushed.json()['id']}", None),
            ("POST", repo.url("definition-sets"), {"name": "x", "source_yaml": LOAD}),
            ("GET", "/api/v1/orgs", None),
            ("GET", f"/api/v1/orgs/{repo.world.org.id}", None),
            ("GET", f"/api/v1/orgs/{repo.world.org.id}/projects", None),
            ("PUT", repo.url("tags/live"), {"scan": "main"}),
            ("GET", repo.url("agent-keys"), None),
            ("GET", "/api/v1/auth/agent-keys", None),
            ("GET", "/api/v1/auth/me", None),
        ):
            refused = await http.request(method, path, json=body)
            assert refused.status_code in (403, 404), (method, path, refused.text)


@pytest.mark.parametrize(
    ("who", "status", "code_"),
    [("viewer", 403, None), ("member", 404, None), ("other_admin", 404, None)],
)
async def test_a_personal_key_never_gives_more_than_its_person_has(
    repo: Repo, who: str, status: int, code_: str | None
) -> None:
    issued = await _signed_in(repo.app, getattr(repo.world, who))
    assert [p["can_push"] for p in issued["projects"]] == ([False] if who == "viewer" else [])
    refused = await repo.push(code(server()), token=issued["key"])
    assert refused.status_code == status
    assert refused.json().get("code") == code_


async def test_a_personal_key_loses_what_its_person_loses(repo: Repo) -> None:
    app, editor = repo.app, repo.world.editor
    assert editor is not None
    key = (await _signed_in(app, editor))["key"]
    async with bearer(app, key) as http:
        assert (await http.get(repo.url("history"))).status_code == 200
        async with services(app).sessionmaker() as db:
            org = await db.get(Organisation, repo.world.org.id)
            assert org is not None
            org.settings = {"require_mfa": True}
            await db.commit()
        blocked = await http.get(repo.url("history"))
        assert blocked.json()["code"] == "mfa_enrolment_required"
        assert (await http.get("/api/v1/agent/projects")).json() == []
        async with services(app).sessionmaker() as db:
            org = await db.get(Organisation, repo.world.org.id)
            assert org is not None
            org.settings = {}
            for grant in (await db.execute(select(ProjectGrant))).scalars():
                if grant.subject_id == editor.id:
                    await db.delete(grant)
            await db.commit()
        assert (await http.get(repo.url("history"))).status_code == 404
        async with services(app).sessionmaker() as db:
            await db.execute(
                update(User).where(User.id == editor.id).values(disabled_at=datetime.now(UTC))
            )
            await db.commit()
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401


async def test_personal_keys_are_listed_and_revoked(repo: Repo) -> None:
    app = repo.app
    first = await _signed_in(app, repo.world.editor, "laptop")
    second = await _signed_in(app, repo.world.editor, "desk")
    async with client_for(app, repo.world.editor) as http:
        listed = (await http.get("/api/v1/auth/agent-keys")).json()
        assert [(k["name"], k["personal"]) for k in listed] == [("desk", True), ("laptop", True)]
        assert "key" not in listed[0]
        assert "token" not in listed[0]
        url = f"/api/v1/auth/agent-keys/{first['key_id']}"
        assert (await http.delete(url)).status_code == 204
    async with bearer(app, first["key"]) as http:
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401
    async with client_for(app, repo.world.viewer) as http:
        other = await http.delete(f"/api/v1/auth/agent-keys/{second['key_id']}")
        assert other.status_code == 404
        assert (await http.get("/api/v1/auth/agent-keys")).json() == []
    # A key signs itself out, and touches no other.
    third = await _signed_in(app, repo.world.editor, "bench")
    async with bearer(app, second["key"]) as http:
        mine = await http.delete(f"/api/v1/auth/agent-keys/{third['key_id']}")
        assert mine.status_code == 404
        itself = await http.delete(f"/api/v1/auth/agent-keys/{second['key_id']}")
        assert itself.status_code == 204
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401


async def test_maintainers_see_the_personal_keys_that_push(repo: Repo) -> None:
    issued = await _signed_in(repo.app, repo.world.editor)
    path = repo.url("agent-keys")
    async with client_for(repo.app, repo.world.maintainer) as http:
        assert [k["name"] for k in (await http.get(path)).json()] == ["ci"]
        hidden = await http.delete(f"{path}/{issued['key_id']}")
        assert hidden.status_code == 404
        await repo.push(code(server()), token=issued["key"])
        assert [k["name"] for k in (await http.get(path)).json()] == ["ci", "laptop"]
        refused = await http.delete(f"{path}/{issued['key_id']}")
        assert (refused.status_code, refused.json()["code"]) == (403, "personal_key")


async def test_a_terminal_may_change_projects_once_its_person_said_so(repo: Repo) -> None:
    """The right is asked for, allowed, checked against today's role, listed and taken back."""
    app, maintainer = repo.app, repo.world.maintainer
    assert maintainer is not None
    await repo.commit(code(server()))
    async with client_for(app) as machine, client_for(app, maintainer) as person:
        plain = await _start(machine)
        look = await person.post(
            "/api/v1/auth/device/lookup", json={"user_code": plain["user_code"]}
        )
        assert (look.json()["asks_changes"], look.json()["may_change"]) == (False, False)
        unasked = await _decide(app, maintainer, plain["user_code"], allow_changes=True)
        assert (unasked.status_code, unasked.json()["code"]) == (422, "changes_not_asked")
        asking = await _start(machine, changes=True)
        look = await person.post(
            "/api/v1/auth/device/lookup", json={"user_code": asking["user_code"]}
        )
        assert (look.json()["asks_changes"], look.json()["may_change"]) == (True, True)
    async with client_for(app, repo.world.editor) as person:
        look = await person.post(
            "/api/v1/auth/device/lookup", json={"user_code": asking["user_code"]}
        )
        assert (look.json()["asks_changes"], look.json()["may_change"]) == (True, False)
    refused = await _decide(app, repo.world.editor, asking["user_code"], allow_changes=True)
    assert (refused.status_code, refused.json()["code"]) == (403, "changes_not_allowed")

    issued = await _signed_in(app, maintainer, "desk", changes=True)
    assert "project.settings" in issued["scopes"]
    project = f"/api/v1/projects/{repo.project.id}"
    async with bearer(app, issued["key"]) as http:
        assert (await http.patch(project, json={"name": "Photo shop"})).status_code == 200
        assert (await http.put(repo.url("tags/live"), json={"scan": "main"})).status_code == 200
        # Nothing else comes with it.
        assert (await http.delete(project)).status_code == 403
        assert (await http.put(repo.url("grants"), json=[])).status_code == 403
        assert (await http.get(repo.url("agent-keys"))).status_code == 403
        # Alerts send to addresses outside, so a key can't say where to.
        hook = {"kind": "webhook", "name": "Ops", "url": "https://hooks.example.com/a"}
        added = await http.post(repo.url("alerts/channels"), json=hook)
        assert (added.status_code, added.json()["code"]) == (403, "agent_key_not_allowed")
        # What the person may not do any more, the terminal may not either.
        await _role(repo, maintainer, ProjectRole.EDITOR)
        demoted = await http.patch(project, json={"name": "x"})
        assert demoted.status_code == 403
        assert demoted.json().get("code") != "agent_key_scope_missing"
        async with client_for(app, repo.world.admin) as admin:
            assert issued["key_id"] not in {
                k["id"] for k in (await admin.get(repo.url("agent-keys"))).json()
            }
        await _role(repo, maintainer, ProjectRole.MAINTAINER)
        assert (await http.patch(project, json={"name": "Shop"})).status_code == 200
        url = f"{repo.url('agent-keys')}/{issued['key_id']}/changes"
        async with client_for(app, repo.world.editor) as editor:
            assert (await editor.delete(url)).status_code == 403
        async with client_for(app, repo.world.admin) as admin:
            (listed,) = [
                k for k in (await admin.get(repo.url("agent-keys"))).json() if k["personal"]
            ]
            assert (listed["id"], "project.settings" in listed["scopes"]) == (
                issued["key_id"],
                True,
            )
            assert (await admin.delete(url)).status_code == 204
            assert (await admin.delete(url)).status_code == 404
        stopped = await http.patch(project, json={"name": "x"})
        assert (stopped.status_code, stopped.json()["code"]) == (403, "agent_key_scope_missing")
        assert (await http.get(repo.url("history"))).status_code == 200


async def test_a_projects_key_never_changes_the_project(repo: Repo) -> None:
    body = {"name": "ci-2", "scopes": ["scan.submit", "project.settings"]}
    async with client_for(repo.app, repo.world.maintainer) as http:
        refused = await http.post(repo.url("agent-keys"), json=body)
    assert refused.status_code == 422
    assert "stackweight login --allow-changes" in refused.text


async def _role(repo: Repo, actor: Actor, role: ProjectRole) -> None:
    async with services(repo.app).sessionmaker() as db:
        await db.execute(
            update(ProjectGrant).where(ProjectGrant.subject_id == actor.user.id).values(role=role)
        )
        await db.commit()


async def test_projects_from_the_agent(repo: Repo) -> None:
    app = repo.app
    await repo.commit(code(server()))
    admin = (await _signed_in(app, repo.world.admin))["key"]
    async with bearer(app, admin) as http:
        made = await http.post("/api/v1/agent/projects", json={"name": "Photo Shop!"})
        assert made.status_code == 201, made.text
        assert (made.json()["slug"], made.json()["can_push"]) == ("photo-shop", True)
        again = await http.post("/api/v1/agent/projects", json={"name": "Photo shop"})
        assert again.json()["slug"] == "photo-shop-2"
        taken = await http.post("/api/v1/agent/projects", json={"name": "x", "slug": "api"})
        assert taken.status_code == 409
        listed = (await http.get("/api/v1/agent/projects")).json()
        assert {p["slug"]: bool(p["head"]) for p in listed} == {
            "api": True,
            "photo-shop": False,
            "photo-shop-2": False,
        }
    async with repo.agent() as http:
        own = (await http.get("/api/v1/agent/projects")).json()
        assert [p["slug"] for p in own] == ["api"]
        refused = await http.post("/api/v1/agent/projects", json={"name": "x"})
        assert (refused.status_code, refused.json()["code"]) == (403, "personal_key_required")
    member = (await _signed_in(app, repo.world.editor))["key"]
    async with bearer(app, member) as http:
        refused = await http.post("/api/v1/agent/projects", json={"name": "x"})
        assert (refused.status_code, refused.json()["code"]) == (403, "project_create_not_allowed")
        elsewhere = await http.post(
            "/api/v1/agent/projects",
            json={"name": "x", "org_id": str(repo.world.other_org.id)},
        )
        assert elsewhere.status_code == 403


async def test_a_new_project_with_several_organisations_needs_a_choice(repo: Repo) -> None:
    async with services(repo.app).sessionmaker() as db:
        assert repo.world.admin is not None
        db.add(
            OrgMember(
                org_id=repo.world.other_org.id, user_id=repo.world.admin.id, role=OrgRole.ADMIN
            )
        )
        await db.commit()
    key = (await _signed_in(repo.app, repo.world.admin))["key"]
    async with bearer(repo.app, key) as http:
        which = await http.post("/api/v1/agent/projects", json={"name": "x"})
        assert (which.status_code, which.json()["code"]) == (422, "org_required")
        assert [o["slug"] for o in which.json()["orgs"]] == ["acme", "other"]
        chosen = await http.post(
            "/api/v1/agent/projects", json={"name": "x", "org_id": which.json()["orgs"][1]["id"]}
        )
        assert chosen.json()["org"]["slug"] == "other"


async def test_old_attempts_are_swept_away(repo: Repo) -> None:
    async with client_for(repo.app) as machine:
        await _start(machine)
        with time_machine.travel(datetime.now(UTC) + timedelta(days=2), tick=False):
            await _start(machine)
    async with services(repo.app).sessionmaker() as db:
        assert len(list((await db.execute(select(DeviceSignIn))).scalars())) == 1
