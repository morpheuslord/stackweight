import io
import json
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import aiosmtplib
import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from support.made_up import made_up

from stackweight_server.logging import configure_logging
from stackweight_server.services.mailer import (
    RESEND_API_URL,
    MailError,
    NullMailer,
    ResendMailer,
    SmtpMailer,
    create_mailer,
    recipient_domain,
)
from stackweight_server.settings import Settings

APP_PASSWORD = "abcd efgh ijkl mnop"
RESEND_KEY = made_up("re_test_")


def _settings(**extra: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql://sw:pw@db/sw",
        "redis_url": "redis://redis:6379/0",
        "secret_key_encryption": Fernet.generate_key().decode(),
        "public_base_url": "https://sw.example",
    }
    values.update(extra)
    return Settings(**values)  # type: ignore[arg-type]


SentList = list[tuple[EmailMessage, dict[str, Any]]]


@pytest.fixture
def smtp_sent(monkeypatch: pytest.MonkeyPatch) -> SentList:
    sent: SentList = []

    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        sent.append((message, kwargs))

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    return sent


async def test_null_mailer_when_nothing_is_configured() -> None:
    mailer = create_mailer(_settings())
    assert isinstance(mailer, NullMailer)
    assert mailer.enabled is False and mailer.provider == "none"
    assert await mailer.send("a@example.com", "s", "b") is False
    with pytest.raises(MailError, match="MAIL_PROVIDER"):
        await mailer.deliver("a@example.com", "s", "b")


async def test_explicit_none_ignores_smtp_settings() -> None:
    mailer = create_mailer(
        _settings(mail_provider="none", smtp_host="mail.test", smtp_from="sw@example.com")
    )
    assert isinstance(mailer, NullMailer)


async def test_smtp_host_without_provider_still_means_smtp(smtp_sent: SentList) -> None:
    mailer = create_mailer(
        _settings(
            smtp_host="mail.test",
            smtp_from="sw@example.com",
            smtp_username="sw",
            smtp_password="smtp-secret",
        )
    )
    assert isinstance(mailer, SmtpMailer) and mailer.enabled and mailer.provider == "smtp"
    assert await mailer.send("a@example.com", "Hello", "Body text") is True
    [(message, kwargs)] = smtp_sent
    assert message["To"] == "a@example.com" and message["From"] == "sw@example.com"
    assert kwargs["hostname"] == "mail.test" and kwargs["port"] == 587
    assert kwargs["password"] == "smtp-secret"
    assert kwargs["start_tls"] is True and kwargs["use_tls"] is False
    assert kwargs["timeout"] <= 30


async def test_smtp_starttls_false_still_means_plain(smtp_sent: SentList) -> None:
    settings = _settings(smtp_host="relay.lan", mail_from="sw@example.com", smtp_starttls=False)
    assert settings.smtp_security_effective == "none"
    await create_mailer(settings).deliver("a@example.com", "s", "b")
    [(_, kwargs)] = smtp_sent
    assert kwargs["start_tls"] is False and kwargs["use_tls"] is False


async def test_smtp_tls_defaults_to_port_465(smtp_sent: SentList) -> None:
    settings = _settings(
        mail_provider="smtp",
        smtp_host="mail.test",
        smtp_security="tls",
        mail_from="Stackweight <sw@example.com>",
    )
    await create_mailer(settings).deliver("a@example.com", "s", "b", html="<p>b</p>")
    [(message, kwargs)] = smtp_sent
    assert kwargs["port"] == 465 and kwargs["use_tls"] is True and kwargs["start_tls"] is False
    assert message["From"] == "Stackweight <sw@example.com>"
    assert message.is_multipart()


async def test_mail_from_wins_over_smtp_from(smtp_sent: SentList) -> None:
    settings = _settings(
        smtp_host="mail.test", smtp_from="old@example.com", mail_from="new@example.com"
    )
    await create_mailer(settings).deliver("a@example.com", "s", "b")
    assert smtp_sent[0][0]["From"] == "new@example.com"


async def test_gmail_presets(smtp_sent: SentList) -> None:
    settings = _settings(
        mail_provider="gmail", smtp_username="me@gmail.com", smtp_password=APP_PASSWORD
    )
    mailer = create_mailer(settings)
    assert mailer.provider == "gmail"
    await mailer.deliver("a@example.com", "Hello", "Body")
    [(message, kwargs)] = smtp_sent
    assert kwargs["hostname"] == "smtp.gmail.com" and kwargs["port"] == 587
    assert kwargs["start_tls"] is True and kwargs["username"] == "me@gmail.com"
    assert kwargs["password"] == APP_PASSWORD
    assert message["From"] == "me@gmail.com"


