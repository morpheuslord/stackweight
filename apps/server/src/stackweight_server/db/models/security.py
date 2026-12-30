"""Readings of the running cloud, and the scans that make them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import CloudScanStatus, text_enum


class CloudScan(Keyed, Base):
    """One reading of a project's running cloud: asked for, taken by a scanner, and answered.

    The row is the job itself. Nothing about it is kept only in memory, so a server or a scanner
    that starts again finds it as it was.
    """

    __tablename__ = "cloud_scans"
    __table_args__ = (
        # One at a time for each environment: the database itself refuses a second one.
        Index(
            "uq_cloud_scans_active",
            "project_id",
            "environment",
            unique=True,
            postgresql_where=text("status IN ('waiting', 'running')"),
        ),
        Index("ix_cloud_scans_project_created", "project_id", "created_at"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    environment: Mapped[str] = mapped_column(
        String(100), nullable=False, default="", server_default=""
    )
    """The environment it reads; empty for every one that has no reading of its own."""
    status: Mapped[CloudScanStatus] = mapped_column(
        text_enum(CloudScanStatus, "cloud_scan_status"), nullable=False
    )
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    """Who asked for it; ``None`` when its schedule did."""
    scheduled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """What to read: the clouds, the regions, whether to look in clusters, and how deep."""
    accounts: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    """The accounts the scanner is signed in to, so that no two scans read one at a time."""
    taken_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_keys.id", ondelete="SET NULL")
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step: Mapped[str | None] = mapped_column(String(300))
    """What it is doing, in words."""
    done: Mapped[int | None] = mapped_column(Integer)
    """How far it is, in percent; ``None`` when nobody can tell."""
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the scanner last said that it still works on it."""
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CloudReading(Keyed, Base):
    """The newest good reading of an environment. A failed scan leaves it alone."""

    __tablename__ = "cloud_readings"
    __table_args__ = (UniqueConstraint("project_id", "environment"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    environment: Mapped[str] = mapped_column(
        String(100), nullable=False, default="", server_default=""
    )
    """The environment it is of; empty for every one that has no reading of its own."""
    scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cloud_scans.id", ondelete="SET NULL")
    )
    """The scan that made it; ``None`` when somebody sent it from a terminal."""
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    document: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    """A :class:`stackweight.security.LiveCloud` as gzip-compressed JSON."""
    logs_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When what the logs said is taken out of the document; ``None`` when there is nothing."""
