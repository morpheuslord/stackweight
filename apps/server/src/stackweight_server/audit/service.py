"""Records privileged actions in the audit log."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.principal import Principal
from stackweight_server.db.models.enums import ActorType
from stackweight_server.repositories.audit import AuditRepository


def client_ip(request: Request | None) -> str | None:
    """Return the client address of a request, if there is one."""
    if request is None or request.client is None:
        return None
    return request.client.host[:64]


class AuditService:
    """Writes audit events in the caller's transaction.

    Args:
        session: Database session; the event is committed with the change it describes.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every write."""
        self._repo = AuditRepository(session)

    async def record(
        self,
        principal: Principal | None,
        action: str,
        target_type: str,
        target_id: uuid.UUID | None,
        *,
        org_id: uuid.UUID | None,
        data: dict[str, Any] | None = None,
        request: Request | None = None,
    ) -> None:
        """Record one event.

        Args:
            principal: Who acted; ``None`` records the system as the actor.
            action: Dotted verb such as ``org.member.added``.
            target_type: Kind of object acted on (``user``, ``project``, ``invite`` ...).
            target_id: The object acted on.
            org_id: The organisation, or ``None`` for instance events.
            data: Extra details. Never put secrets here.
            request: The HTTP request, for the client address and user agent.
        """
        if principal is None:
            actor_type, actor_id = ActorType.SYSTEM, None
        elif principal.kind == "agent_key":
            actor_type, actor_id = ActorType.AGENT_KEY, principal.agent_key_id
        else:
            actor_type, actor_id = ActorType.USER, principal.user_id
        details = dict(data or {})
        if principal is not None and principal.on_behalf_of is not None:
            details["on_behalf_of"] = str(principal.on_behalf_of)
        user_agent = request.headers.get("user-agent", "")[:512] if request else None
        await self._repo.add(
            org_id=org_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            data=details,
            ip=client_ip(request),
            user_agent=user_agent or None,
        )
