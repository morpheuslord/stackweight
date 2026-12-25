"""Alerts: the rules of a project, where they go, what they raised and what was sent."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import (
    AlertChannelKind,
    AlertDeliveryStatus,
    AlertKind,
    AlertMoment,
    text_enum,
)


class AlertRule(Keyed, Base):
    """One thing a project wants to hear about."""

    __tablename__ = "alert_rules"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[AlertKind] = mapped_column(text_enum(AlertKind, "alert_kind"), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric)
    """Dollars, percent, users or days, by kind; ``None`` where the kind needs none."""
    percent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """For a rise: ``amount`` is a share of the total before."""
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    seen: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    """What the last look found, for the kinds that are about a difference."""
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class AlertChannel(Keyed, Base):
    """Where a project's alerts go. Addresses that are a secret and signing keys are sealed."""

    __tablename__ = "alert_channels"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[AlertChannelKind] = mapped_column(
        text_enum(AlertChannelKind, "alert_channel_kind"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    emails: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    host: Mapped[str | None] = mapped_column(String(255))
    """The host of the address, the only part of it that is shown."""
    url_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    signing_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class Alert(Keyed, Base):
    """Something a rule found, from when it began until it was over."""

    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alerts_project_id_opened_at", "project_id", "opened_at"),
        # One open alert for a rule, whatever two workers do at once.
        Index(
            "uq_alerts_open_rule",
            "rule_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alert_rules.id", ondelete="SET NULL")
    )
    kind: Mapped[AlertKind] = mapped_column(text_enum(AlertKind, "alert_kind"), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    ending: Mapped[str | None] = mapped_column(String(300))
    """How it ended, in words."""
    facts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    """The figures behind it, as text, and what tells when it is over."""
    scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL"), index=True
    )
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlertDelivery(Keyed, Base):
    """One message to one receiver, and how sending it went."""

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        Index("ix_alert_deliveries_project_id_created_at", "project_id", "created_at"),
        Index(
            "ix_alert_deliveries_due",
            "next_try_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    alert_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alerts.id", ondelete="CASCADE"), index=True
    )
    """``None`` for a test."""
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alert_channels.id", ondelete="SET NULL"), index=True
    )
    channel_name: Mapped[str] = mapped_column(String(100), nullable=False)
    receiver: Mapped[str] = mapped_column(String(320), nullable=False)
    """An address of a member, or the host of a webhook."""
    moment: Mapped[AlertMoment] = mapped_column(
        text_enum(AlertMoment, "alert_moment"), nullable=False
    )
    status: Mapped[AlertDeliveryStatus] = mapped_column(
        text_enum(AlertDeliveryStatus, "alert_delivery_status"),
        nullable=False,
        default=AlertDeliveryStatus.PENDING,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_try_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))
    """Why the last try failed, in words that are safe to show."""
