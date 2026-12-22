import json
from collections.abc import AsyncIterator

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from sqlalchemy import select
from typer.testing import CliRunner

from stackweight_server.cli import app as cli_app
from stackweight_server.db.models import AuditEvent
from stackweight_server.main import create_app
from stackweight_server.settings import Settings

RESEND_KEY = "re_test_admin_key_0123"


class FakeResend:
    """Records what reaches the Resend API and answers with a chosen status."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: dict[str, object] = {"id": "msg_1"}

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(self.status, json=self.body)

        return httpx.MockTransport(handler)


@pytest.fixture
def resend() -> FakeResend:
    return FakeResend()


@pytest.fixture
async def resend_app(
    settings: Settings, broker: StubBroker, resend: FakeResend
) -> AsyncIterator[FastAPI]:
    configured = Settings.model_validate(
        {
            **settings.model_dump(),
            "mail_provider": "resend",
            "resend_api_key": RESEND_KEY,
            "mail_from": "Stackweight <sw@mail.test>",
        }
    )
    application = create_app(configured, broker=broker, http_transport=resend.transport())
    async with application.router.lifespan_context(application):
        yield application


async def test_mail_routes_need_instance_settings(app: FastAPI) -> None:
    user = await make_actor(app, "someone@example.com")
    async with client_for(app, user) as http:
        assert (await http.get("/api/v1/admin/mail")).status_code == 403
        assert (await http.post("/api/v1/admin/mail/test", json={})).status_code == 403
    async with client_for(app) as anonymous:
        assert (await anonymous.get("/api/v1/admin/mail")).status_code == 401


async def test_mail_status_without_provider(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        status = await http.get("/api/v1/admin/mail")
        tested = await http.post("/api/v1/admin/mail/test", json={})
    assert status.status_code == 200, status.text
    assert status.json() == {
        "provider": "none",
        "enabled": False,
        "sender": None,
        "smtp_host": None,
        "smtp_port": None,
        "smtp_security": None,
        "password_reset": False,
    }
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["sent"] is False and body["to"] == "root@example.com"
    assert "MAIL_PROVIDER" in body["error"]


async def test_test_mail_through_resend(resend_app: FastAPI, resend: FakeResend) -> None:
    admin = await make_actor(resend_app, "root@example.com", is_superadmin=True)
    async with client_for(resend_app, admin) as http:
        status = await http.get("/api/v1/admin/mail")
        mine = await http.post("/api/v1/admin/mail/test", json={})
        other = await http.post("/api/v1/admin/mail/test", json={"to": "ops@example.org"})
        resend.status, resend.body = 403, {"message": "The mail.test domain is not verified."}
        failed = await http.post("/api/v1/admin/mail/test", json={})
    assert status.json()["provider"] == "resend" and status.json()["enabled"] is True
    assert status.json()["sender"] == "Stackweight <sw@mail.test>"
    assert RESEND_KEY not in status.text
    assert mine.json() == {
        "sent": True,
        "provider": "resend",
        "to": "root@example.com",
        "error": None,
    }
    assert other.json()["to"] == "ops@example.org"
    assert [json.loads(r.content)["to"] for r in resend.requests] == [
        ["root@example.com"],
        ["ops@example.org"],
        ["root@example.com"],
    ]
    assert failed.status_code == 200
    assert failed.json()["sent"] is False
    assert "not verified" in failed.json()["error"]
    assert RESEND_KEY not in failed.text
    async with services(resend_app).sessionmaker() as db:
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.action == "instance.mail.tested")
                )
            )
            .scalars()
            .all()
        )
    assert [e.data["sent"] for e in events] == [True, True, False]
    assert all("@" not in json.dumps(e.data) for e in events)


async def test_test_mail_is_rate_limited(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        codes = [
            (await http.post("/api/v1/admin/mail/test", json={})).status_code for _ in range(11)
        ]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_mail_test_cli_without_provider(settings: Settings) -> None:
    env = {
        "DATABASE_URL": str(settings.database_url),
        "REDIS_URL": str(settings.redis_url),
        "SECRET_KEY_ENCRYPTION": settings.secret_key_encryption.get_secret_value(),
        "PUBLIC_BASE_URL": str(settings.public_base_url),
    }
    result = CliRunner().invoke(cli_app, ["mail", "test", "--to", "a@example.com"], env=env)
    assert result.exit_code == 1
    assert "not configured" in result.output


def test_mail_test_cli_through_smtp(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    import aiosmtplib

    sent: list[str] = []

    async def fake_send(message: object, **kwargs: object) -> None:
        sent.append(str(kwargs["hostname"]))

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    env = {
        "DATABASE_URL": str(settings.database_url),
        "REDIS_URL": str(settings.redis_url),
        "SECRET_KEY_ENCRYPTION": settings.secret_key_encryption.get_secret_value(),
        "PUBLIC_BASE_URL": str(settings.public_base_url),
        "MAIL_PROVIDER": "gmail",
        "SMTP_USERNAME": "me@gmail.com",
        "SMTP_PASSWORD": "abcd efgh ijkl mnop",
    }
    result = CliRunner().invoke(cli_app, ["mail", "test", "--to", "a@example.com"], env=env)
    assert result.exit_code == 0, result.output
    assert sent == ["smtp.gmail.com"]
    assert "abcd" not in result.output
