"""Password reset tokens."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import PasswordResetToken


class PasswordResetRepository:
    """Stores, finds and retires reset tokens. Only token hashes reach the database."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def replace_for_user(
        self, user_id: uuid.UUID, token_hash: str, expires_at: datetime, ip: str | None
    ) -> PasswordResetToken:
        """Store a new token for a user and delete the user's unused older ones."""
        await self.delete_unused(user_id)
        row = PasswordResetToken(
            user_id=user_id, token_hash=token_hash, expires_at=expires_at, requested_ip=ip
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_for_update(self, token_hash: str) -> PasswordResetToken | None:
        """Return the token with this hash, locked until the transaction ends."""
        result = await self.session.execute(
            select(PasswordResetToken)
            .where(PasswordResetToken.token_hash == token_hash)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get(self, token_hash: str) -> PasswordResetToken | None:
        """Return the token with this hash."""
        result = await self.session.execute(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
        )
        return result.scalar_one_or_none()

    async def delete_unused(self, user_id: uuid.UUID) -> None:
        """Delete every token of a user that was not used."""
        await self.session.execute(
            delete(PasswordResetToken)
            .execution_options(synchronize_session="fetch")
            .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        )
