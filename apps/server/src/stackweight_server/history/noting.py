"""Writing down what an evaluation means for the history.

The first evaluation with prices is the one the history shows for a scan. A later one of the
same scan can only differ because of something around the code: a price list, a new
Stackweight, the load definition or the project's settings. When it moves the total of a
branch's newest scan or of the live scan, that is an event between two scans.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import (
    AuditEvent,
    Branch,
    DefinitionSetVersion,
    EvaluationRecord,
    HistoryEvent,
    Scan,
    ScanParent,
    ScenarioRecord,
    User,
)
from stackweight_server.db.models.enums import HistoryEventKind
from stackweight_server.evaluation.evaluator import EvaluationOutput
from stackweight_server.evaluation.store import output_of, spec_of
from stackweight_server.history import engine
from stackweight_server.history.figures import (
    NO_PRICES,
    PROVIDER_NAMES,
    Figures,
    figures_of,
    largest_moves,
    record_on,
)
from stackweight_server.project_settings import NOT_PRICED
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.scans import ScanRepository

_LOOKED_AT: Final = 50
"""How many of the latest changes to a project are looked at for the one that moved a price."""


async def _source(db: AsyncSession, version_id: uuid.UUID | None) -> str | None:
    row = await db.get(DefinitionSetVersion, version_id) if version_id is not None else None
    return row.source_yaml if row is not None else None


async def _figures(
    db: AsyncSession, scenario: ScenarioRecord, record: EvaluationRecord, output: EvaluationOutput
) -> Figures:
    source = await _source(db, record.definition_set_version_id)
    return figures_of(output, spec_of(scenario), source)


async def note(
    db: AsyncSession,
    scan: Scan,
    scenario: ScenarioRecord,
    record: EvaluationRecord,
    output: EvaluationOutput,
    branch: Branch | None,
    *,
    watched: bool,
    load_version: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """Write down a baseline evaluation; return the scans whose comparison is due.

    Args:
        db: Database session; the caller commits.
        scan: The scan that was evaluated.
        scenario: Its baseline scenario.
        record: The stored evaluation.
        output: What it holds.
        branch: The branch whose newest scan this is, if it is one.
        watched: Whether it is a branch's newest scan or the live scan.
        load_version: The load version it was made for, when ``record`` is an earlier one's with
            the same text.
    """
    if scan.recorded_evaluation_id is None or scan.total_usd is None:
        figures = await _figures(db, scenario, record, output)
        record_on(scan, record, figures)
        scan.comparison = None
        children = await db.execute(
            select(ScanParent.scan_id).where(
                ScanParent.parent_id == scan.id, ScanParent.position == 0
            )
        )
        await db.flush()
        return [scan.id, *children.scalars()]
    if watched:
        load = load_version or record.definition_set_version_id
        await _event(db, scan, scenario, record, output, branch, load)
    return []


async def _event(
    db: AsyncSession,
    scan: Scan,
    scenario: ScenarioRecord,
    record: EvaluationRecord,
    output: EvaluationOutput,
    branch: Branch | None,
    load: uuid.UUID | None,
) -> None:
    """Record what moved the total since it was last written down, if anything did."""
    last = await HistoryRepository(db).last_event(scan.id)
    known = last.evaluation_id if last is not None else scan.recorded_evaluation_id
    if known == record.id:
        return
    before = await db.get(EvaluationRecord, known) if known is not None else None
    before_usd = last.after_usd if last is not None else scan.total_usd
    holds = last.holds_after if last is not None else scan.holds_users
    now = await _figures(db, scenario, record, output)
    if now.total_usd is None or before_usd is None:
        return
    had = before.definition_set_version_id if before is not None else None
    if last is not None and last.kind is HistoryEventKind.LOAD:
        had = last.definition_set_version_id
    kind = _cause(before, record, load_changed=had != load)
    moved = now.total_usd != before_usd or not _close(now.holds_users, holds)
    on_main = branch is not None and branch.protected
    if not moved and not (kind is HistoryEventKind.LOAD and on_main):
        return
    title, detail, user_id = await _words(db, scan, kind, before, record, output, load)
    db.add(
        HistoryEvent(
            project_id=scan.project_id,
            branch_id=branch.id if branch is not None else None,
            scan_id=scan.id,
            kind=kind,
            at=_later(record.computed_at, last.at if last is not None else None),
            title=title[:200],
            detail=detail,
            by_user_id=user_id,
            definition_set_version_id=load if kind is HistoryEventKind.LOAD else None,
            evaluation_id=record.id,
            before_usd=before_usd,
            after_usd=now.total_usd,
            holds_before=holds,
            holds_after=now.holds_users,
        )
    )
    await db.flush()


def _later(at: datetime, than: datetime | None) -> datetime:
    return max(at, than) if than is not None else at


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= 1e-6 * max(abs(a), abs(b), 1.0)


def _cause(
    before: EvaluationRecord | None, after: EvaluationRecord, *, load_changed: bool
) -> HistoryEventKind:
    """Return why two evaluations of one scan differ, the likeliest of several first.

    An upgrade also brings new prices for what it can now price, so it comes before a price
    pull; a load version is named only when neither changed.
    """
    if before is None:
        return HistoryEventKind.PRICES
    if before.engine_id != after.engine_id:
        return HistoryEventKind.UPDATE
    if load_changed:
        return HistoryEventKind.LOAD
    if (before.snapshot_ids or {}) != (after.snapshot_ids or {}):
        return HistoryEventKind.PRICES
    return HistoryEventKind.SETTINGS


def _pulled(before: EvaluationRecord | None, after: EvaluationRecord) -> Sequence[str]:
    old = (before.snapshot_ids or {}) if before is not None else {}
    new = after.snapshot_ids or {}
    changed = [p for p in sorted(new) if new[p] != old.get(p, NO_PRICES)]
    return [PROVIDER_NAMES.get(p, p.capitalize()) for p in changed]


async def _who_set(db: AsyncSession, scan: Scan, until: datetime) -> uuid.UUID | None:
    """Return the person who last changed the settings a price depends on."""
    found = await db.execute(
        select(AuditEvent)
        .where(
            AuditEvent.target_id == scan.project_id,
            AuditEvent.action.in_(("project.updated", "project.deployments.updated")),
            AuditEvent.at <= until,
        )
        .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
        .limit(_LOOKED_AT)
    )
    event = next((e for e in found.scalars() if _moves_prices(e)), None)
    if event is None or event.actor_id is None:
        return None
    # What a personal key did, its person did.
    person = uuid.UUID((event.data or {}).get("on_behalf_of") or str(event.actor_id))
    return person if await db.get(User, person) is not None else None


def _moves_prices(event: AuditEvent) -> bool:
    """Whether what was changed can move a price; a new name can not."""
    if event.action != "project.updated":
        return True
    changed = {str(c) for c in (event.data or {}).get("changed", [])}
    settings = {c.removeprefix("settings.") for c in changed if c.startswith("settings.")}
    return bool(settings - NOT_PRICED)


async def _words(
    db: AsyncSession,
    scan: Scan,
    kind: HistoryEventKind,
    before: EvaluationRecord | None,
    record: EvaluationRecord,
    output: EvaluationOutput,
    load: uuid.UUID | None,
) -> tuple[str, str, uuid.UUID | None]:
    moves = ""
    if before is not None:
        stored = await ScanRepository(db).get_parsed_stack(scan.id)
        stack = ParsedStack.model_validate(stored.document) if stored is not None else None
        labels = engine.labels_of(stack.resources) if stack is not None else {}
        moves = largest_moves(output_of(before).estimate, output.estimate, labels)
    if kind is HistoryEventKind.LOAD:
        version = await db.get(DefinitionSetVersion, load) if load is not None else None
        if version is None:
            return "Load definition removed", moves, None
        return (
            f"Load definition v{version.version}",
            version.message or moves,
            version.created_by,
        )
    if kind is HistoryEventKind.PRICES:
        names = _pulled(before, record)
        listed = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else "New"
        return f"{listed} prices pulled", moves, None
    if kind is HistoryEventKind.UPDATE:
        _, _, version_text = (record.engine_id or "").partition("/")
        return f"Stackweight {version_text}".strip(), moves, None
    return "Project settings changed", moves, await _who_set(db, scan, record.computed_at)
