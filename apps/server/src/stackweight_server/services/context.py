"""What every service method needs: the caller, the database and the permission checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.audit.service import AuditService
from stackweight_server.auth.principal import Principal
from stackweight_server.problems import ForbiddenProblem
from stackweight_server.rbac.authorizer import Authorizer
from stackweight_server.state import AppServices


@dataclass
class ServiceContext:
    """One caller's view of the server for the length of a request or job.

    Attributes:
        principal: Who is acting.
        db: Database session; services commit through ``commit``.
        services: Shared application services (settings, mailer, Redis).
        request: The HTTP request, when there is one, for audit details.
        authorizer: Permission checks, cached for this context.
    """

    principal: Principal
    db: AsyncSession
    services: AppServices
    request: Request | None = None
    authorizer: Authorizer = field(init=False)

    def __post_init__(self) -> None:
        """Create the authoriser on the same session."""
        self.authorizer = Authorizer(self.db)

    @property
    def user_id(self) -> uuid.UUID:
        """The acting user's id.

        Raises:
            ForbiddenProblem: The caller is an agent key.
        """
        return self.require_user()

    def require_user(self) -> uuid.UUID:
        """Return the acting user's id, refusing agent keys.

        Raises:
            ForbiddenProblem: The caller is an agent key.
        """
        if self.principal.user_id is None:
            raise ForbiddenProblem(
                "Agent keys cannot do this; it needs a signed-in user.",
                extra={"code": "agent_key_not_allowed"},
            )
        return self.principal.user_id

    async def audit(
        self,
        action: str,
        target_type: str,
        target_id: uuid.UUID | None,
        *,
        org_id: uuid.UUID | None,
        data: dict[str, Any] | None = None,
    ) -> None:
        """Record an audit event in the current transaction."""
        await AuditService(self.db).record(
            self.principal,
            action,
            target_type,
            target_id,
            org_id=org_id,
            data=data,
            request=self.request,
        )

    async def commit(self) -> None:
        """Commit the current transaction."""
        await self.db.commit()
