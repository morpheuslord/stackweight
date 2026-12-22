"""Outgoing mail through SMTP, Gmail or the Resend HTTP API.

``MAIL_PROVIDER`` picks the service (see ``Settings.mail_provider_effective``). Logs name the
provider, the recipient's domain and the outcome; never the address, the subject, the body
or any credential, because bodies carry sign-in and reset links.
"""

from __future__ import annotations

import re
from email.message import EmailMessage
from typing import Any, Protocol

import aiosmtplib
import httpx
import structlog

from stackweight_server.settings import MailProvider, Settings, SmtpSecurity

_log = structlog.get_logger(__name__)

#: Seconds one delivery may take before it is given up.
MAIL_TIMEOUT_SECONDS = 15.0
RESEND_API_URL = "https://api.resend.com/emails"
_MAX_ERROR_DETAIL = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


class MailError(Exception):
    """A message was not delivered. The text is safe to show to an administrator."""


def recipient_domain(address: str) -> str:
    """Return the part after ``@``, the only piece of an address that is logged."""
    _, at, domain = address.rpartition("@")
    return domain.lower()[:255] if at and domain else "unknown"


def _clean(text: str) -> str:
    """Strip control characters and cut provider error text to a readable length."""
    return _CONTROL.sub(" ", text).strip()[:_MAX_ERROR_DETAIL]


class Mailer(Protocol):
    """Sends mail."""

    @property
    def provider(self) -> MailProvider:
        """Which service delivers mail."""
        ...

    @property
    def enabled(self) -> bool:
        """Whether mail actually leaves the server."""
        ...

    async def deliver(self, to: str, subject: str, body: str, *, html: str | None = None) -> None:
        """Send one message or raise ``MailError`` with a safe explanation."""
        ...

    async def send(self, to: str, subject: str, body: str, *, html: str | None = None) -> bool:
        """Send one message; return whether the provider accepted it. Failures are logged."""
        ...


class _BaseMailer:
    """Shared ``send``: delivers, logs the outcome and turns failures into ``False``."""

    def __init__(self, provider: MailProvider) -> None:
        """Remember which service this is, for logs and status."""
        self._provider: MailProvider = provider

    @property
    def provider(self) -> MailProvider:
        """Which service delivers mail."""
        return self._provider

    @property
    def enabled(self) -> bool:
        """Whether mail actually leaves the server."""
        return True

    async def deliver(self, to: str, subject: str, body: str, *, html: str | None = None) -> None:
        """Send one message. Subclasses implement this."""
        raise NotImplementedError

    async def send(self, to: str, subject: str, body: str, *, html: str | None = None) -> bool:
        """Send one message; return whether the provider accepted it."""
        if not self.enabled:
            return False
        try:
            await self.deliver(to, subject, body, html=html)
        except MailError as exc:
            _log.warning(
                "mail_failed",
                provider=self.provider,
                recipient_domain=recipient_domain(to),
                outcome="failed",
                error_type=type(exc.__cause__ or exc).__name__,
            )
            return False
        _log.info(
            "mail_sent",
            provider=self.provider,
            recipient_domain=recipient_domain(to),
            outcome="sent",
        )
        return True


class NullMailer(_BaseMailer):
    """Used when no mail provider is configured: sends nothing."""

    def __init__(self) -> None:
        """A mailer for ``MAIL_PROVIDER=none``."""
        super().__init__("none")

    @property
    def enabled(self) -> bool:
        """Always ``False``."""
        return False

    async def deliver(  # pylint: disable=unused-argument  # Mailer protocol signature
        self, to: str, subject: str, body: str, *, html: str | None = None
    ) -> None:
        """Refuse: there is nowhere to send mail."""
        raise MailError("Mail is not configured on this server. Set MAIL_PROVIDER.")


def _message(sender: str, to: str, subject: str, body: str, html: str | None) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    if html is not None:
        message.add_alternative(html, subtype="html")
    return message


