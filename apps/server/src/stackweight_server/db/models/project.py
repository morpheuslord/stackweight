"""Projects, access grants and agent keys."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import text_enum
from stackweight_server.rbac.permissions import AgentKeyScope, ProjectRole, SubjectType


class Project(Keyed, Base):
    """One infrastructure stack and its history, inside an organisation."""

    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("org_id", "slug"),)

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organisations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    """Who created the project; ``None`` for projects made before this was recorded."""
    scan_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    """Scans made in the project, deleted ones included; the next scan's number is one more."""


class ProjectGrant(Keyed, Base):
    """A project role granted to a user or a team."""

    __tablename__ = "project_grants"
    __table_args__ = (UniqueConstraint("project_id", "subject_type", "subject_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    subject_type: Mapped[SubjectType] = mapped_column(
        text_enum(SubjectType, "subject_type"), nullable=False
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    role: Mapped[ProjectRole] = mapped_column(
        text_enum(ProjectRole, "project_role"), nullable=False
    )


class AgentKey(Keyed, Base):
    """A key the scan agent signs in with. Only a hash is stored.

    A project key works on one project. A personal key, handed out by a device sign-in, has a
    ``user_id`` instead and may do what that person may, within its scopes. A scanner's key for
    every project has neither, and the scope ``security.scan`` alone.
    """

    __tablename__ = "agent_keys"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(project_id, user_id) = 1 OR (num_nonnulls(project_id, user_id) = 0 "
            "AND scopes = '[\"security.scan\"]'::jsonb)",
            name="owner",
        ),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    """The person a personal key acts for."""
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    prefix: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_ip: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    scopes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=lambda: [AgentKeyScope.SCAN_SUBMIT.value]
    )
    """What the key may do (:class:`AgentKeyScope` values); sending scans by default."""
    scanner_environment: Mapped[str | None] = mapped_column(String(100))
    """The environment that the scanner with this key reads, as it said last. Empty is for every one
    without a scanner of its own, ``None`` for a key that never asked for work."""
