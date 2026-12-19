"""Sign-in, sign-out, the current user and password changes."""

from __future__ import annotations

from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.api.v1.schemas import StrictModel, UserOut
from stackweight_server.audit.service import AuditService
from stackweight_server.auth.cookies import clear_session_cookies, set_session_cookies
from stackweight_server.auth.deps import (
    AuthDep,
    DbSession,
    EnrollingAuth,
    Services,
    client_host,
    require_user,
)
from stackweight_server.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from stackweight_server.db.models import User
from stackweight_server.problems import TooManyRequestsProblem, UnauthorizedProblem
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.state import AppServices

router = APIRouter(prefix="/auth", tags=["auth"])
_log = structlog.get_logger(__name__)

_BAD_CREDENTIALS = "The email or password is not correct."
_PASSWORD_WINDOW_LIMIT = 10

Email = Annotated[str, Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")]
LoginPassword = Annotated[str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)]
NewPassword = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)]


class LoginIn(StrictModel):
    """Email and password."""

    email: Email
    password: LoginPassword


class SessionOut(StrictModel):
    """A started session: the user and the CSRF token to send with unsafe requests."""

    user: UserOut
    csrf_token: str
    mfa_enrolment_required: bool = False


class MfaChallengeOut(StrictModel):
    """The password was right and a second factor is needed."""

    mfa_required: Literal[True] = True
    mfa_token: str


class PasswordChangeIn(StrictModel):
    """The current password and the new one."""

    current_password: LoginPassword
    new_password: NewPassword


async def _rate_limit(services: AppServices, key: str, limit: int) -> None:
    window = services.settings.login_window_seconds
    if not await services.rate_limiter.hit(key, limit, window):
        retry = await services.rate_limiter.retry_after(key)
        raise TooManyRequestsProblem(
            "Too many attempts. Wait and try again.",
            headers={"Retry-After": str(retry)},
        )


async def start_session(
    services: AppServices,
    request: Request,
    response: Response,
    user: User,
    *,
    mfa_enrolment_required: bool = False,
) -> SessionOut:
    """Create a session for ``user`` and set its cookies on ``response``."""
    token, data = await services.sessions.create(
        user.id,
        client_host(request),
        request.headers.get("user-agent", ""),
        mfa_enrolment_required=mfa_enrolment_required,
    )
    set_session_cookies(response, token, data.csrf_token, services.sessions.absolute_lifetime)
    return SessionOut(
        user=UserOut.of(user),
        csrf_token=data.csrf_token,
        mfa_enrolment_required=mfa_enrolment_required,
    )


async def complete_sign_in(
    services: AppServices, db: AsyncSession, request: Request, response: Response, user: User
) -> SessionOut | MfaChallengeOut:
    """Finish a sign-in whose first factor passed.

    Users with TOTP get a challenge instead of a session. Users without it, in an organisation
    that requires a second factor, get a session that can only enrol one.
    """
    if user.totp_enabled:
        return MfaChallengeOut(mfa_token=await services.mfa.issue(user.id))
    required = await OrgRepository(db).any_requires_mfa(user.id)
    return await start_session(services, request, response, user, mfa_enrolment_required=required)


@router.post(
    "/login",
    summary="Sign in with email and password",
    responses={
        401: {"description": "Wrong email or password"},
        429: {"description": "Too many attempts"},
    },
)
async def login(
    body: LoginIn, request: Request, response: Response, services: Services, db: DbSession
) -> SessionOut | MfaChallengeOut:
    """Check the password and start a session, or ask for the second factor."""
    await _rate_limit(
        services,
        f"login:{body.email.lower()}:{client_host(request)}",
        services.settings.login_attempts_per_window,
    )
    users = UserRepository(db)
    user = await users.get_by_email(body.email)
    if user is None or user.password_hash is None or user.disabled_at is not None:
        services.passwords.verify_dummy(body.password)
        _log.info("login_failed")
        raise UnauthorizedProblem(_BAD_CREDENTIALS)
    if not services.passwords.verify(user.password_hash, body.password):
        _log.info("login_failed", user_id=str(user.id))
        raise UnauthorizedProblem(_BAD_CREDENTIALS)
    if services.passwords.needs_rehash(user.password_hash):
        user.password_hash = services.passwords.hash(body.password)
        await db.commit()
    _log.info("password_accepted", user_id=str(user.id))
    return await complete_sign_in(services, db, request, response, user)


@router.post("/logout", status_code=204, summary="Sign out")
async def logout(auth: EnrollingAuth, services: Services, response: Response) -> Response:
    """End the current session and clear its cookies."""
    require_user(auth)
    if auth.token is not None:
        await services.sessions.revoke(auth.token)
    clear_session_cookies(response)
    response.status_code = 204
    return response


@router.get("/me", summary="The signed-in user")
async def me(auth: EnrollingAuth) -> UserOut:
    """Return the signed-in user."""
    return UserOut.of(require_user(auth))


@router.post(
    "/password",
    summary="Change the password",
    responses={401: {"description": "The current password is wrong"}},
)
async def change_password(
    body: PasswordChangeIn,
    auth: AuthDep,
    request: Request,
    response: Response,
    services: Services,
    db: DbSession,
) -> SessionOut:
    """Change the password, end every session of the user and start a new one for the caller."""
    user = require_user(auth)
    await _rate_limit(services, f"password:{user.id}", _PASSWORD_WINDOW_LIMIT)
    if user.password_hash is None or not services.passwords.verify(
        user.password_hash, body.current_password
    ):
        raise UnauthorizedProblem("The current password is not correct.")
    user.password_hash = services.passwords.hash(body.new_password)
    await AuditService(db).record(
        auth.principal, "user.password_changed", "user", user.id, org_id=None, request=request
    )
    await db.commit()
    await services.sessions.revoke_all(user.id)
    return await start_session(services, request, response, user)
