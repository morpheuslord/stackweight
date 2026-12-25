"""FastAPI dependencies that authenticate the caller."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.auth.cookies import SESSION_COOKIE
from stackweight_server.auth.csrf import check_csrf
from stackweight_server.auth.principal import Principal
from stackweight_server.auth.sessions import SessionData
from stackweight_server.db.models import User
from stackweight_server.db.session import get_session
from stackweight_server.problems import ForbiddenProblem, UnauthorizedProblem
from stackweight_server.rbac.authorizer import Authorizer
from stackweight_server.repositories.users import UserRepository
from stackweight_server.state import AppServices

_SIGN_IN = "Sign in to continue."


def get_services(request: Request) -> AppServices:
    """Return the application's shared services."""
    services: AppServices = request.app.state.services
    return services


Services = Annotated[AppServices, Depends(get_services)]
DbSession = Annotated[AsyncSession, Depends(get_session)]


def client_host(request: Request) -> str:
    """Return the client address, or an empty string when unknown."""
    return request.client.host if request.client else ""


@dataclass(frozen=True, slots=True)
class Authentication:
    """The result of authenticating one request.

    Attributes:
        principal: Who is calling.
        user: The user row, for session callers.
        token: The session token, for session callers.
        session: The stored session, for session callers.
    """

    principal: Principal
    user: User | None = None
    token: str | None = None
    session: SessionData | None = None


async def _authenticate(
    request: Request, services: AppServices, db: AsyncSession
) -> Authentication:
    authorization = request.headers.get("authorization")
    if authorization is not None:
        scheme, _, credential = authorization.partition(" ")
        if scheme.lower() != "bearer" or not credential.startswith("swk_"):
            raise UnauthorizedProblem(_SIGN_IN, headers={"WWW-Authenticate": "Bearer"})
        key = await AgentKeyService(db).authenticate(credential.strip(), client_host(request))
        if key is None:
            raise UnauthorizedProblem(
                "The agent key is not valid.", headers={"WWW-Authenticate": "Bearer"}
            )
        if key.user_id is not None:
            person = await UserRepository(db).get(key.user_id)
            if person is None or person.disabled_at is not None:
                raise UnauthorizedProblem(
                    "The agent key is not valid.", headers={"WWW-Authenticate": "Bearer"}
                )
        await db.commit()
        return Authentication(
            Principal.for_agent_key(key.id, key.project_id, key.scopes, on_behalf_of=key.user_id)
        )

    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise UnauthorizedProblem(_SIGN_IN)
    data = await services.sessions.get(token)
    if data is None:
        raise UnauthorizedProblem(_SIGN_IN)
    user = await UserRepository(db).get(data.user_id)
    if user is None or user.disabled_at is not None:
        await services.sessions.revoke(token)
        raise UnauthorizedProblem(_SIGN_IN)
    check_csrf(request, data)
    principal = Principal.for_user(user.id, is_superadmin=user.is_superadmin)
    return Authentication(principal, user=user, token=token, session=data)


async def authentication(request: Request, services: Services, db: DbSession) -> Authentication:
    """Authenticate the caller by session cookie or agent key bearer token.

    Cookie-authenticated unsafe requests must carry a valid CSRF token. The result is cached
    for the request.

    Raises:
        UnauthorizedProblem: No valid credentials.
        ForbiddenProblem: The CSRF token is missing or wrong.
    """
    cached = getattr(request.state, "authentication", None)
    if isinstance(cached, Authentication):
        return cached
    result = await _authenticate(request, services, db)
    request.state.authentication = result
    return result


async def enrolling_authentication(
    auth: Annotated[Authentication, Depends(authentication)],
) -> Authentication:
    """Like ``authentication``, for the few endpoints open while MFA enrolment is pending."""
    return auth


async def full_authentication(
    auth: Annotated[Authentication, Depends(authentication)],
) -> Authentication:
    """Authentication that refuses sessions still waiting for MFA enrolment.

    Raises:
        ForbiddenProblem: The user must enrol a second factor first.
    """
    if auth.session is not None and auth.session.mfa_enrolment_required:
        raise ForbiddenProblem(
            "An organisation you belong to requires two-factor authentication. "
            "Set up an authenticator app to continue.",
            extra={"code": "mfa_enrolment_required"},
        )
    return auth


async def current_principal(
    auth: Annotated[Authentication, Depends(full_authentication)],
) -> Principal:
    """Return the caller: a user with a session or an agent key."""
    return auth.principal


async def require_csrf(
    request: Request, auth: Annotated[Authentication, Depends(authentication)]
) -> None:
    """Check the CSRF token of a cookie-authenticated unsafe request.

    ``authentication`` already does this for every authenticated request; this dependency
    exists for routes that want the check stated in their signature.
    """
    if auth.session is not None:
        check_csrf(request, auth.session)


def require_user(auth: Authentication) -> User:
    """Return the user of a session, refusing agent keys with 403."""
    if auth.user is None:
        raise ForbiddenProblem(
            "Agent keys cannot do this; it needs a signed-in user.",
            extra={"code": "agent_key_not_allowed"},
        )
    return auth.user


async def current_user(auth: Annotated[Authentication, Depends(full_authentication)]) -> User:
    """Return the signed-in user; agent keys are refused with 403."""
    return require_user(auth)


async def current_user_enrolling(
    auth: Annotated[Authentication, Depends(enrolling_authentication)],
) -> User:
    """Return the signed-in user, also while MFA enrolment is pending."""
    return require_user(auth)


PrincipalDep = Annotated[Principal, Depends(current_principal)]
CurrentUser = Annotated[User, Depends(current_user)]
EnrollingUser = Annotated[User, Depends(current_user_enrolling)]
AuthDep = Annotated[Authentication, Depends(full_authentication)]
EnrollingAuth = Annotated[Authentication, Depends(enrolling_authentication)]


def get_authorizer(db: DbSession) -> Authorizer:
    """Return an authoriser for this request; its permission lookups are cached."""
    return Authorizer(db)


AuthorizerDep = Annotated[Authorizer, Depends(get_authorizer)]


async def optional_authentication(
    request: Request, services: Services, db: DbSession
) -> Authentication | None:
    """Authenticate when credentials are present; a missing or stale session gives ``None``.

    Raises:
        UnauthorizedProblem: A bearer token is present and not valid.
        ForbiddenProblem: A valid session without a matching CSRF token on an unsafe request.
    """
    if request.headers.get("authorization") is None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token or await services.sessions.get(token) is None:
            return None
    return await authentication(request, services, db)


OptionalAuth = Annotated[Authentication | None, Depends(optional_authentication)]
