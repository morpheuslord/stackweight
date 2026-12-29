"""Holding a project's figures against its rules.

A look compares what is true now with what the last look saw, so it can run as often as it
likes and nothing is raised twice. It happens after a scan, a price pull or a change of the
load, and once an hour. Alerts are about the newest scan of the first branch: what other
branches try out is nobody's surprise.

An alert stays open until what it is about is over, and only then can its rule raise the next
one. What cannot be known, such as the cost of a system without prices, changes nothing.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stackweight.history.model import Limit
from stackweight.history.words import money, number
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import (
    Alert,
    AlertChannel,
    AlertDelivery,
    AlertRule,
    DefinitionSetVersion,
    EvaluationRecord,
    HistoryEvent,
    PriceSnapshot,
    Scan,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import (
    AlertChannelKind,
    AlertDeliveryStatus,
    AlertKind,
    AlertMoment,
    ScanStatus,
    SnapshotStatus,
)
from stackweight_server.evaluation.evaluator import EvaluationInputError, compiled_definitions
from stackweight_server.evaluation.store import output_of, spec_of
from stackweight_server.history import engine
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.scans import ScanRepository

__all__ = ["look_at", "look_at_all", "look_quietly"]

_log = structlog.get_logger(__name__)

KEEP_DELIVERIES: Final = timedelta(days=90)
_PROVIDERS: Final[Mapping[str, str]] = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
_READING: Final = frozenset({ScanStatus.QUEUED, ScanStatus.PARSING, ScanStatus.EVALUATING})
_INDEX: Final = re.compile(r"\[[^\]]*\]$")

type Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Found:
    """A rule's condition holds. ``cause`` tells one occasion from the next."""

    title: str
    detail: str
    cause: str
    facts: dict[str, str] = field(default_factory=dict)
    scan_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Over:
    """It does not hold; ``ending`` says so for an alert that is open."""

    ending: str


type Finding = Found | Over | None
"""``None`` is not known, or nothing new: an open alert stays as it is."""


@dataclass(frozen=True, slots=True)
class Load:
    """What the newest scan holds now."""

    holds: float | None = None
    needs: float | None = None
    first: Limit | None = None


@dataclass(slots=True)
class Now:
    """What is true of a project at one look.

    Attributes:
        head: The newest scan of the first branch that was read.
        total: What it costs now.
        ready: Whether its figures and what changed are worked out.
        why: What moved them last, in words.
        load: What it holds, when a rule asks for it.
        last: The newest scan of the branch that came to an end, failed ones too.
        prices: When the prices of each provider it uses were read, by provider and service.
            The service is empty but for those that the last pulls could not read.
        at: The time.
    """

    at: datetime
    head: Scan | None = None
    total: Decimal | None = None
    ready: bool = False
    why: str = ""
    load: Load = field(default_factory=Load)
    last: Scan | None = None
    prices: dict[tuple[str, str], datetime] = field(default_factory=dict)


# -- what is true now --------------------------------------------------------------------------


def _why(head: Scan, event: HistoryEvent | None) -> str:
    if event is not None:
        return ". ".join(t.rstrip(".") for t in (event.title, event.detail) if t) + "."
    said = f"Scan {head.number}"
    if head.message:
        said += f", {head.message.rstrip('.')}"
    told = (head.comparison or {}).get("headline") or ""
    return f"{said}. {str(told).rstrip('.')}." if told else f"{said}."


async def _load_now(db: AsyncSession, head: Scan, event: HistoryEvent | None) -> Load:
    record_id = event.evaluation_id if event is not None else head.recorded_evaluation_id
    record = await db.get(EvaluationRecord, record_id) if record_id is not None else None
    if record is None or record.definition_set_version_id is None:
        return Load()
    version = await db.get(DefinitionSetVersion, record.definition_set_version_id)
    scenario = await db.get(ScenarioRecord, record.scenario_id) if record.scenario_id else None
    stored = await ScanRepository(db).get_parsed_stack(head.id)
    if version is None or scenario is None or stored is None:
        return Load()
    try:
        compiled = compiled_definitions(version.source_yaml)
        inputs = spec_of(scenario).load_inputs
    except EvaluationInputError:
        return Load()

    def work() -> Load:
        output = output_of(record)
        stack = ParsedStack.model_validate(stored.document)
        found = engine.capacity(output.estimate, output.load, compiled, inputs, stack.resources)
        return Load(found.holds_users, found.users, found.first) if found is not None else Load()

    return await asyncio.to_thread(work)


