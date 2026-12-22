"""Outgoing mail."""

from __future__ import annotations

from email.message import EmailMessage
from typing import Protocol

import aiosmtplib
import structlog

from stackweight_server.settings import Settings

_log = structlog.get_logger(__name__)


class Mailer(Protocol):
    """Sends plain-text mail."""

    @property
    def enabled(self) -> bool:
        """Whether mail actually leaves the server."""
        ...

    async def send(self, to: str, subject: str, body: str) -> bool:
        """Send one message; return whether it was handed to the mail server."""
        ...


class NullMailer:
    """Used when SMTP is not configured: sends nothing."""

    @property
    def enabled(self) -> bool:
        """Always ``False``."""
        return False

    async def send(  # pylint: disable=unused-argument  # Mailer protocol signature
        self, to: str, subject: str, body: str
    ) -> bool:
        """Do nothing and report that nothing was sent."""
        return False


class SmtpMailer:
    """Sends mail through the configured SMTP server with ``aiosmtplib``.

    Args:
        settings: SMTP host, port, credentials, sender and STARTTLS flag.
    """

    def __init__(self, settings: Settings) -> None:
        """Keep the SMTP settings."""
        if settings.smtp_host is None or settings.smtp_from is None:
            raise ValueError("SMTP_HOST and SMTP_FROM are required")
        self._settings = settings
        self._host = settings.smtp_host
        self._sender = settings.smtp_from

    @property
    def enabled(self) -> bool:
        """Always ``True``."""
        return True

    async def send(self, to: str, subject: str, body: str) -> bool:
        """Send one message. Failures are logged without the message body and return False."""
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        password = self._settings.smtp_password
        try:
            await aiosmtplib.send(
                message,
                hostname=self._host,
                port=self._settings.smtp_port,
                username=self._settings.smtp_username,
                password=password.get_secret_value() if password else None,
                start_tls=self._settings.smtp_starttls,
                timeout=15,
            )
        except (aiosmtplib.SMTPException, OSError) as exc:
            _log.warning("mail_failed", error_type=type(exc).__name__)
            return False
        return True


def create_mailer(settings: Settings) -> Mailer:
    """Return an SMTP mailer when SMTP is configured, otherwise a no-op one."""
    return SmtpMailer(settings) if settings.smtp_enabled else NullMailer()
