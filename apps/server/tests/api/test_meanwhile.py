"""What a request answers when others change things under it, or a service it needs is away."""

import socket
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import PostgresDsn, RedisDsn
from server_support.actors import BASE_URL, client_for, services
from server_support.world import build_project_world, build_world
from sqlalchemy import delete

from stackweight_server.auth.cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from stackweight_server.db.models import AlertRule, OrgMember, Team
from stackweight_server.main import create_app
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.settings import Settings


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_team_deleted_while_somebody_joins_is_a_conflict(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        team = (await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "ops"})).json()
        found = OrgRepository.get_member

        async def and_delete(
            self: OrgRepository, org_id: uuid.UUID, user_id: uuid.UUID
        ) -> OrgMember | None:
            member = await found(self, org_id, user_id)
            if user_id == world.member.id:
                async with services(app).sessionmaker() as other:
                    await other.execute(delete(Team).where(Team.id == uuid.UUID(team["id"])))
                    await other.commit()
            return member

        monkeypatch.setattr(OrgRepository, "get_member", and_delete)
        answer = await http.put(f"/api/v1/teams/{team['id']}/members/{world.member.id}")
    assert answer.status_code == 409
    assert answer.json()["code"] == "changed_meanwhile"


async def test_alert_deleted_while_it_is_changed_is_a_conflict(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await build_project_world(app)
    assert world.maintainer is not None and world.project is not None

    async def and_delete(*_: object) -> None:
        async with services(app).sessionmaker() as other:
            await other.execute(delete(AlertRule))
            await other.commit()

    async with client_for(app, world.maintainer) as http:
        made = await http.post(
            f"/api/v1/projects/{world.project.id}/alerts/rules",
            json={"kind": "budget", "amount": "5"},
        )
        monkeypatch.setattr("stackweight_server.services.alerts.look_quietly", and_delete)
        answer = await http.patch(
            f"/api/v1/alert-rules/{made.json()['id']}", json={"enabled": False}
        )
    assert answer.status_code == 409
    assert answer.json()["code"] == "changed_meanwhile"


@pytest.mark.parametrize("missing", ["database", "job queue"])
async def test_a_service_that_is_away_is_named_and_can_be_retried(
    settings: Settings, missing: str
) -> None:
    port = _closed_port()
    url = (
        {"database_url": PostgresDsn(f"postgresql://sw:pw@127.0.0.1:{port}/sw")}
        if missing == "database"
        else {"redis_url": RedisDsn(f"redis://127.0.0.1:{port}/0")}
    )
    app = create_app(settings.model_copy(update=url))
    async with app.router.lifespan_context(app):
        cookies = {SESSION_COOKIE: "x", CSRF_COOKIE: "y"}
        if missing == "database":
            token, data = await services(app).sessions.create(uuid.uuid4(), "", "")
            cookies = {SESSION_COOKIE: token, CSRF_COOKIE: data.csrf_token}
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(
            transport=transport,
            base_url=BASE_URL,
            cookies=cookies,
            headers={CSRF_HEADER: cookies[CSRF_COOKIE]},
        ) as http:
            answer = await http.get("/api/v1/auth/me")
    assert answer.status_code == 503
    body = answer.json()
    assert body["detail"].startswith(f"The server cannot reach its {missing} at the moment.")
    assert body["retryable"] is True
    assert answer.headers["retry-after"] == "5"
