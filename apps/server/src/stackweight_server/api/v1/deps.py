"""Dependencies shared by the resource routers."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from stackweight_server.auth.deps import DbSession, PrincipalDep, Services
from stackweight_server.services.context import ServiceContext


def get_context(
    request: Request, principal: PrincipalDep, services: Services, db: DbSession
) -> ServiceContext:
    """Return the service context of an authenticated request."""
    return ServiceContext(principal=principal, db=db, services=services, request=request)


Context = Annotated[ServiceContext, Depends(get_context)]
