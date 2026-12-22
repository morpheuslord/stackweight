import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, make_user, services
from sqlalchemy import select, update
from typer.testing import CliRunner

from stackweight_server.auth.tokens import hash_token
from stackweight_server.cli import app as cli_app
from stackweight_server.db.models import AuditEvent, PasswordResetToken, User
from stackweight_server.settings import MailProvider, Settings

OLD = "correct horse battery staple"
NEW = "a brand new long password"
REQUEST = "/api/v1/auth/password-reset/request"
CONFIRM = "/api/v1/auth/password-reset/confirm"
CHECK = "/api/v1/auth/password-reset/check"
_LINK = re.compile(r"https://sw\.test/reset-password\?token=([A-Za-z0-9_-]+)")


@dataclass
class FakeMailer:
    """Keeps messages instead of sending them."""

    sent: list[tuple[str, str, str]] = field(default_factory=list)
    provider: MailProvider = "smtp"
    enabled: bool = True

    async def deliver(self, to: str, subject: str, body: str, *, html: str | None = None) -> None:
        self.sent.append((to, subject, body))

    async def send(self, to: str, subject: str, body: str, *, html: str | None = None) -> bool:
        await self.deliver(to, subject, body, html=html)
        return True

    def token_for(self, to: str) -> str:
        bodies = [body for address, _, body in self.sent if address == to]
        match = _LINK.search(bodies[-1])
        assert match is not None
        return match.group(1)


@pytest.fixture
def mailer(app: FastAPI) -> FakeMailer:
    fake = FakeMailer()
    services(app).mailer = fake
    return fake


async def _rows(app: FastAPI) -> list[PasswordResetToken]:
    async with services(app).sessionmaker() as db:
        return list((await db.execute(select(PasswordResetToken))).scalars())


async def _actions(app: FastAPI) -> list[str]:
    async with services(app).sessionmaker() as db:
        query = select(AuditEvent.action).order_by(AuditEvent.at, AuditEvent.id)
        return list((await db.execute(query)).scalars())


async def test_same_answer_for_every_address(app: FastAPI, mailer: FakeMailer) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    await make_user(app, "sso@example.com")
    disabled = await make_user(app, "gone@example.com", password=OLD)
    async with services(app).sessionmaker() as db:
        await db.execute(
            update(User).where(User.id == disabled.id).values(disabled_at=datetime.now(UTC))
        )
        await db.commit()
    answers = []
    async with client_for(app) as http:
        for email in (
            "ADA@example.com",
            "nobody@example.com",
            "sso@example.com",
            "gone@example.com",
        ):
            response = await http.post(REQUEST, json={"email": email})
            answers.append(
                (response.status_code, response.json(), "set-cookie" in response.headers)
            )
    assert all(answer == answers[0] for answer in answers)
    assert answers[0][0] == 202
    assert [to for to, _, _ in mailer.sent] == ["ada@example.com"]
    assert len(await _rows(app)) == 1
    assert await _actions(app) == ["password_reset.requested"]


async def test_token_is_hashed_at_rest(app: FastAPI, mailer: FakeMailer) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    async with client_for(app) as http:
        await http.post(REQUEST, json={"email": "ada@example.com"})
    token = mailer.token_for("ada@example.com")
    [row] = await _rows(app)
    assert len(token) >= 43
    assert row.token_hash == hash_token(token) and row.token_hash != token
    assert row.requested_ip == "127.0.0.1"
    assert timedelta(minutes=29) < row.expires_at - datetime.now(UTC) <= timedelta(minutes=30)


async def test_reset_sets_password_ends_sessions_keeps_totp(
    app: FastAPI, mailer: FakeMailer
) -> None:
    user = await make_user(app, "ada@example.com", password=OLD)
    actor = await make_actor(app, "other@example.com")
    async with services(app).sessionmaker() as db:
        await db.execute(update(User).where(User.id == user.id).values(totp_enabled=True))
        await db.commit()
    signed_in = await services(app).sessions.create(user.id, "127.0.0.1", "pytest")
    async with client_for(app) as http:
        await http.post(REQUEST, json={"email": "ada@example.com"})
        token = mailer.token_for("ada@example.com")
        assert (await http.post(CHECK, json={"token": token})).status_code == 204
        done = await http.post(CONFIRM, json={"token": token, "new_password": NEW})
        assert done.status_code == 204, done.text
        assert "set-cookie" not in done.headers
        old = await http.post("/api/v1/auth/login", json={"email": user.email, "password": OLD})
        new = await http.post("/api/v1/auth/login", json={"email": user.email, "password": NEW})
        again = await http.post(CONFIRM, json={"token": token, "new_password": NEW + "!"})
        checked = await http.post(CHECK, json={"token": token})
    assert await services(app).sessions.get(signed_in[0]) is None
    assert await services(app).sessions.get(actor.token) is not None
    assert old.status_code == 401
    assert new.status_code == 200 and new.json()["mfa_required"] is True
    assert again.status_code == checked.status_code == 400
    assert again.json()["code"] == "reset_token_invalid"
    [row] = await _rows(app)
    assert row.used_at is not None
    assert await _actions(app) == ["password_reset.requested", "password_reset.completed"]


