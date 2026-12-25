"""Scan history: branches, parent links, tags, events, comparisons and deployment settings."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import (
    BranchState,
    ChangeStatus,
    HistoryEventKind,
    text_enum,
)

MAIN_BRANCH = "main"
"""The branch every project starts with."""
LIVE_TAG = "live"
"""The tag that marks the scan running for real."""


class Branch(Keyed, Base):
    """A named line of scans in one project."""

    __tablename__ = "branches"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    head_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL", use_alter=True), index=True
    )
    """The newest scan on the branch; ``None`` while it has none."""
    from_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL", use_alter=True), index=True
    )
    """The scan the branch was started from."""
    merged_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL", use_alter=True), index=True
    )
    """The merge that took the branch in."""
    state: Mapped[BranchState] = mapped_column(
        text_enum(BranchState, "branch_state"),
        nullable=False,
        default=BranchState.OPEN,
        server_default=BranchState.OPEN.value,
    )
    protected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """Only maintainers may rename it, and nobody may close or delete it."""
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class ScanParent(Base):
    """One parent link of a scan: none for a first scan, two for a merge."""

    __tablename__ = "scan_parents"

    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    """0 for the scan before it on its branch, 1 for the branch that was merged in."""
    parent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )


class ScanTag(Keyed, Base):
    """A name for one scan. ``live`` marks the one that runs for real."""

    __tablename__ = "scan_tags"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class HistoryEvent(Keyed, Base):
    """Something that moved a price while no code changed."""

    __tablename__ = "history_events"
    __table_args__ = (Index("ix_history_events_project_id_at", "project_id", "at"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("branches.id", ondelete="CASCADE"), index=True
    )
    """The branch whose newest scan moved; ``None`` for the live scan off a branch's head."""
    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[HistoryEventKind] = mapped_column(
        text_enum(HistoryEventKind, "history_event_kind"), nullable=False
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    definition_set_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("definition_set_versions.id", ondelete="SET NULL"), index=True
    )
    evaluation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evaluations.id", ondelete="SET NULL"), index=True
    )
    """The evaluation after it; the next event is measured from there."""
    before_usd: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    after_usd: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    holds_before: Mapped[float | None] = mapped_column(Float)
    holds_after: Mapped[float | None] = mapped_column(Float)


class ChangeRecord(Keyed, Base):
    """A comparison of two versions, kept for good under the hash of everything it depends on."""

    __tablename__ = "scan_changes"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    from_scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    to_scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    same_inputs: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[ChangeStatus] = mapped_column(
        text_enum(ChangeStatus, "change_status"), nullable=False, default=ChangeStatus.QUEUED
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class DeploymentSettings(Base):
    """How a project's deployments fit together, settled once for every scan."""

    __tablename__ = "deployment_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DeviceSignIn(Keyed, Base):
    """One attempt to sign in with a short code. Only hashes of both codes are stored."""

    __tablename__ = "device_sign_ins"

    device_code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_name: Mapped[str] = mapped_column(String(100), nullable=False)
    client_ip: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved: Mapped[bool | None] = mapped_column(Boolean)
    """``None`` until the person decides."""
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    """Who decided."""
    key_days: Mapped[int | None] = mapped_column(Integer)
    """How many days the key lasts, as the person chose."""
    asks_changes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """Whether the machine asked to change projects too."""
    allow_changes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """Whether the person allowed that."""
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the key was handed out; it is handed out once."""
