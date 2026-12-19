"""TOTP second factor: enrolment, verification and recovery codes."""

from __future__ import annotations

import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime

import pyotp
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.crypto import SecretBox, SecretBoxError
from stackweight_server.auth.tokens import hash_token
from stackweight_server.db.models import User
from stackweight_server.repositories.users import UserRepository

ISSUER_NAME = "Stackweight"
RECOVERY_CODE_COUNT = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_RECOVERY_GROUPS = 4
_RECOVERY_GROUP_LEN = 4
_TOTP_CODE = re.compile(r"^\d{6}$")
_USED_KEY = "sw:totp-used:"
_VALID_WINDOW = 1  # one 30-second step either side, for clock drift


def _new_recovery_code() -> str:
    groups = (
        "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(_RECOVERY_GROUP_LEN))
        for _ in range(_RECOVERY_GROUPS)
    )
    return "-".join(groups)


def _normalise_recovery_code(value: str) -> str:
    return re.sub(r"[\s-]", "", value).lower()


class TotpService:
    """Manages a user's TOTP secret and recovery codes.

    Args:
        session: Database session; the caller commits.
        box: Encrypts the TOTP secret at rest.
        redis: Remembers used time steps so a code works only once.
    """

    def __init__(self, session: AsyncSession, box: SecretBox, redis: Redis) -> None:
        """Keep the collaborators."""
        self._users = UserRepository(session)
        self._session = session
        self._box = box
        self._redis = redis

    async def begin_enrolment(self, user: User) -> tuple[str, list[str]]:
        """Store a new, not yet active secret and new recovery codes.

        Returns:
            The ``otpauth://`` URI for an authenticator app, and the plaintext recovery codes,
            which are shown once and stored only as hashes.
        """
        secret = pyotp.random_base32()
        user.totp_secret_enc = self._box.seal(secret.encode("ascii"))
        user.totp_enabled = False
        codes = [_new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
        await self._users.replace_recovery_codes(
            user.id, [hash_token(_normalise_recovery_code(c)) for c in codes]
        )
        uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=ISSUER_NAME)
        return uri, codes

    async def confirm(self, user: User, code: str) -> bool:
        """Turn the pending secret on when ``code`` matches it."""
        if user.totp_enabled or not await self._check_totp(user, code):
            return False
        user.totp_enabled = True
        await self._session.flush()
        return True

    async def verify(self, user: User, code_or_recovery: str) -> bool:
        """Check a TOTP code, or use up a recovery code, for an enrolled user."""
        if not user.totp_enabled:
            return False
        value = code_or_recovery.strip()
        if _TOTP_CODE.match(value):
            return await self._check_totp(user, value)
        normalised = _normalise_recovery_code(value)
        if not normalised or len(normalised) > 64:
            return False
        return await self._users.use_recovery_code(user.id, hash_token(normalised))

    async def disable(self, user: User) -> None:
        """Remove the secret and every recovery code."""
        user.totp_secret_enc = None
        user.totp_enabled = False
        await self._users.replace_recovery_codes(user.id, [])

    async def _check_totp(self, user: User, code: str) -> bool:
        if user.totp_secret_enc is None or not _TOTP_CODE.match(code):
            return False
        try:
            secret = self._box.open(user.totp_secret_enc).decode("ascii")
        except SecretBoxError:
            return False
        totp = pyotp.TOTP(secret)
        now = datetime.now(UTC)
        base = totp.timecode(now)
        matched: int | None = None
        for offset in range(-_VALID_WINDOW, _VALID_WINDOW + 1):
            if hmac.compare_digest(totp.at(now, counter_offset=offset), code):
                matched = base + offset
        if matched is None:
            return False
        return await self._claim_step(user.id, matched)

    async def _claim_step(self, user_id: uuid.UUID, step: int) -> bool:
        # A code is accepted once: the first use of a time step claims it.
        claimed = await self._redis.set(
            f"{_USED_KEY}{user_id}:{step}", b"1", nx=True, ex=30 * (2 * _VALID_WINDOW + 2)
        )
        return bool(claimed)