async def test_gmail_bad_password_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(message: EmailMessage, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPAuthenticationError(535, "5.7.8 Username and Password not accepted")

    monkeypatch.setattr(aiosmtplib, "send", refuse)
    mailer = create_mailer(
        _settings(mail_provider="gmail", smtp_username="me@gmail.com", smtp_password=APP_PASSWORD)
    )
    with pytest.raises(MailError, match="app password") as caught:
        await mailer.deliver("a@example.com", "s", "b")
    assert APP_PASSWORD not in str(caught.value)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (aiosmtplib.SMTPConnectError("refused"), "Could not connect"),
        (aiosmtplib.SMTPRecipientsRefused([]), "recipient"),
        (aiosmtplib.SMTPSenderRefused(553, "no", "sw@example.com"), "MAIL_FROM"),
        (aiosmtplib.SMTPDataError(554, "spam"), "code 554"),
        (ConnectionRefusedError(), "Could not connect"),
    ],
)
async def test_smtp_failures_are_explained(
    monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str
) -> None:
    async def failing(message: EmailMessage, **kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(aiosmtplib, "send", failing)
    mailer = SmtpMailer(_settings(smtp_host="mail.test", smtp_from="sw@example.com"))
    with pytest.raises(MailError, match=expected):
        await mailer.deliver("a@example.com", "Hello", "Body")
    assert await mailer.send("a@example.com", "Hello", "Body") is False


def test_smtp_mailer_needs_host() -> None:
    with pytest.raises(ValueError, match="SMTP_HOST"):
        SmtpMailer(_settings())


def _resend(handler: Any) -> tuple[ResendMailer, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = _settings(
        mail_provider="resend", resend_api_key=RESEND_KEY, mail_from="Stackweight <sw@mail.test>"
    )
    mailer = create_mailer(settings, client)
    assert isinstance(mailer, ResendMailer)
    return mailer, client


async def test_resend_posts_the_message() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc"})

    mailer, client = _resend(handler)
    async with client:
        assert await mailer.send("a@example.com", "Hello", "Body", html="<p>Body</p>") is True
    [request] = seen
    assert str(request.url) == RESEND_API_URL and request.method == "POST"
    assert request.headers["Authorization"] == f"Bearer {RESEND_KEY}"
    assert json.loads(request.content) == {
        "from": "Stackweight <sw@mail.test>",
        "to": ["a@example.com"],
        "subject": "Hello",
        "text": "Body",
        "html": "<p>Body</p>",
    }


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            httpx.Response(403, json={"message": "The mail.test domain is not verified."}),
            "not verified",
        ),
        (httpx.Response(401, json={"message": "API key is invalid"}), "API key"),
        (httpx.Response(429, json={"message": "Too many requests"}), "rate limiting"),
        (httpx.Response(500, text="<html>oops</html>"), r"HTTP 500\)\.$"),
    ],
)
async def test_resend_refusals_are_explained(response: httpx.Response, expected: str) -> None:
    mailer, client = _resend(lambda request: response)
    async with client:
        with pytest.raises(MailError, match=expected) as caught:
            await mailer.deliver("a@example.com", "s", "b")
    assert RESEND_KEY not in str(caught.value)


async def test_resend_timeout_is_explained() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    mailer, client = _resend(handler)
    async with client:
        with pytest.raises(MailError, match="in time"):
            await mailer.deliver("a@example.com", "s", "b")
        assert await mailer.send("a@example.com", "s", "b") is False


async def test_logs_hold_no_address_body_or_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = io.StringIO()
    settings = _settings(
        mail_provider="resend", resend_api_key=RESEND_KEY, mail_from="sw@mail.test"
    )
    configure_logging(settings, stream=stream)
    calls = iter([httpx.Response(200, json={"id": "1"}), httpx.Response(422, json={})])
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: next(calls)))
    mailer = create_mailer(settings, client)
    async with client:
        await mailer.send("alice@corp.example", "Reset", "https://sw.example/reset?token=SECRET1")
        await mailer.send("bob@corp.example", "Reset", "https://sw.example/reset?token=SECRET2")
    output = stream.getvalue()
    for leaked in ("alice", "bob", "SECRET1", "SECRET2", RESEND_KEY, "Reset"):
        assert leaked not in output
    records = [json.loads(line) for line in output.splitlines()]
    assert [(r["event"], r["outcome"]) for r in records] == [
        ("mail_sent", "sent"),
        ("mail_failed", "failed"),
    ]
    assert all(
        r["recipient_domain"] == "corp.example" and r["provider"] == "resend" for r in records
    )


def test_recipient_domain() -> None:
    assert recipient_domain("Someone@Example.COM") == "example.com"
    assert recipient_domain("nobody") == "unknown"


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"mail_provider": "smtp"}, "SMTP_HOST"),
        ({"mail_provider": "smtp", "smtp_host": "mail.test"}, "MAIL_FROM"),
        (
            {"mail_provider": "smtp", "smtp_host": "m", "mail_from": "a@b.c", "smtp_username": "u"},
            "together",
        ),
        ({"mail_provider": "gmail"}, "app password"),
        ({"mail_provider": "gmail", "smtp_username": "me", "smtp_password": "x"}, "email address"),
        ({"mail_provider": "gmail", "smtp_username": "", "smtp_password": "x"}, "app password"),
        ({"mail_provider": "gmail", "smtp_username": "me@gmail.com"}, "app password"),
        ({"mail_provider": "resend"}, "RESEND_API_KEY"),
        ({"mail_provider": "resend", "resend_api_key": "re_x"}, "verified in Resend"),
        ({"mail_provider": "sendmail"}, "mail_provider"),
        ({"smtp_security": "ssl"}, "smtp_security"),
        ({"mail_from": "a@b.c\r\nBcc: x@y.z"}, "mail_from"),
    ],
)
def test_mail_settings_are_validated(extra: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _settings(**extra)


def test_resend_key_from_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key_file = tmp_path / "resend"
    key_file.write_text(RESEND_KEY + "\n")
    monkeypatch.setenv("RESEND_API_KEY_FILE", str(key_file))
    settings = _settings(mail_provider="resend", mail_from="sw@mail.test")
    assert settings.resend_api_key is not None
    assert settings.resend_api_key.get_secret_value() == RESEND_KEY
    assert RESEND_KEY not in repr(settings)
