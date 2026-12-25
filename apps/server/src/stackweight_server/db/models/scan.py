"""Scans, parsed stacks, scenarios and stored evaluations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import ScanSource, ScanStatus, text_enum


class Scan(Keyed, Base):
    """One ingestion of a project's stack, from an upload or the agent."""

    __tablename__ = "scans"
    __table_args__ = (UniqueConstraint("project_id", "number"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[ScanSource] = mapped_column(text_enum(ScanSource, "scan_source"), nullable=False)
    status: Mapped[ScanStatus] = mapped_column(
        text_enum(ScanStatus, "scan_status"), nullable=False, default=ScanStatus.QUEUED
    )
    error: Mapped[str | None] = mapped_column(Text)
    tool_version: Mapped[str | None] = mapped_column(String(64))
    schema_version: Mapped[str | None] = mapped_column(String(16))
    stack_kind: Mapped[str | None] = mapped_column(String(32))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by_agent_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_keys.id", ondelete="SET NULL")
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    """The scan's number within its project, from 1; kept when other scans are deleted."""
    name: Mapped[str | None] = mapped_column(String(200))
    """A display name; ``None`` shows as ``Scan #<number>``."""
    parent_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL"), index=True
    )
    """The scan whose files were edited to make this one, for a revision."""

    @property
    def display_name(self) -> str:
        """The name, or ``Scan #<number>`` without one."""
        return self.name or f"Scan #{self.number}"


class ParsedStackRecord(Keyed, Base):
    """The ParsedStack document produced for a scan."""

    __tablename__ = "parsed_stacks"

    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ScenarioRecord(Keyed, Base):
    """A named set of changes and load inputs applied to a scan."""

    __tablename__ = "scenarios"

    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_baseline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    toggles: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    added_resources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    unknown_fills: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    load_inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    pricing_adjustments: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    definition_set_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("definition_set_versions.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class EvaluationRecord(Keyed, Base):
    """A stored estimate and load result, keyed by the hash of its inputs."""

    __tablename__ = "evaluations"

    scenario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scenarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    price_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("price_snapshots.id", ondelete="SET NULL")
    )
    definition_set_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("definition_set_versions.id", ondelete="SET NULL")
    )
    input_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    estimate: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    load: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sweep: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_ids: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    """The price snapshot each provider's prices came from (``none`` when it had none)."""

    # What lists show of an evaluation, copied out of its documents by the database, so a list
    # never opens a whole estimate per row. Read them with ``SummaryRepository``.
    totals: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, Computed("estimate -> 'totals'", persisted=True), deferred=True
    )
    range_usd: Mapped[list[str] | None] = mapped_column(
        JSONB, Computed("estimate -> 'range_usd'", persisted=True), deferred=True
    )
    coverage: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, Computed("estimate -> 'coverage'", persisted=True), deferred=True
    )
    top_bottleneck: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, Computed("load #> '{result,bottlenecks,0}'", persisted=True), deferred=True
    )