class SmtpMailer(_BaseMailer):
    """Sends mail through an SMTP server with ``aiosmtplib``. Gmail is SMTP with presets.

    Args:
        settings: Host, port, security, credentials and sender.
    """

    def __init__(self, settings: Settings) -> None:
        """Keep the SMTP settings."""
        super().__init__("gmail" if settings.mail_provider_effective == "gmail" else "smtp")
        host = settings.smtp_host_effective
        sender = settings.mail_sender
        if host is None or sender is None:
            raise ValueError("SMTP_HOST and MAIL_FROM are required")
        self._host = host
        self._port = settings.smtp_port_effective
        self._security: SmtpSecurity = settings.smtp_security_effective
        self._username = settings.smtp_username
        self._password = settings.smtp_password
        self._sender = sender

    async def deliver(self, to: str, subject: str, body: str, *, html: str | None = None) -> None:
        """Send one message or raise ``MailError``."""
        message = _message(self._sender, to, subject, body, html)
        try:
            await aiosmtplib.send(
                message,
                hostname=self._host,
                port=self._port,
                username=self._username,
                password=self._password.get_secret_value() if self._password else None,
                use_tls=self._security == "tls",
                start_tls=self._security == "starttls",
                timeout=MAIL_TIMEOUT_SECONDS,
            )
        except aiosmtplib.SMTPAuthenticationError as exc:
            hint = (
                " Gmail needs an app password, not the account password."
                if self.provider == "gmail"
                else ""
            )
            raise MailError(
                f"The mail server refused the user name or password (code {exc.code}).{hint}"
            ) from exc
        except aiosmtplib.SMTPRecipientsRefused as exc:
            raise MailError("The mail server refused the recipient address.") from exc
        except aiosmtplib.SMTPSenderRefused as exc:
            raise MailError(
                f"The mail server refused the sender address (code {exc.code}). Check MAIL_FROM."
            ) from exc
        except (aiosmtplib.SMTPConnectError, aiosmtplib.SMTPTimeoutError, TimeoutError) as exc:
            raise MailError(
                f"Could not connect to {self._host}:{self._port} in time. Check the host, "
                "the port and SMTP_SECURITY."
            ) from exc
        except aiosmtplib.SMTPResponseException as exc:
            raise MailError(f"The mail server refused the message (code {exc.code}).") from exc
        except aiosmtplib.SMTPException as exc:
            raise MailError(
                f"The mail conversation failed ({type(exc).__name__}). Check SMTP_SECURITY "
                "and the port."
            ) from exc
        except OSError as exc:
            raise MailError(f"Could not connect to {self._host}:{self._port}.") from exc


class ResendMailer(_BaseMailer):
    """Sends mail through the Resend HTTP API.

    Args:
        settings: The API key and the sender, which must be on a domain verified in Resend.
        http: Client to send with. When ``None`` each delivery opens its own.
    """

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        """Keep the key, the sender and the client."""
        super().__init__("resend")
        key = settings.resend_api_key
        sender = settings.mail_sender
        if key is None or sender is None:
            raise ValueError("RESEND_API_KEY and MAIL_FROM are required")
        self._key = key
        self._sender = sender
        self._http = http

    async def deliver(self, to: str, subject: str, body: str, *, html: str | None = None) -> None:
        """Send one message or raise ``MailError``."""
        payload: dict[str, Any] = {"from": self._sender, "to": [to], "subject": subject}
        payload["text"] = body
        if html is not None:
            payload["html"] = html
        try:
            if self._http is None:
                async with httpx.AsyncClient(follow_redirects=False) as client:
                    response = await self._post(client, payload)
            else:
                response = await self._post(self._http, payload)
        except httpx.TimeoutException as exc:
            raise MailError("Resend did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise MailError("Could not reach Resend.") from exc
        if response.is_success:
            return
        raise MailError(_resend_failure(response))

    async def _post(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response:
        return await client.post(
            RESEND_API_URL,
            json=payload,
            headers={"Authorization": f"Bearer {self._key.get_secret_value()}"},
            timeout=MAIL_TIMEOUT_SECONDS,
        )


def _resend_failure(response: httpx.Response) -> str:
    """Explain a refused Resend request with its status and Resend's own message."""
    detail = ""
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        detail = _clean(data["message"])
    if response.status_code in (401, 403):
        reason = "Resend refused the API key or the sender"
    elif response.status_code == 429:
        reason = "Resend is rate limiting this account"
    else:
        reason = "Resend refused the message"
    suffix = f": {detail}" if detail else "."
    return f"{reason} (HTTP {response.status_code}){suffix}"


def create_mailer(settings: Settings, http: httpx.AsyncClient | None = None) -> Mailer:
    """Return the mailer ``MAIL_PROVIDER`` names, or one that sends nothing.

    Args:
        settings: Mail settings, already validated.
        http: Shared HTTP client for the Resend API.
    """
    provider = settings.mail_provider_effective
    if provider in ("smtp", "gmail"):
        return SmtpMailer(settings)
    if provider == "resend":
        return ResendMailer(settings, http)
    return NullMailer()
