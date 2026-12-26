"""Setting up a project's alerts, and reading what they raised."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import delete, func, select, tuple_

from stackweight_server.alerts.outbound import OutboundError, check_address
from stackweight_server.alerts.send import deliver
from stackweight_server.alerts.watch import look_quietly
from stackweight_server.db.models import (
    Alert,
    AlertChannel,
    AlertDelivery,
    AlertRule,
    Project,
    Scan,
)
from stackweight_server.db.models.enums import (
    AlertChannelKind,
    AlertDeliveryStatus,
    AlertKind,
    AlertMoment,
)
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import ProjectRepository
from stackweight_server.services.context import ServiceContext

__all__ = ["AlertService", "Overview", "Told"]

MOST_RULES: Final = 20
MOST_CHANNELS: Final = 10
TESTS_PER_WINDOW: Final = 10
"""Test messages one person may send per sign-in rate limit window."""
_NEEDS_AMOUNT: Final = frozenset({AlertKind.COST_RISE, AlertKind.BUDGET, AlertKind.OLD_PRICES})
_TAKES_AMOUNT: Final = _NEEDS_AMOUNT | {AlertKind.USERS}
_WEBHOOK: Final = AlertChannelKind.WEBHOOK
_LATER: Final = timedelta(minutes=10)
_AMOUNT_NEEDED: Final = "Say how much: this alert needs an amount above 0."


@dataclass(frozen=True, slots=True)
class Overview:
    """A project's alerts as its page shows them.

    ``channels`` is ``None`` for somebody who may not change them: who hears of a project's
    alerts is not for everybody who can read it.
    """

    rules: Sequence[AlertRule]
    channels: Sequence[AlertChannel] | None
    open: dict[uuid.UUID, Alert]
    mail: bool


@dataclass(frozen=True, slots=True)
class Told:
    """An alert, the number of its scan, and the messages about it."""

    alert: Alert
    scan: int | None
    deliveries: Sequence[AlertDelivery] | None


class AlertService:
    """Alert endpoints.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    # -- who may what --------------------------------------------------------------------------

    async def _project(self, project_id: uuid.UUID, needed: Permission) -> Project:
        await self.ctx.authorizer.require_project(self.ctx.principal, project_id, needed)
        if needed is Permission.PROJECT_SETTINGS_UPDATE:
            # Alerts go to addresses outside, so a key that may change projects can't add one.
            self.ctx.require_user()
        project = await ProjectRepository(self.ctx.db).get(project_id)
        if project is None:  # pragma: no cover - the authoriser already answered 404
            raise NotFoundProblem("The project does not exist or you cannot see it.")
        return project

    async def _may_change(self, project_id: uuid.UUID) -> bool:
        if self.ctx.principal.kind == "agent_key":
            return False
        perms = await self.ctx.authorizer.project_permissions(self.ctx.principal, project_id)
        return Permission.PROJECT_SETTINGS_UPDATE in perms

    async def _rule(self, rule_id: uuid.UUID) -> tuple[AlertRule, Project]:
        rule = await self.ctx.db.get(AlertRule, rule_id)
        if rule is None:
            raise NotFoundProblem("The alert does not exist.")
        return rule, await self._project(rule.project_id, Permission.PROJECT_SETTINGS_UPDATE)

    async def _channel(self, channel_id: uuid.UUID) -> tuple[AlertChannel, Project]:
        channel = await self.ctx.db.get(AlertChannel, channel_id)
        if channel is None:
            raise NotFoundProblem("The channel does not exist.")
        return channel, await self._project(channel.project_id, Permission.PROJECT_SETTINGS_UPDATE)

    async def _audit(self, action: str, project: Project, of: Any, **data: object) -> None:  # noqa: ANN401
        kind, target = action.split(".")[0], of.id
        await self.ctx.audit(action, kind, target, org_id=project.org_id, data=dict(data))

    # -- reading -------------------------------------------------------------------------------

    async def overview(self, project_id: uuid.UUID) -> Overview:
        """Return the rules, the channels and what is open now (``scan.read``)."""
        await self._project(project_id, Permission.SCAN_READ)
        db = self.ctx.db
        rules = await db.execute(
            select(AlertRule).where(AlertRule.project_id == project_id).order_by(AlertRule.id)
        )
        found = await db.execute(
            select(Alert).where(Alert.project_id == project_id, Alert.closed_at.is_(None))
        )
        channels = None
        if await self._may_change(project_id):
            rows = await db.execute(
                select(AlertChannel)
                .where(AlertChannel.project_id == project_id)
                .order_by(AlertChannel.id)
            )
            channels = list(rows.scalars())
        return Overview(
            rules=list(rules.scalars()),
            channels=channels,
            open={a.rule_id: a for a in found.scalars() if a.rule_id is not None},
            mail=self.ctx.services.mailer.enabled,
        )

    async def history(
        self, project_id: uuid.UUID, before: uuid.UUID | None, limit: int
    ) -> tuple[list[Told], uuid.UUID | None]:
        """Return what was raised, the newest first, and where the next page starts."""
        await self._project(project_id, Permission.SCAN_READ)
        db = self.ctx.db
        query = select(Alert, Scan.number).outerjoin(Scan, Scan.id == Alert.scan_id)
        query = query.where(Alert.project_id == project_id)
        if before is not None:
            last = await db.get(Alert, before)
            if last is not None and last.project_id == project_id:
                query = query.where(
                    tuple_(Alert.opened_at, Alert.id) < tuple_(last.opened_at, last.id)
                )
        query = query.order_by(Alert.opened_at.desc(), Alert.id.desc()).limit(limit + 1)
        rows = list((await db.execute(query)).all())
        page = rows[:limit]
        sent: dict[uuid.UUID, list[AlertDelivery]] | None = None
        if await self._may_change(project_id):
            sent = {alert.id: [] for alert, _ in page}
            found = await db.execute(
                select(AlertDelivery)
                .where(AlertDelivery.alert_id.in_(sent))
                .order_by(AlertDelivery.id)
            )
            for row in found.scalars():
                if row.alert_id is not None:
                    sent[row.alert_id].append(row)
        told = [Told(a, n, sent[a.id] if sent is not None else None) for a, n in page]
        return told, page[-1][0].id if len(rows) > limit else None

    # -- rules ---------------------------------------------------------------------------------

    @staticmethod
    def _checked(kind: AlertKind, amount: Decimal | None, percent: bool) -> Decimal | None:
        if kind in _NEEDS_AMOUNT and amount is None:
            raise UnprocessableProblem(_AMOUNT_NEEDED, extra={"code": "amount_needed"})
        if percent and kind is not AlertKind.COST_RISE:
            raise UnprocessableProblem(
                "Only a price rise can be given in percent.", extra={"code": "no_percent"}
            )
        return amount if kind in _TAKES_AMOUNT else None

    async def add_rule(
        self, project_id: uuid.UUID, kind: AlertKind, amount: Decimal | None, *, percent: bool
    ) -> AlertRule:
        """Add a rule. One that is passed already is raised at once."""
        user_id = self.ctx.require_user()
        project = await self._project(project_id, Permission.PROJECT_SETTINGS_UPDATE)
        await self._room(AlertRule, project_id, MOST_RULES, "alerts")
        amount = self._checked(kind, amount, percent)
        await self._only_one(project_id, kind, amount, percent)
        rule = AlertRule(
            project_id=project_id,
            kind=kind,
            amount=amount,
            percent=percent,
            enabled=True,
            seen={},
            created_by=user_id,
        )
        self.ctx.db.add(rule)
        await self.ctx.db.flush()
        await self._audit("alert_rule.created", project, rule, kind=kind.value)
        return await self._looked(rule)

    async def change_rule(
        self,
        rule_id: uuid.UUID,
        *,
        amount: Decimal | None,
        percent: bool | None,
        enabled: bool | None,
        given: frozenset[str],
    ) -> AlertRule:
        """Change a rule; ``given`` names what is changed. Its open alert ends without a word."""
        self.ctx.require_user()
        rule, project = await self._rule(rule_id)
        if "amount" in given or "percent" in given:
            wanted = percent if percent is not None else rule.percent
            new = amount if "amount" in given else rule.amount
            new = self._checked(rule.kind, new, wanted)
            await self._only_one(rule.project_id, rule.kind, new, wanted, but=rule.id)
            rule.amount, rule.percent = new, wanted
        if enabled is not None:
            rule.enabled = enabled
        # It starts afresh: what an old limit saw says nothing about the new one.
        rule.seen = {}
        await self._end(rule, "The alert was changed.")
        await self._audit("alert_rule.updated", project, rule, changed=sorted(given))
        return await self._looked(rule)

    async def _looked(self, rule: AlertRule) -> AlertRule:
        await self.ctx.commit()
        await look_quietly(self.ctx.services.sessionmaker, rule.project_id)
        await self.ctx.db.refresh(rule)
        return rule

    async def _end(self, rule: AlertRule, ending: str) -> None:
        found = await self.ctx.db.execute(
            select(Alert).where(Alert.rule_id == rule.id, Alert.closed_at.is_(None))
        )
        for alert in found.scalars():
            alert.closed_at, alert.ending = datetime.now(UTC), ending
        await self.ctx.db.flush()

    async def delete_rule(self, rule_id: uuid.UUID) -> None:
        """Remove a rule. What it raised stays in the history."""
        self.ctx.require_user()
        rule, project = await self._rule(rule_id)
        await self._end(rule, "The alert was removed.")
        await self._audit("alert_rule.deleted", project, rule, kind=rule.kind.value)
        await self.ctx.db.execute(delete(AlertRule).where(AlertRule.id == rule_id))
        await self.ctx.commit()

    # -- channels ------------------------------------------------------------------------------

    async def _only_one(
        self,
        project_id: uuid.UUID,
        kind: AlertKind,
        amount: Decimal | None,
        percent: bool,
        *,
        but: uuid.UUID | None = None,
    ) -> None:
        """Refuse a second rule for the same thing: it would send every message twice."""
        found = await self.ctx.db.scalars(
            select(AlertRule).where(AlertRule.project_id == project_id, AlertRule.kind == kind)
        )
        if any((r.amount, r.percent) == (amount, percent) and r.id != but for r in found):
            raise ConflictProblem(
                "The project has this alert already.", extra={"code": "alert_exists"}
            )

    async def _room(
        self, model: type[AlertRule] | type[AlertChannel], project_id: uuid.UUID, most: int, of: str
    ) -> None:
        query = select(func.count()).select_from(model).where(model.project_id == project_id)
        if (await self.ctx.db.scalar(query) or 0) >= most:
            raise ConflictProblem(
                f"A project can have {most} {of}.", extra={"code": "too_many", "most": most}
            )

    async def _members(self, project: Project, emails: Sequence[str]) -> list[str]:
        """Return the addresses, which have to be members': alerts tell what a project costs."""
        if not emails:
            raise UnprocessableProblem("Give at least one address.", extra={"code": "no_address"})
        rows = await OrgRepository(self.ctx.db).list_members_with_users(project.org_id)
        known = {user.email.lower() for _, user in rows}
        asked = list(dict.fromkeys(e.strip().lower() for e in emails))
        strangers = [e for e in asked if e not in known]
        if strangers:
            raise UnprocessableProblem(
                f"Not a member of this organisation: {', '.join(strangers)[:300]}.",
                extra={"code": "not_a_member"},
            )
        return asked

    def _set_address(self, channel: AlertChannel, url: str | None) -> None:
        if url is None:
            raise UnprocessableProblem("Give the address.", extra={"code": "no_address"})
        try:
            checked = check_address(url)
        except OutboundError as exc:
            raise UnprocessableProblem(str(exc), extra={"code": "bad_address"}) from exc
        channel.host = checked.host[:255]
        channel.url_enc = self.ctx.services.secret_box.seal(str(checked).encode("utf-8"))

    def _new_key(self, channel: AlertChannel) -> str | None:
        """Give a webhook a signing key; return it, the one time it can be seen."""
        key = f"whsec_{secrets.token_urlsafe(32)}" if channel.kind is _WEBHOOK else ""
        channel.signing_key_enc = self.ctx.services.secret_box.seal(key.encode("ascii"))
        return key or None

    async def add_channel(
        self,
        project_id: uuid.UUID,
        kind: AlertChannelKind,
        name: str,
        *,
        emails: Sequence[str],
        url: str | None,
    ) -> tuple[AlertChannel, str | None]:
        """Add a place alerts go to; return it with the signing key of a webhook."""
        user_id = self.ctx.require_user()
        project = await self._project(project_id, Permission.PROJECT_SETTINGS_UPDATE)
        await self._room(AlertChannel, project_id, MOST_CHANNELS, "places for alerts to go")
        channel = AlertChannel(
            project_id=project_id,
            kind=kind,
            name=name.strip(),
            emails=[],
            enabled=True,
            created_by=user_id,
        )
        key = None
        if kind is AlertChannelKind.EMAIL:
            channel.emails = await self._members(project, emails)
        else:
            self._set_address(channel, url)
            key = self._new_key(channel)
        self.ctx.db.add(channel)
        await self.ctx.db.flush()
        await self._audit(
            "alert_channel.created", project, channel, kind=kind.value, host=channel.host
        )
        await self.ctx.commit()
        return channel, key

    async def change_channel(
        self,
        channel_id: uuid.UUID,
        *,
        name: str | None = None,
        emails: Sequence[str] | None = None,
        url: str | None = None,
        enabled: bool | None = None,
        new_key: bool = False,
    ) -> tuple[AlertChannel, str | None]:
        """Change a channel; ``None`` keeps a value. A new signing key is returned once."""
        self.ctx.require_user()
        channel, project = await self._channel(channel_id)
        mail = channel.kind is AlertChannelKind.EMAIL
        if (mail and (url is not None or new_key)) or (not mail and emails is not None):
            raise UnprocessableProblem(
                "This does not fit the kind of channel.", extra={"code": "wrong_kind"}
            )
        if new_key and channel.kind is not _WEBHOOK:
            raise UnprocessableProblem(
                "Only a webhook has a signing key.", extra={"code": "wrong_kind"}
            )
        changed = {"name": name, "emails": emails, "url": url, "enabled": enabled}
        if name is not None:
            channel.name = name.strip()
        if emails is not None:
            channel.emails = await self._members(project, emails)
        if url is not None:
            self._set_address(channel, url)
        if enabled is not None:
            channel.enabled = enabled
        key = self._new_key(channel) if new_key else None
        names = sorted([k for k, v in changed.items() if v is not None] + ["key"] * new_key)
        await self._audit("alert_channel.updated", project, channel, changed=names)
        await self.ctx.commit()
        await self.ctx.db.refresh(channel)
        return channel, key

    async def delete_channel(self, channel_id: uuid.UUID) -> None:
        """Remove a channel with its address. The log of what was sent keeps its name."""
        self.ctx.require_user()
        channel, project = await self._channel(channel_id)
        await self._audit("alert_channel.deleted", project, channel, kind=channel.kind.value)
        await self.ctx.db.execute(delete(AlertChannel).where(AlertChannel.id == channel_id))
        await self.ctx.commit()

    async def test(self, channel_id: uuid.UUID) -> list[AlertDelivery]:
        """Send a test now; return how it went for each receiver."""
        user_id = self.ctx.require_user()
        channel, project = await self._channel(channel_id)
        services = self.ctx.services
        key, window = f"alert-test:{user_id}", services.settings.login_window_seconds
        if not await services.rate_limiter.hit(key, TESTS_PER_WINDOW, window):
            raise TooManyRequestsProblem.after(
                "Too many tests.", await services.rate_limiter.retry_after(key)
            )
        mail = channel.kind is AlertChannelKind.EMAIL
        rows = [
            AlertDelivery(
                project_id=project.id,
                channel_id=channel.id,
                channel_name=channel.name,
                receiver=receiver,
                moment=AlertMoment.TEST,
                status=AlertDeliveryStatus.PENDING,
                attempts=1,
                # Later than this request takes, so the sender does not take it as well.
                next_try_at=datetime.now(UTC) + _LATER,
            )
            for receiver in (channel.emails if mail else [channel.host or ""])
        ]
        self.ctx.db.add_all(rows)
        await self._audit("alert_channel.tested", project, channel, kind=channel.kind.value)
        await self.ctx.commit()
        for row in rows:
            await deliver(services, row.id, once=True)
            await self.ctx.db.refresh(row)
        return rows
