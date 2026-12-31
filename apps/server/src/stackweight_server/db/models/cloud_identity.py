"""How projects sign in to their clouds, and the keys with which this server vouches for them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed


class CloudSignIn(Keyed, Base):
    """The sign-in to one cloud, for one environment of a project."""

    __tablename__ = "cloud_sign_ins"
    __table_args__ = (UniqueConstraint("project_id", "environment", "cloud"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    environment: Mapped[str] = mapped_column(
        String(100), nullable=False, default="", server_default=""
    )
    """The environment it is for; empty for every one without a reading of its own."""
    cloud: Mapped[str] = mapped_column(String(10), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """A :data:`stackweight.security.sign_in.SignInDetails`, which has nothing secret in it."""
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    """The key, sealed with ``SECRET_KEY_ENCRYPTION``; ``None`` for the ways with OIDC."""
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CloudIdentityKey(Keyed, Base):
    """A key that signs the tokens which clouds accept from this server."""

    __tablename__ = "cloud_identity_keys"

    private_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    """The private key as PEM, sealed with ``SECRET_KEY_ENCRYPTION``."""
    public: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """The public half as a JWK, for everybody to read."""