async def _prices(db: AsyncSession, head: Scan) -> dict[tuple[str, str], datetime]:
    rows = await db.execute(
        select(PriceSnapshot.provider, PriceSnapshot.started_at, PriceSnapshot.meta).where(
            PriceSnapshot.status == SnapshotStatus.ACTIVE,
            PriceSnapshot.provider.in_(list((head.system or {}).get("providers", []))),
        )
    )
    out: dict[tuple[str, str], datetime] = {}
    for provider, started, meta in rows.all():
        out[provider, ""] = started
        for service, state in ((meta or {}).get("service_states") or {}).items():
            if state.get("state") in {"kept", "partly"} and state.get("read_at"):
                out[provider, service] = datetime.fromisoformat(state["read_at"])
    return out


async def _state(db: AsyncSession, project_id: uuid.UUID, kinds: set[AlertKind]) -> Now:
    history = HistoryRepository(db)
    now = Now(datetime.now(UTC))
    branch = await history.main(project_id)
    ended = await db.execute(
        select(Scan)
        .where(
            Scan.project_id == project_id,
            Scan.branch_id == branch.id,
            Scan.status.in_([ScanStatus.DONE, ScanStatus.FAILED]),
        )
        .order_by(Scan.number.desc())
        .limit(1)
    )
    now.last = ended.scalar_one_or_none()
    head = await db.get(Scan, branch.head_scan_id) if branch.head_scan_id is not None else None
    if head is None:
        return now
    now.head = head
    now.prices = await _prices(db, head)
    event = await history.last_event(head.id)
    now.total = event.after_usd if event is not None else head.total_usd
    now.why = _why(head, event)
    now.ready = head.recorded_evaluation_id is not None and not await _comparing(history, head)
    if now.ready and kinds & {AlertKind.USERS, AlertKind.FIRST_LIMIT}:
        now.load = await _load_now(db, head, event)
    return now


async def _comparing(history: HistoryRepository, head: Scan) -> bool:
    """Whether what a scan changed is still being worked out: it is told in the alert."""
    if (head.comparison or {}).get("state") not in (None, "working"):
        return False
    parents = await history.parents(head.id)
    parent = (await history.scans(parents)).get(parents[0]) if parents else None
    return parent is not None and (parent.status in _READING or parent.status is ScanStatus.DONE)


# -- the rules ---------------------------------------------------------------------------------


def _limit(rule: AlertRule, before: Decimal) -> Decimal:
    amount = rule.amount or Decimal(0)
    return before * amount / 100 if rule.percent else amount


def _plain(amount: Decimal) -> str:
    """Return an amount as decimal text without zeros at its end."""
    return f"{amount.normalize():f}"


def _pair(one: Decimal, other: Decimal) -> tuple[str, str]:
    """Return two amounts as text, with cents when they would look the same without."""
    short = money(one), money(other)
    if one == other or short[0] != short[1]:
        return short
    return f"${one:,.2f}", f"${other:,.2f}"


def _cost_rise(rule: AlertRule, now: Now, open_alert: Alert | None) -> Finding:
    if not now.ready or now.total is None or now.head is None:
        return None
    seen = rule.seen.get("total")
    rule.seen = {"total": str(now.total)}
    if seen is None:
        return None
    before = Decimal(seen)
    rise = now.total - before
    if rise > _limit(rule, before) and rise > 0:
        low, high = _pair(before, now.total)
        share = f", {rise / before:.0%}" if before > 0 else ""
        return Found(
            f"The price went up by {money(rise)} a month{share}",
            f"{low} to {high} a month. {now.why}",
            f"{now.head.id} {now.total}",
            {"before_usd": _plain(before), "after_usd": _plain(now.total)},
            now.head.id,
        )
    if open_alert is not None:
        was = Decimal(open_alert.facts["before_usd"])
        if now.total <= was + _limit(rule, was):
            total, start = _pair(now.total, was)
            return Over(f"The price is {total} a month now. It was {start} before the rise.")
    return None


