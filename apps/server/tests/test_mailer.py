from email.message import EmailMessage
from typing import Any

import aiosmtplib
import pytest

from stackweight_server.services.mailer import NullMailer, SmtpMailer, create_mailer
from stackweight_server.settings import Settings


def _settings(settings: Settings, **extra: object) -> Settings:
    return Settings.model_validate({**settings.model_dump(), **extra})


async def test_null_mailer_when_smtp_missing(settings: Settings) -> None:
    mailer = create_mailer(settings)
    assert isinstance(mailer, NullMailer)
    assert mailer.enabled is False
    assert await mailer.send("a@example.com", "s", "b") is False


async def test_smtp_mailer_sends(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[EmailMessage, dict[str, Any]]] = []

    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        sent.append((message, kwargs))

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    configured = _settings(
        settings,
        smtp_host="mail.test",
        smtp_from="sw@example.com",
        smtp_username="sw",
        smtp_password="smtp-secret",
    )
    mailer = create_mailer(configured)
    assert isinstance(mailer, SmtpMailer) and mailer.enabled
    assert await mailer.send("a@example.com", "Hello", "Body text") is True
    [(message, kwargs)] = sent
    assert message["To"] == "a@example.com" and message["From"] == "sw@example.com"
    assert kwargs["hostname"] == "mail.test" and kwargs["password"] == "smtp-secret"
    assert kwargs["start_tls"] is True


async def test_smtp_failure_returns_false(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(message: EmailMessage, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPConnectError("refused")

    monkeypatch.setattr(aiosmtplib, "send", failing)
    mailer = SmtpMailer(_settings(settings, smtp_host="mail.test", smtp_from="sw@example.com"))
    assert await mailer.send("a@example.com", "Hello", "Body") is False


def test_smtp_mailer_needs_host(settings: Settings) -> None:
    with pytest.raises(ValueError, match="SMTP_HOST"):
        SmtpMailer(settings)
