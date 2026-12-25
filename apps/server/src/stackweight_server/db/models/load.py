"""Definition sets, their versions and benchmark entries."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import BenchmarkScope, text_enum


class DefinitionSet(Keyed, Base):
    """A named, versioned set of load definitions for a project."""

    __tablename__ = "definition_sets"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class DefinitionSetVersion(Keyed, Base):
    """One saved version of a definition set: the YAML source and its compiled form."""

    __tablename__ = "definition_set_versions"
    __table_args__ = (UniqueConstraint("set_id", "version"),)

    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("definition_sets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    compiled: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by_agent_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_keys.id", ondelete="SET NULL")
    )
    message: Mapped[str | None] = mapped_column(String(500))
    """What changed, in the words of who saved it."""
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL", use_alter=True), index=True
    )
    """The branch it was pushed on, while there is one."""
    shared: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    """Whether the whole project uses it. One pushed on a branch is not shared: it counts only
    there, also after the branch is gone, and merging the branch makes a shared copy."""


class BenchmarkEntry(Keyed, Base):
    """A capacity measurement from the built-in library or imported into a project."""

    __tablename__ = "benchmark_entries"

    scope: Mapped[BenchmarkScope] = mapped_column(
        text_enum(BenchmarkScope, "benchmark_scope"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    entry_id: Mapped[str] = mapped_column(String(200), nullable=False)
    match: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    dimension: Mapped[str] = mapped_column(String(64), nullable=False)
    capacity: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    method: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    library_version: Mapped[str | None] = mapped_column(String(64))
