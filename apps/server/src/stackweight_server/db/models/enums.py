"""Enumerations stored in the database as checked text columns."""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import Enum


class ScanSource(StrEnum):
    """How a scan arrived."""

    UPLOAD = "upload"
    AGENT = "agent"
    MERGE = "merge"
    RESTORE = "restore"


class ScanStatus(StrEnum):
    """Where a scan is in its life."""

    QUEUED = "queued"
    PARSING = "parsing"
    EVALUATING = "evaluating"
    DONE = "done"
    FAILED = "failed"


class BenchmarkScope(StrEnum):
    """Whether a benchmark entry belongs to the built-in library or one project."""

    LIBRARY = "library"
    PROJECT = "project"


class SnapshotStatus(StrEnum):
    """Life cycle of a price snapshot."""

    BUILDING = "building"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    FAILED = "failed"


class SnapshotSource(StrEnum):
    """Where a price snapshot came from."""

    FETCH = "fetch"
    IMPORT = "import"


class PriceTerm(StrEnum):
    """Purchase term of a price row."""

    ON_DEMAND = "on_demand"
    RESERVED = "reserved"
    SAVINGS_PLAN = "savings_plan"
    SPOT = "spot"


class ActorType(StrEnum):
    """Who performed an audited action."""

    USER = "user"
    AGENT_KEY = "agent_key"
    SYSTEM = "system"


class BranchState(StrEnum):
    """Where a branch is in its life."""

    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


class HistoryEventKind(StrEnum):
    """What moved a price while no code changed."""

    LOAD = "load"
    PRICES = "prices"
    UPDATE = "update"
    SETTINGS = "settings"


class ChangeStatus(StrEnum):
    """Where a comparison is in its life."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class CloudScanStatus(StrEnum):
    """Where a reading of the running cloud is in its life."""

    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AlertKind(StrEnum):
    """What an alert rule watches."""

    COST_RISE = "cost_rise"
    BUDGET = "budget"
    USERS = "users"
    FIRST_LIMIT = "first_limit"
    OLD_PRICES = "old_prices"
    SCAN_FAILED = "scan_failed"


class AlertChannelKind(StrEnum):
    """How an alert is sent."""

    EMAIL = "email"
    SLACK = "slack"
    WEBHOOK = "webhook"


class AlertMoment(StrEnum):
    """What a message is about."""

    OPENED = "opened"
    CLOSED = "closed"
    TEST = "test"


class AlertDeliveryStatus(StrEnum):
    """Where a message is."""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    DROPPED = "dropped"
    """Not sent on purpose: it was over, or its receiver was gone, before it could be."""


def text_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """Return a column type that stores ``enum_cls`` values as text with a CHECK constraint."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )
