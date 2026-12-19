"""Users, identities and recovery codes."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import Identity, RecoveryCode, User


class UserRepository:
    """Reads and writes users and what hangs off them."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        """Return the user with this id."""
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Return the user with this email, compared without case."""
        result = await self.session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def add(
        self,
        email: str,
        *,
        password_hash: str | None = None,
        display_name: str | None = None,
        is_superadmin: bool = False,
    ) -> User:
        """Create a user."""
        user = User(
            email=email,
            password_hash=password_hash,
            display_name=display_name,
            is_superadmin=is_superadmin,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def count_superadmins(self) -> int:
        """Return how many users carry the superadmin flag."""
        result = await self.session.execute(
            select(func.count()).select_from(User).where(User.is_superadmin.is_(True))
        )
        return int(result.scalar_one())

    async def get_by_identity(self, provider: str, subject: str) -> User | None:
        """Return the user linked to an external identity."""
        result = await self.session.execute(
            select(User)
            .join(Identity, Identity.user_id == User.id)
            .where(Identity.provider == provider, Identity.subject == subject)
        )
        return result.scalar_one_or_none()

    async def add_identity(self, user_id: uuid.UUID, provider: str, subject: str) -> Identity:
        """Link an external identity to a user."""
        identity = Identity(user_id=user_id, provider=provider, subject=subject)
        self.session.add(identity)
        await self.session.flush()
        return identity

    async def replace_recovery_codes(self, user_id: uuid.UUID, code_hashes: list[str]) -> None:
        """Replace every recovery code of a user with new hashed codes."""
        await self.session.execute(
            delete(RecoveryCode)
            .execution_options(synchronize_session="fetch")
            .where(RecoveryCode.user_id == user_id)
        )
        self.session.add_all(RecoveryCode(user_id=user_id, code_hash=h) for h in code_hashes)
        await self.session.flush()

    async def use_recovery_code(self, user_id: uuid.UUID, code_hash: str) -> bool:
        """Mark an unused recovery code as used; return whether one matched.

        The update is a single statement, so two concurrent uses cannot both succeed.
        """
        result = await self.session.execute(
            update(RecoveryCode)
            .execution_options(synchronize_session="fetch")
            .where(
                RecoveryCode.user_id == user_id,
                RecoveryCode.code_hash == code_hash,
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=func.now())
            .returning(RecoveryCode.id)
        )
        return result.scalar_one_or_none() is not None

    async def count_unused_recovery_codes(self, user_id: uuid.UUID) -> int:
        """Return how many recovery codes a user has left."""
        result = await self.session.execute(
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
        )
        return int(result.scalar_one())