def _budget(rule: AlertRule, now: Now) -> Finding:
    if not now.ready or now.total is None or now.head is None or rule.amount is None:
        return None
    total, budget = _pair(now.total, rule.amount)
    if now.total <= rule.amount:
        return Over(f"The price is {total} a month now, within the budget of {budget}.")
    return Found(
        f"Over the budget: {total} a month, and {budget} is planned",
        now.why,
        "budget",
        {"after_usd": _plain(now.total), "budget_usd": _plain(rule.amount)},
        now.head.id,
    )


def _users(rule: AlertRule, now: Now) -> Finding:
    needs = float(rule.amount) if rule.amount is not None else now.load.needs
    holds = now.load.holds
    if holds is None or not needs or now.head is None:
        return None
    if holds >= needs:
        return Over(
            f"It holds {number(int(holds))} users now, and {number(int(needs))} are needed."
        )
    first = now.load.first
    full = f"{first.label} is full first: {first.title}. " if first is not None else ""
    return Found(
        f"Holds {number(int(holds))} users, but {number(int(needs))} are needed",
        f"{full}{now.why}",
        "users",
        {"holds_users": str(int(holds)), "needs_users": str(int(needs))},
        now.head.id,
    )


def _place(limit: Limit) -> str:
    """Return which limit it is. Servers made alike count as one: any of them may be first."""
    return f"{_INDEX.sub('', limit.address)} {limit.dimension}"


def _first_limit(rule: AlertRule, now: Now, open_alert: Alert | None) -> Finding:
    first = now.load.first
    if first is None or now.head is None:
        return None
    place, told = _place(first), f"{first.label}, {first.title}"
    seen = dict(rule.seen)
    rule.seen = {"place": place, "told": told}
    if open_alert is not None and place == open_alert.facts.get("before_place"):
        return Over(f"{told} breaks first again, as before.")
    if not seen or seen.get("place") == place:
        return None
    return Found(
        f"Another part breaks first: {told}",
        f"It was {seen['told']}. {first.label} is {first.used:.0%} full at the peak. {now.why}",
        place,
        {"before_place": seen["place"], "before": seen["told"], "after": told},
        now.head.id,
    )


def _old_prices(rule: AlertRule, now: Now) -> Finding:
    if not now.prices or rule.amount is None:
        return None
    (provider, service), at = min(now.prices.items(), key=lambda row: row[1])
    age = (now.at - at) / timedelta(days=1)
    name = _PROVIDERS.get(provider, provider.capitalize())
    if age <= float(rule.amount):
        return Over("The prices are up to date again.")
    return Found(
        f"The {name} prices{f' of {service}' if service else ''} are {int(age)} days old",
        "New ones are read every night. When that fails, an administrator sees why under "
        "Admin, Prices.",
        "prices",
        {"provider": provider, "read_at": at.isoformat()},
    )


def _scan_failed(now: Now) -> Finding:
    if now.last is None:
        return None
    if now.last.status is ScanStatus.DONE:
        return Over(f"Scan {now.last.number} was read.")
    return Found(
        f"Scan {now.last.number} failed",
        now.last.error or "",
        "failed",
        {"scan": str(now.last.number)},
        now.last.id,
    )


def _judge(rule: AlertRule, now: Now, open_alert: Alert | None) -> Finding:
    if rule.kind is AlertKind.COST_RISE:
        return _cost_rise(rule, now, open_alert)
    if rule.kind is AlertKind.FIRST_LIMIT:
        return _first_limit(rule, now, open_alert)
    simple: dict[AlertKind, Callable[[], Finding]] = {
        AlertKind.BUDGET: lambda: _budget(rule, now),
        AlertKind.USERS: lambda: _users(rule, now),
        AlertKind.OLD_PRICES: lambda: _old_prices(rule, now),
        AlertKind.SCAN_FAILED: lambda: _scan_failed(now),
    }
    return simple[rule.kind]()


# -- writing it down ---------------------------------------------------------------------------


def _receivers(channel: AlertChannel) -> Sequence[str]:
    return channel.emails if channel.kind is AlertChannelKind.EMAIL else [channel.host or ""]


