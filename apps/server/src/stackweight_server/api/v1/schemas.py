"""Request and response bodies shared by several API modules."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict

from stackweight_server.db.models import User


class StrictModel(BaseModel):
    """Base for request bodies: unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")


class UserOut(BaseModel):
    """A user as the API shows it."""

    id: uuid.UUID
    email: str
    display_name: str | None
    is_superadmin: bool
    totp_enabled: bool

    @classmethod
    def of(cls, user: User) -> UserOut:
        """Build from a user row."""
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            is_superadmin=user.is_superadmin,
            totp_enabled=user.totp_enabled,
        )
