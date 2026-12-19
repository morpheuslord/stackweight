"""Audit events."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import AuditEvent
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
        query = select(AuditEvent).where(AuditEvent.org_id == org_id)
        if actor_id is not None:
            query = query.where(AuditEvent.actor_id == actor_id)
        if action is not None:
            query = query.where(AuditEvent.action == action)
        if before is not None:
            query = query.where(AuditEvent.at < before)
        query = query.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(
            max(1, min(limit, MAX_AUDIT_PAGE))
        )
        result = await self.session.execute(query)
        return list(result.scalars())