async def test_new_request_replaces_older_link(app: FastAPI, mailer: FakeMailer) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    async with client_for(app) as http:
        await http.post(REQUEST, json={"email": "ada@example.com"})
        first = mailer.token_for("ada@example.com")
        await http.post(REQUEST, json={"email": "ada@example.com"})
        second = mailer.token_for("ada@example.com")
        stale = await http.post(CONFIRM, json={"token": first, "new_password": NEW})
        fresh = await http.post(CONFIRM, json={"token": second, "new_password": NEW})
    assert first != second
    assert stale.status_code == 400 and fresh.status_code == 204


async def test_expired_link_is_refused(app: FastAPI, mailer: FakeMailer) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    async with client_for(app) as http:
        await http.post(REQUEST, json={"email": "ada@example.com"})
        token = mailer.token_for("ada@example.com")
        async with services(app).sessionmaker() as db:
            await db.execute(
                update(PasswordResetToken).values(
                    expires_at=datetime.now(UTC) - timedelta(seconds=1)
                )
            )
            await db.commit()
        expired = await http.post(CONFIRM, json={"token": token, "new_password": NEW})
        unknown = await http.post(CONFIRM, json={"token": "x" * 43, "new_password": NEW})
    assert expired.status_code == unknown.status_code == 400
    assert expired.json()["detail"] == unknown.json()["detail"]


async def test_password_policy_applies(app: FastAPI, mailer: FakeMailer) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    async with client_for(app) as http:
        await http.post(REQUEST, json={"email": "ada@example.com"})
        token = mailer.token_for("ada@example.com")
        short = await http.post(CONFIRM, json={"token": token, "new_password": "short"})
    assert short.status_code == 422
    [row] = await _rows(app)
    assert row.used_at is None


async def test_request_rate_limits(app: FastAPI, mailer: FakeMailer) -> None:
    async with client_for(app) as http:
        same = [
            (await http.post(REQUEST, json={"email": "ada@example.com"})).status_code
            for _ in range(6)
        ]
        many = [
            (await http.post(REQUEST, json={"email": f"u{i}@example.com"})).status_code
            for i in range(5)
        ]
    assert same == [202] * 5 + [429]
    assert many == [202] * 4 + [429]


async def test_confirm_rate_limit(app: FastAPI, mailer: FakeMailer) -> None:
    async with client_for(app) as http:
        codes = [(await http.post(CHECK, json={"token": "y" * 43})).status_code for _ in range(21)]
        blocked = await http.post(CONFIRM, json={"token": "y" * 43, "new_password": NEW})
    assert codes == [400] * 20 + [429]
    assert blocked.status_code == 429


async def test_without_mail_the_answer_is_the_same(app: FastAPI) -> None:
    await make_user(app, "ada@example.com", password=OLD)
    async with client_for(app) as http:
        config = await http.get("/api/v1/auth/config")
        known = await http.post(REQUEST, json={"email": "ada@example.com"})
        unknown = await http.post(REQUEST, json={"email": "nobody@example.com"})
    assert config.json() == {
        "oidc": {"enabled": False},
        "password_reset": False,
        "remember_days": 30,
    }
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert await _rows(app) == []
    assert await _actions(app) == []


async def test_config_offers_reset_with_mail(app: FastAPI, mailer: FakeMailer) -> None:
    async with client_for(app) as http:
        config = await http.get("/api/v1/auth/config")
    assert config.status_code == 200
    assert config.json()["password_reset"] is True


def _env(settings: Settings) -> dict[str, str]:
    return {
        "DATABASE_URL": str(settings.database_url),
        "REDIS_URL": str(settings.redis_url),
        "SECRET_KEY_ENCRYPTION": settings.secret_key_encryption.get_secret_value(),
        "PUBLIC_BASE_URL": str(settings.public_base_url),
    }


async def test_reset_password_cli(app: FastAPI, settings: Settings) -> None:
    user = await make_user(app, "ada@example.com", password=OLD)
    token, _ = await services(app).sessions.create(user.id, "127.0.0.1", "pytest")
    runner = CliRunner()
    env = _env(settings)
    missing = await asyncio.to_thread(
        runner.invoke,
        cli_app,
        ["reset-password", "--email", "nobody@example.com", "--link"],
        env=env,
    )
    assert missing.exit_code == 1
    result = await asyncio.to_thread(
        runner.invoke,
        cli_app,
        ["reset-password", "--email", "ADA@example.com"],
        input=f"{NEW}\n{NEW}\n",
        env=env,
    )
    assert result.exit_code == 0, result.output
    assert NEW not in result.output
    assert await services(app).sessions.get(token) is None
    linked = await asyncio.to_thread(
        runner.invoke, cli_app, ["reset-password", "--email", "ada@example.com", "--link"], env=env
    )
    assert linked.exit_code == 0, linked.output
    match = _LINK.search(linked.output)
    assert match is not None
    async with client_for(app) as http:
        login = await http.post("/api/v1/auth/login", json={"email": user.email, "password": NEW})
        done = await http.post(CONFIRM, json={"token": match.group(1), "new_password": OLD})
    assert login.status_code == 200
    assert done.status_code == 204
    actions = await _actions(app)
    assert actions == [
        "password_reset.completed",
        "password_reset.requested",
        "password_reset.completed",
    ]
