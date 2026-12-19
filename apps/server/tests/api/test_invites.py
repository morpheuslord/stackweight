from datetime import UTC, datetime, timedelta

import time_machine
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.world import World, build_world

from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository


class RecordingMailer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    @property
    def enabled(self) -> bool:
        return True

    async def send(self, to: str, subject: str, body: str) -> bool:
        self.sent.append((to, subject, body))
        return True


async def _invite(app: FastAPI, world: World, email: str = "new@example.com") -> dict:  # type: ignore[type-arg]
    async with client_for(app, world.admin) as http:
        response = await http.post(
            f"/api/v1/orgs/{world.org.id}/invites", json={"email": email, "role": "member"}
        )
    assert response.status_code == 201, response.text
    body: dict = response.json()  # type: ignore[type-arg]
    return body


def _token(link: str) -> str:
    return link.rsplit("/", 1)[1]


async def test_invite_link_returned_without_smtp(app: FastAPI) -> None:
    world = await build_world(app)
    body = await _invite(app, world)
    assert body["emailed"] is False
    assert body["link"].startswith("https://sw.test/invite/")
    assert body["invite"]["email"] == "new@example.com"
    async with client_for(app, world.admin) as http:
        pending = (await http.get(f"/api/v1/orgs/{world.org.id}/invites")).json()
    assert [p["id"] for p in pending] == [body["invite"]["id"]]
    assert "token" not in str(pending)


async def test_invite_email_sent_when_smtp_configured(app: FastAPI) -> None:
    world = await build_world(app)
    mailer = RecordingMailer()
    services(app).mailer = mailer
    body = await _invite(app, world)
    assert body["emailed"] is True
    assert body["link"] is None
    [(to, subject, text)] = mailer.sent
    assert to == "new@example.com"
    assert "Acme" in subject
    assert "https://sw.test/invite/" in text


async def test_new_person_accepts_with_password(app: FastAPI) -> None:
    world = await build_world(app)
    token = _token((await _invite(app, world))["link"])
    async with client_for(app) as http:
        no_password = await http.post(f"/api/v1/invites/{token}/accept")
        assert no_password.status_code == 422
        accepted = await http.post(
            f"/api/v1/invites/{token}/accept",
            json={"password": "a long new password", "display_name": "New Person"},
        )
        assert accepted.status_code == 200, accepted.text
        body = accepted.json()
        assert body["org_id"] == str(world.org.id) and body["role"] == "member"
        assert body["session"]["user"]["email"] == "new@example.com"
        assert (await http.get("/api/v1/auth/me")).status_code == 200
        assert (await http.get(f"/api/v1/orgs/{world.org.id}")).status_code == 200


async def test_invite_single_use(app: FastAPI) -> None:
    world = await build_world(app)
    token = _token((await _invite(app, world, "member2@example.com"))["link"])
    invitee = await make_actor(app, "member2@example.com")
    async with client_for(app, invitee) as http:
        first = await http.post(f"/api/v1/invites/{token}/accept")
        assert first.status_code == 200, first.text
        assert first.json()["session"] is None
        again = await http.post(f"/api/v1/invites/{token}/accept")
        assert again.status_code == 404
    async with services(app).sessionmaker() as db:
        member = await OrgRepository(db).get_member(world.org.id, invitee.id)
        assert member is not None and member.role is OrgRole.MEMBER


async def test_invite_expires_after_7_days(app: FastAPI) -> None:
    world = await build_world(app)
    token = _token((await _invite(app, world))["link"])
    with time_machine.travel(datetime.now(UTC) + timedelta(days=7, minutes=1)):
        async with client_for(app) as http:
            late = await http.post(
                f"/api/v1/invites/{token}/accept", json={"password": "a long new password"}
            )
    assert late.status_code == 404


async def test_invite_for_another_email_refused(app: FastAPI) -> None:
    world = await build_world(app)
    token = _token((await _invite(app, world, "someone@example.com"))["link"])
    async with client_for(app, world.stranger) as http:
        wrong = await http.post(f"/api/v1/invites/{token}/accept")
        assert wrong.status_code == 403
        assert wrong.json()["code"] == "invite_email_mismatch"


async def test_existing_account_must_sign_in_to_accept(app: FastAPI) -> None:
    world = await build_world(app)
    token = _token((await _invite(app, world, "stranger@example.com"))["link"])
    async with client_for(app) as http:
        anonymous = await http.post(
            f"/api/v1/invites/{token}/accept", json={"password": "a long new password"}
        )
        assert anonymous.status_code == 409
        assert anonymous.json()["code"] == "sign_in_to_accept"


async def test_invite_for_member_conflicts_and_withdraw(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        dup = await http.post(
            f"/api/v1/orgs/{world.org.id}/invites", json={"email": "MEMBER@example.com"}
        )
        assert dup.status_code == 409
    body = await _invite(app, world)
    async with client_for(app, world.admin) as http:
        gone = await http.delete(f"/api/v1/orgs/{world.org.id}/invites/{body['invite']['id']}")
        assert gone.status_code == 204
        again = await http.delete(f"/api/v1/orgs/{world.org.id}/invites/{body['invite']['id']}")
        assert again.status_code == 404
    async with client_for(app) as http:
        late = await http.post(
            f"/api/v1/invites/{_token(body['link'])}/accept",
            json={"password": "a long new password"},
        )
        assert late.status_code == 404


async def test_invite_acceptance_rate_limited(app: FastAPI) -> None:
    async with client_for(app) as http:
        codes = [
            (await http.post(f"/api/v1/invites/{'x' * 43}/accept")).status_code for _ in range(21)
        ]
    assert codes[:20] == [404] * 20
    assert codes[20] == 429
