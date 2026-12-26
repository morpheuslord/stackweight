"""Sending what waits in ``alert_deliveries``, from the API process.

The API is the one process that may reach mail servers and the internet at any time: the
workers sit on a network without a way out, and the pricing worker can be busy for an hour.
Whoever raises an alert only writes it down, so nothing is lost while a receiver is away.
Several API processes can run this: each message is taken by one of them.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server import __version__
from stackweight_server.alerts.outbound import OutboundError
from stackweight_server.alerts.words import Message, as_json, as_mail, as_slack, signed
from stackweight_server.auth.crypto import SecretBoxError
from stackweight_server.auth.principal import Principal
from stackweight_server.db.models import (
    Alert,
    AlertChannel,
    AlertDelivery,
    Organisation,
    Project,
    Scan,
)
from stackweight_server.db.models.enums import (
    AlertChannelKind,
    AlertDeliveryStatus,
    AlertKind,
    AlertMoment,
)
from stackweight_server.rbac.authorizer import Authorizer
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.mailer import MailError
from stackweight_server.state import AppServices

__all__ = ["TRIES", "deliver", "run_sender", "send_due"]

_log = structlog.get_logger(__name__)

WAITS: Final = (30, 120, 600, 3600, 4 * 3600)
"""Seconds before each further try."""
TRIES: Final = len(WAITS) + 1
_LEASE: Final = timedelta(minutes=5)
"""A message taken by a process that died is taken again after this."""
_AT_ONCE: Final = 10
_ON_A_COMPARISON: Final = frozenset({AlertKind.COST_RISE, AlertKind.FIRST_LIMIT, AlertKind.USERS})


class _Drop(Exception):
    """There is nobody to send it to any more."""


async def _message(services: AppServices, db: AsyncSession, row: AlertDelivery) -> Message:
    project = await db.get(Project, row.project_id)
    org = await db.get(Organisation, project.org_id) if project is not None else None
    if project is None or org is None:  # pragma: no cover - deleted together with its messages
        raise _Drop("The project was deleted.")
    base = str(services.settings.public_base_url).rstrip("/")
    home = f"{base}/{org.slug}/p/{project.slug}"
    alert = await db.get(Alert, row.alert_id) if row.alert_id is not None else None
    if alert is None:
        return Message(
            row.id,
            row.moment,
            project.name,
            project.id,
            f"{home}/alerts",
            f"{home}/alerts",
            "This is a test. Alerts arrive here.",
        )
    scan = await db.get(Scan, alert.scan_id) if alert.scan_id is not None else None
    url = f"{home}/alerts"
    if scan is not None:
        compared = (scan.comparison or {}).get("state") == "ready"
        url = f"{home}/scans/{scan.id}"
        parents = await HistoryRepository(db).parents(scan.id)
        before = await db.get(Scan, parents[0]) if parents else None
        if compared and before is not None and alert.kind in _ON_A_COMPARISON:
            url = f"{home}/compare?from={before.number}&to={scan.number}"
    return Message(
        delivery_id=row.id,
        moment=row.moment,
        project=project.name,
        project_id=project.id,
        url=url,
        manage_url=f"{home}/alerts",
        title=alert.title,
        detail=alert.detail,
        ending=alert.ending or "",
        kind=alert.kind,
        alert_id=alert.id,
        facts=alert.facts,
        opened_at=alert.opened_at,
        closed_at=alert.closed_at,
        scan=scan.number if scan is not None else None,
    )


async def _mail(
    services: AppServices, db: AsyncSession, row: AlertDelivery, message: Message
) -> None:
    """Mail a member who may still read the project: that can change after the address was set."""
    user = await UserRepository(db).get_by_email(row.receiver)
    allowed = user is not None and user.disabled_at is None
    if user is not None and allowed:
        principal = Principal.for_user(user.id, is_superadmin=False)
        found = await Authorizer(db).project_permissions(principal, row.project_id)
        allowed = Permission.SCAN_READ in found
    if user is None or not allowed:
        raise _Drop("This person can no longer read the project.")
    subject, body = as_mail(message)
    try:
        await services.mailer.deliver(user.email, subject, body)
    except MailError as exc:
        # The reason names the mail server, which is an administrator's business.
        _log.warning("alert_mail_failed", error_type=type(exc.__cause__ or exc).__name__)
        off = not services.mailer.enabled
        text = "Mail is not set up on this server." if off else "The mail server did not take it."
        raise OutboundError(text, again=not off) from exc


async def _post(services: AppServices, channel: AlertChannel, message: Message) -> None:
    try:
        url = services.secret_box.open(channel.url_enc or b"").decode("utf-8")
        key = services.secret_box.open(channel.signing_key_enc or b"").decode("utf-8")
    except SecretBoxError as exc:
        text = "The address can't be read with this server's encryption key. Enter it again."
        raise OutboundError(text) from exc
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": f"stackweight/{__version__}",
    }
    if channel.kind is AlertChannelKind.SLACK:
        body = as_slack(message)
    else:
        body = as_json(message)
        headers |= signed(key, body, datetime.now(UTC), message.delivery_id)
    await services.outbound.post(url, body, headers)


async def deliver(services: AppServices, delivery_id: uuid.UUID, *, once: bool = False) -> None:
    """Send one message and write down how it went.

    Args:
        services: The application's services.
        delivery_id: The message; one that is gone or not waiting any more is left alone.
        once: Don't plan another try, for a test somebody waits for.
    """
    async with services.sessionmaker() as db:
        row = await db.get(AlertDelivery, delivery_id)
        if row is None or row.status is not AlertDeliveryStatus.PENDING:
            return
        channel = await db.get(AlertChannel, row.channel_id) if row.channel_id else None
        try:
            if channel is None or not (channel.enabled or row.moment is AlertMoment.TEST):
                raise _Drop("It was turned off or removed.")
            message = await _message(services, db, row)
            if channel.kind is AlertChannelKind.EMAIL:
                await _mail(services, db, row, message)
            else:
                await _post(services, channel, message)
        except _Drop as exc:
            row.status, row.error = AlertDeliveryStatus.DROPPED, str(exc)
        except OutboundError as exc:
            row.error = str(exc)[:300]
            if once or not exc.again or row.attempts >= TRIES:
                row.status = AlertDeliveryStatus.FAILED
            else:
                wait = WAITS[max(row.attempts, 1) - 1]
                row.next_try_at = datetime.now(UTC) + timedelta(seconds=wait)
        else:
            row.status, row.error = AlertDeliveryStatus.SENT, None
            row.sent_at = datetime.now(UTC)
        _log.info(
            "alert_delivery",
            channel=channel.kind.value if channel is not None else None,
            outcome=row.status.value,
            attempts=row.attempts,
        )
        await db.commit()


async def send_due(services: AppServices) -> int:
    """Take the messages that are due and send them; return how many there were."""
    now = datetime.now(UTC)
    async with services.sessionmaker() as db:
        found = await db.execute(
            select(AlertDelivery)
            .where(
                AlertDelivery.status == AlertDeliveryStatus.PENDING,
                AlertDelivery.next_try_at <= now,
            )
            .order_by(AlertDelivery.next_try_at)
            .limit(_AT_ONCE)
            .with_for_update(skip_locked=True)
        )
        rows = list(found.scalars())
        for row in rows:
            row.attempts += 1
            row.next_try_at = now + _LEASE
        ids = [row.id for row in rows]
        await db.commit()
    await asyncio.gather(*(deliver(services, i) for i in ids))
    return len(ids)


async def run_sender(services: AppServices, every: float) -> None:
    """Send what is due, again and again, until the application stops."""
    while True:
        count = 0
        try:
            count = await send_due(services)
        except Exception as exc:  # pylint: disable=broad-exception-caught  # tried again below
            _log.warning("alert_sender_failed", error_type=type(exc).__name__)
        if count < _AT_ONCE:
            await asyncio.sleep(every)
