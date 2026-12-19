"""Request and response bodies shared by several API modules."""

from __future__ import annotations

import re
import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from stackweight_server.db.models import User

_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")


def _slug(value: str) -> str:
    if not _SLUG.match(value):
        raise ValueError(
            "use lower-case letters, digits and hyphens, starting and ending with a letter or digit"
        )
    return value


Slug = Annotated[str, Field(min_length=1, max_length=64), AfterValidator(_slug)]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Email = Annotated[str, Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")]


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
