"""Audit events."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import AuditEvent, User
from stackweight_server.db.models.enums import ActorType

#: The most events one query returns.
MAX_AUDIT_PAGE = 500


class AuditRepository:
    """Writes and filters audit events."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def add(
        self,
        *,
        org_id: uuid.UUID | None,
        actor_type: ActorType,
        actor_id: uuid.UUID | None,
        action: str,
        target_type: str,
        target_id: uuid.UUID | None,
        data: dict[str, Any],
        ip: str | None,
        user_agent: str | None,
    ) -> AuditEvent:
        """Store one audit event."""
        event = AuditEvent(
            org_id=org_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            data=data,
            ip=ip,
            user_agent=user_agent,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_for_org(
        self,
        org_id: uuid.UUID,
        *,
        actor_id: uuid.UUID | None = None,
        action: str | None = None,
        before: datetime | None = None,
        limit: int = 100,
    ) -> list[AuditEvent]:
        """Return an organisation's events, newest first, filtered by actor, action and time.

        Args:
            org_id: The organisation.
            actor_id: Only events by this actor.
            action: Only events with this action name.
            before: Only events strictly before this time.
            limit: At most this many events, capped at ``MAX_AUDIT_PAGE``.
        """
        return await self.list_events(
            AuditFilter(org_id=org_id, actor_id=actor_id, action=action, before=before),
            limit=limit,
        )

    async def list_events(self, where: AuditFilter, *, limit: int = 100) -> list[AuditEvent]:
        """Return events matching ``where``, newest first.

        ``org_id=None`` selects instance events, which belong to no organisation. Pages
        follow each other with ``before`` and ``before_id`` set to the last event of the
        previous page, so events recorded in the same instant are neither lost nor repeated.
        """
        query = select(AuditEvent)
        if where.org_id is None:
            query = query.where(AuditEvent.org_id.is_(None))
        else:
            query = query.where(AuditEvent.org_id == where.org_id)
        if where.actor_id is not None:
            query = query.where(AuditEvent.actor_id == where.actor_id)
        if where.action is not None:
            query = query.where(AuditEvent.action == where.action)
        if where.action_prefix is not None:
            families = [p for p in where.action_prefix.split(",") if p]
            query = query.where(
                or_(*(AuditEvent.action.startswith(p, autoescape=True) for p in families))
            )
        if where.target_type is not None:
            query = query.where(AuditEvent.target_type == where.target_type)
        if where.target_id is not None:
            query = query.where(AuditEvent.target_id == where.target_id)
        if where.after is not None:
            query = query.where(AuditEvent.at >= where.after)
        if where.before is not None and where.before_id is not None:
            query = query.where(
                tuple_(AuditEvent.at, AuditEvent.id) < tuple_(where.before, where.before_id)
            )
        elif where.before_id is not None:
            last = select(AuditEvent.at, AuditEvent.id).where(AuditEvent.id == where.before_id)
            query = query.where(tuple_(AuditEvent.at, AuditEvent.id) < last.scalar_subquery())
        elif where.before is not None:
            query = query.where(AuditEvent.at < where.before)
        query = query.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(
            max(1, min(limit, MAX_AUDIT_PAGE))
        )
        result = await self.session.execute(query)
        return list(result.scalars())

    async def actions(self, org_id: uuid.UUID | None) -> list[str]:
        """Return the distinct action names recorded for an organisation (or the instance)."""
        query = select(AuditEvent.action).distinct().order_by(AuditEvent.action)
        if org_id is None:
            query = query.where(AuditEvent.org_id.is_(None))
        else:
            query = query.where(AuditEvent.org_id == org_id)
        return list((await self.session.execute(query)).scalars())

    async def actors(self, events: list[AuditEvent]) -> dict[uuid.UUID, User]:
        """Return the people who acted in ``events``, by the actor's id, in one query.

        What a personal key did was done by its person, so its id leads to them.
        """
        who: dict[uuid.UUID, uuid.UUID] = {}
        for event in events:
            behind = (event.data or {}).get("on_behalf_of")
            if event.actor_id is not None:
                who[event.actor_id] = uuid.UUID(behind) if behind else event.actor_id
        if not who:
            return {}
        result = await self.session.execute(select(User).where(User.id.in_(who.values())))
        users = {u.id: u for u in result.scalars()}
        return {actor: users[person] for actor, person in who.items() if person in users}


@dataclass(frozen=True, slots=True)
class AuditFilter:
    """Which audit events to return. Unset fields do not filter.

    Attributes:
        org_id: The organisation, or ``None`` for instance events.
        actor_id: Only events by this actor.
        action: Only this exact action.
        action_prefix: Only actions starting with this text, such as ``invite.``, or with one of
            several with commas between them.
        target_type: Only events on this kind of object.
        target_id: Only events on this object.
        after: Only events at or after this time.
        before: Only events before this time (and before ``before_id`` at the same time).
        before_id: The id of the last event of the previous page.
    """

    org_id: uuid.UUID | None
    actor_id: uuid.UUID | None = None
    action: str | None = None
    action_prefix: str | None = None
    target_type: str | None = None
    target_id: uuid.UUID | None = None
    after: datetime | None = None
    before: datetime | None = None
    before_id: uuid.UUID | None = None
