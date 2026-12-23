"""Instance settings for AI explanations, one row for the whole installation."""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed


class AiSettingsRecord(Keyed, Base):
    """The AI provider an administrator chose. The API key is sealed with the Fernet key.

    ``singleton`` is always true and unique, so the table holds at most one row.
    """

    __tablename__ = "ai_settings"
    __table_args__ = (CheckConstraint("singleton", name="one_row"),)

    singleton: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    model: Mapped[str | None] = mapped_column(String(200))
    base_url: Mapped[str | None] = mapped_column(String(2048))
    api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    api_key_last4: Mapped[str | None] = mapped_column(String(4))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
