"""Forgotten passwords: reset links sent by mail, and their single use.

A request answers the same whether or not the address has an account. The lookup, the token
and the mail happen after the answer is sent (see ``deliver_reset_link``), so neither the
body nor the time taken tells an account apart from a stranger.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.audit.service import AuditService
from stackweight_server.auth.principal import Principal
from stackweight_server.auth.tokens import hash_token, new_token
from stackweight_server.db.models import PasswordResetToken, User
from stackweight_server.problems import BadRequestProblem
from stackweight_server.repositories.password_resets import PasswordResetRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.mailer import recipient_domain
from stackweight_server.state import AppServices

_log = structlog.get_logger(__name__)

#: How long a reset link works.
RESET_VALID_MINUTES = 30
#: Longest token accepted, so a lookup never hashes an unbounded string.
MAX_TOKEN_LENGTH = 128
INVALID_RESET = (
    "This reset link is not valid. It may have been used, replaced by a newer one or expired. "
    "Ask for a new one."
)


def reset_link(base_url: str, token: str) -> str:
    """Return the web app address where a reset link is opened."""
    return f"{base_url.rstrip('/')}/reset-password?token={token}"


def can_reset(user: User | None) -> bool:
    """Whether ``user`` may reset a password: enabled and signing in with one."""
    return user is not None and user.disabled_at is None and user.password_hash is not None


async def issue_reset_token(db: AsyncSession, user: User, ip: str | None) -> str:
    """Store a new reset token for ``user``, retiring their unused older ones.

    Returns:
        The plaintext token, for the link. Only its SHA-256 is stored.
    """
    token = new_token()
    expires_at = datetime.now(UTC) + timedelta(minutes=RESET_VALID_MINUTES)
    await PasswordResetRepository(db).replace_for_user(
        user.id, hash_token(token), expires_at, ip[:64] if ip else None
    )
    return token


def _body(link: str) -> str:
    return (
        "Someone asked to reset the password of your Stackweight account.\n\n"
        f"Open this link to choose a new password. It works once and expires in "
        f"{RESET_VALID_MINUTES} minutes:\n{link}\n\n"
        "Choosing a new password signs you out everywhere. If you did not ask for this, "
        "ignore this email; your password stays as it is.\n"
    )


async def deliver_reset_link(
    services: AppServices, email: str, ip: str | None, request: Request | None
) -> None:
    """Create a reset link for ``email`` and mail it, when an account may use one.

    Runs after the response is sent. Accounts that are missing, disabled or sign in only
    with single sign-on get nothing, and nothing is recorded for them.
    """
    if not services.mailer.enabled:
        return
    async with services.sessionmaker() as db:
        user = await UserRepository(db).get_by_email(email)
        if user is None or not can_reset(user):
            _log.info("password_reset_skipped")
            return
        token = await issue_reset_token(db, user, ip)
        await AuditService(db).record(
            None,
            "password_reset.requested",
            "user",
            user.id,
            org_id=None,
            data={"recipient_domain": recipient_domain(user.email)},
            request=request,
        )
        await db.commit()
        address = user.email
        user_id = user.id
    link = reset_link(str(services.settings.public_base_url), token)
    sent = await services.mailer.send(address, "Reset your Stackweight password", _body(link))
    _log.info("password_reset_requested", user_id=str(user_id), sent=sent)


async def find_live_token(
    db: AsyncSession, token: str, *, lock: bool = False
) -> tuple[PasswordResetToken, User]:
    """Return the unused, unexpired token and its user.

    Raises:
        BadRequestProblem: The token is unknown, used, expired, or its account cannot reset.
    """
    if not token or len(token) > MAX_TOKEN_LENGTH:
        raise _invalid()
    repo = PasswordResetRepository(db)
    digest = hash_token(token)
    row = await (repo.get_for_update(digest) if lock else repo.get(digest))
    if row is None or row.used_at is not None or row.expires_at <= datetime.now(UTC):
        raise _invalid()
    user = await UserRepository(db).get(row.user_id)
    if user is None or not can_reset(user):
        raise _invalid()
    return row, user


async def complete_reset(
    services: AppServices,
    db: AsyncSession,
    token: str,
    new_password: str,
    request: Request | None,
) -> uuid.UUID:
    """Set a new password through a reset token and end the account's sessions.

    The token is used up, other unused tokens of the account are deleted, and a second
    factor stays as it was. Nobody is signed in.

    Returns:
        The id of the user whose password changed.

    Raises:
        BadRequestProblem: The token is not valid (one generic message for every reason).
    """
    row, user = await find_live_token(db, token, lock=True)
    user.password_hash = services.passwords.hash(new_password)
    row.used_at = datetime.now(UTC)
    repo = PasswordResetRepository(db)
    await db.flush()
    await repo.delete_unused(user.id)
    await AuditService(db).record(
        Principal.for_user(user.id, is_superadmin=user.is_superadmin),
        "password_reset.completed",
        "user",
        user.id,
        org_id=None,
        request=request,
    )
    await db.commit()
    await services.sessions.revoke_all(user.id)
    return user.id


def _invalid() -> BadRequestProblem:
    return BadRequestProblem(INVALID_RESET, extra={"code": "reset_token_invalid"})