async def _queue(db: AsyncSession, alert: Alert, moment: AlertMoment) -> None:
    channels = await db.execute(
        select(AlertChannel).where(
            AlertChannel.project_id == alert.project_id, AlertChannel.enabled.is_(True)
        )
    )
    told: set[tuple[uuid.UUID | None, str]] | None = None
    if moment is AlertMoment.CLOSED:
        told = await _told(db, alert)
    for channel in channels.scalars().all():
        for receiver in _receivers(channel):
            if told is not None and (channel.id, receiver) not in told:
                continue
            db.add(
                AlertDelivery(
                    project_id=alert.project_id,
                    alert_id=alert.id,
                    channel_id=channel.id,
                    channel_name=channel.name,
                    receiver=receiver,
                    moment=moment,
                    status=AlertDeliveryStatus.PENDING,
                )
            )


async def _told(db: AsyncSession, alert: Alert) -> set[tuple[uuid.UUID | None, str]]:
    """Return who heard of an alert. What still waits is dropped: it is over already."""
    rows = await db.execute(select(AlertDelivery).where(AlertDelivery.alert_id == alert.id))
    out = set()
    for row in rows.scalars().all():
        if row.status is AlertDeliveryStatus.PENDING:
            row.status = AlertDeliveryStatus.DROPPED
            row.error = "It was over before it could be sent."
        elif row.status is AlertDeliveryStatus.SENT:
            out.add((row.channel_id, row.receiver))
    return out


async def _apply(
    db: AsyncSession, rule: AlertRule, finding: Finding, open_alert: Alert | None, at: datetime
) -> int:
    if finding is None:
        return 0
    if isinstance(finding, Over):
        if open_alert is None:
            return 0
        open_alert.closed_at, open_alert.ending = at, finding.ending[:300]
        await _queue(db, open_alert, AlertMoment.CLOSED)
        return 1
    if open_alert is not None:
        if open_alert.facts.get("cause") == finding.cause:
            return 0
        open_alert.closed_at, open_alert.ending = at, "Another change followed."
        await db.flush()
    alert = Alert(
        project_id=rule.project_id,
        rule_id=rule.id,
        kind=rule.kind,
        title=finding.title[:300],
        detail=finding.detail[:4000],
        facts={**finding.facts, "cause": finding.cause},
        scan_id=finding.scan_id,
        opened_at=at,
    )
    db.add(alert)
    await db.flush()
    await _queue(db, alert, AlertMoment.OPENED)
    return 1


async def look_at(sessions: Sessions, project_id: uuid.UUID) -> int:
    """Hold a project against its rules; return how many alerts began or ended."""
    async with sessions() as db:
        chosen = (
            select(AlertRule)
            .where(AlertRule.project_id == project_id, AlertRule.enabled.is_(True))
            .order_by(AlertRule.id)
        )
        if (await db.execute(chosen.limit(1))).first() is None:
            return 0
        # Two workers that look at once would both find the same news.
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(project_id), 11)))
        )
        rules = list((await db.execute(chosen.execution_options(populate_existing=True))).scalars())
        now = await _state(db, project_id, {r.kind for r in rules})
        found = await db.execute(
            select(Alert).where(Alert.project_id == project_id, Alert.closed_at.is_(None))
        )
        by_rule = {a.rule_id: a for a in found.scalars()}
        count = 0
        for rule in rules:
            open_alert = by_rule.get(rule.id)
            count += await _apply(db, rule, _judge(rule, now, open_alert), open_alert, now.at)
        await db.commit()
        return count


async def look_quietly(sessions: Sessions, project_id: uuid.UUID) -> None:
    """Look at a project after a job. What goes wrong here must not fail the job."""
    try:
        await look_at(sessions, project_id)
    except Exception as exc:  # pylint: disable=broad-exception-caught  # the hourly look repeats it
        _log.warning("alerts_failed", project_id=str(project_id), error_type=type(exc).__name__)


async def look_at_all(sessions: Sessions) -> int:
    """Look at every project with a rule, and forget old messages; return how many there were."""
    async with sessions() as db:
        found = await db.execute(
            select(AlertRule.project_id).where(AlertRule.enabled.is_(True)).distinct()
        )
        projects = list(found.scalars())
        old = AlertDelivery.created_at < datetime.now(UTC) - KEEP_DELIVERIES
        await db.execute(AlertDelivery.__table__.delete().where(old))  # type: ignore[attr-defined]
        await db.commit()
    for project_id in projects:
        await look_quietly(sessions, project_id)
    return len(projects)
