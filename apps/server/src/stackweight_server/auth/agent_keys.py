"""Agent keys: generation, authentication and revocation.

A key looks like ``swk_<short id>_<base32 of 32 random bytes>``, with the short id of the
project, or of the person for a personal key. The server stores its
visible prefix (``swk_<short id>_`` plus the first eight secret characters) and a SHA-256 of the
whole key, never the key itself.
"""

from __future__ import annotations

import base64
import re
import secrets
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.tokens import hash_token, tokens_equal
from stackweight_server.db.models import AgentKey, Project
from stackweight_server.problems import UnprocessableProblem
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.projects import AgentKeyRepository

DEFAULT_EXPIRY_DAYS = 90
MAX_EXPIRY_DAYS = 365
PERSONAL_SCOPES = (
    AgentKeyScope.SCAN_SUBMIT,
    AgentKeyScope.RESULTS_READ,
    AgentKeyScope.HISTORY_WRITE,
)
"""What a personal key may do, where its person may: send, read and arrange versions. Not
delete scans, and nothing a scope does not name."""
_SECRET_BYTES = 32
_PREFIX_SECRET_CHARS = 8
_SHORT_ID_CHARS = 8
_EVERY_PROJECT = "0" * _SHORT_ID_CHARS
"""Stands where another key has the short id of its project or person."""
_KEY_PATTERN = re.compile(r"^swk_([0-9a-f]{8})_([A-Z2-7]{52})$")


def project_short_id(project_id: uuid.UUID) -> str:
    """Return the short project id used in agent keys: the last 8 hex digits of the UUID.

    The last digits of a UUIDv7 are random, unlike the leading time-ordered ones.
    """
    return project_id.hex[-_SHORT_ID_CHARS:]


def key_prefix(token: str) -> str | None:
    """Return the stored prefix of a well-formed key, or ``None`` for anything else."""
    match = _KEY_PATTERN.match(token)
    if match is None:
        return None
    return f"swk_{match.group(1)}_{match.group(2)[:_PREFIX_SECRET_CHARS]}"


class AgentKeyService:
    """Issues and checks agent keys.

    Args:
        session: Database session; the caller commits.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self._session = session
        self._keys = AgentKeyRepository(session)

    async def generate(
        self,
        project: Project,
        name: str,
        *,
        created_by: uuid.UUID | None,
        expires_in_days: int = DEFAULT_EXPIRY_DAYS,
        scopes: Iterable[AgentKeyScope] = (AgentKeyScope.SCAN_SUBMIT,),
    ) -> tuple[str, AgentKey]:
        """Create a key for ``project`` that may do what ``scopes`` allow.

        Returns:
            The plaintext key, which is shown once and never stored, and the stored record.

        Raises:
            UnprocessableProblem: ``expires_in_days`` is below 1 or above 365, or no scope
                is given.
        """
        return await self._issue(
            project_short_id(project.id),
            name,
            project_id=project.id,
            user_id=None,
            created_by=created_by,
            expires_in_days=expires_in_days,
            scopes=scopes,
        )

    async def generate_personal(
        self,
        user_id: uuid.UUID,
        name: str,
        *,
        expires_in_days: int = DEFAULT_EXPIRY_DAYS,
        changes: bool = False,
    ) -> tuple[str, AgentKey]:
        """Create a key that acts for a person on the projects they may use.

        With ``changes`` it may also change those projects, where the person may.

        Returns:
            The plaintext key, which is handed out once and never stored, and the record.
        """
        return await self._issue(
            project_short_id(user_id),
            name,
            project_id=None,
            user_id=user_id,
            created_by=user_id,
            expires_in_days=expires_in_days,
            scopes=(*PERSONAL_SCOPES, *((AgentKeyScope.PROJECT_SETTINGS,) if changes else ())),
        )

    async def generate_scanner(
        self, name: str, *, created_by: uuid.UUID, expires_in_days: int = DEFAULT_EXPIRY_DAYS
    ) -> tuple[str, AgentKey]:
        """Create a key with which a scanner reads the clouds of every project with a sign-in.

        Returns:
            The plaintext key, which is shown once and never stored, and the record.
        """
        return await self._issue(
            _EVERY_PROJECT,
            name,
            project_id=None,
            user_id=None,
            created_by=created_by,
            expires_in_days=expires_in_days,
            scopes=(AgentKeyScope.SECURITY_SCAN,),
        )

    async def _issue(
        self,
        short: str,
        name: str,
        *,
        project_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        created_by: uuid.UUID | None,
        expires_in_days: int,
        scopes: Iterable[AgentKeyScope],
    ) -> tuple[str, AgentKey]:
        if not 1 <= expires_in_days <= MAX_EXPIRY_DAYS:
            raise UnprocessableProblem(
                f"Agent keys expire after 1 to {MAX_EXPIRY_DAYS} days.",
                extra={"code": "agent_key_expiry_out_of_range"},
            )
        names = sorted({AgentKeyScope(s).value for s in scopes})
        if not names:
            raise UnprocessableProblem(
                "An agent key needs at least one scope.",
                extra={"code": "agent_key_scope_required"},
            )
        while True:
            secret = base64.b32encode(secrets.token_bytes(_SECRET_BYTES)).decode().rstrip("=")
            token = f"swk_{short}_{secret}"
            prefix = f"swk_{short}_{secret[:_PREFIX_SECRET_CHARS]}"
            if await self._keys.get_by_prefix(prefix) is None:
                break
        key = await self._keys.add(
            project_id,
            name,
            prefix,
            hash_token(token),
            datetime.now(UTC) + timedelta(days=expires_in_days),
            created_by,
            names,
            user_id=user_id,
        )
        return token, key

    async def authenticate(self, token: str, ip: str | None = None) -> AgentKey | None:
        """Return the live key matching ``token`` and record its use.

        Unknown, malformed, revoked and expired keys all return ``None``. The caller checks the
        person behind a personal key.
        """
        prefix = key_prefix(token)
        if prefix is None:
            return None
        key = await self._keys.get_by_prefix(prefix)
        if key is None or not tokens_equal(key.key_hash, hash_token(token)):
            return None
        now = datetime.now(UTC)
        if key.revoked_at is not None or key.expires_at <= now:
            return None
        await self._session.execute(
            update(AgentKey)
            .execution_options(synchronize_session="fetch")
            .where(AgentKey.id == key.id)
            .values(last_used_at=now, last_used_ip=(ip or None) and ip[:64])
        )
        return key

    async def forbid_changes(self, key_id: uuid.UUID) -> AgentKey | None:
        """Take the right to change projects from a key; return it, or ``None`` without one."""
        key = await self._keys.get(key_id)
        if key is None or AgentKeyScope.PROJECT_SETTINGS.value not in key.scopes:
            return None
        key.scopes = [s for s in key.scopes if s != AgentKeyScope.PROJECT_SETTINGS.value]
        await self._session.flush()
        return key

    async def revoke(self, key_id: uuid.UUID) -> AgentKey | None:
        """Revoke a key; return it, or ``None`` when it does not exist."""
        key = await self._keys.get(key_id)
        if key is None:
            return None
        if key.revoked_at is None:
            key.revoked_at = datetime.now(UTC)
            await self._session.flush()
        return key
