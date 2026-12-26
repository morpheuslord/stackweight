"""Sign-in, sign-out, the current user and password changes."""

from __future__ import annotations

from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, BackgroundTasks, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.api.v1.schemas import Email, StrictModel, UserOut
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
from stackweight_server.services.password_reset import (
    MAX_TOKEN_LENGTH,
    complete_reset,
    deliver_reset_link,
    find_live_token,
)
from stackweight_server.state import AppServices

router = APIRouter(prefix="/auth", tags=["auth"])
_log = structlog.get_logger(__name__)

_BAD_CREDENTIALS = "The email or password is not correct."
_PASSWORD_WINDOW_LIMIT = 10
#: Reset requests allowed per client address, and per email address, in one window.
RESET_REQUESTS_PER_IP = 10
RESET_REQUESTS_PER_EMAIL = 5
#: Reset link checks and uses allowed per client address in one window.
RESET_CONFIRMS_PER_IP = 20
RESET_REQUESTED = (
    "If an account uses that address and can reset its password, a reset link is on its way. "
    "It works once, for 30 minutes."
)

LoginPassword = Annotated[str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)]
NewPassword = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)]


class LoginIn(StrictModel):
    """Email, password and whether to keep the session after the browser closes."""

    email: Email
    password: LoginPassword
    remember: bool | None = None
    """"Keep me signed in": a persistent cookie for ``SESSION_REMEMBER_DAYS``. Left out or
    false, the cookie ends with the browser and the session after ``SESSION_IDLE_HOURS``
    idle."""


class MeOut(UserOut):
    """The signed-in user, and whether a second factor has to be set up first.

    An organisation can start to require one while people are signed in, so this is worked out
    on every call, not only at sign-in.
    """

    mfa_enrolment_required: bool


class SessionOut(StrictModel):
    """A started session: the user and the CSRF token to send with unsafe requests."""

    user: UserOut
    csrf_token: str
    mfa_enrolment_required: bool = False


class MfaChallengeOut(StrictModel):
    """The password was right and a second factor is needed."""

    mfa_required: Literal[True] = True
    mfa_token: str


class OidcConfigOut(BaseModel):
    """Single sign-on as the sign-in page sees it."""

    enabled: bool


class AuthConfigOut(BaseModel):
    """What the sign-in page may offer. Readable without signing in."""

    oidc: OidcConfigOut
    password_reset: bool
    """Whether "Forgot it?" works: mail is configured, so reset links can be sent."""
    remember_days: int
    """How long "Keep me signed in" keeps a session, in days."""


ResetToken = Annotated[str, Field(min_length=16, max_length=MAX_TOKEN_LENGTH)]


class PasswordResetRequestIn(StrictModel):
    """The address of the account whose password was forgotten."""

    email: Email


class PasswordResetRequestOut(BaseModel):
    """The same answer for every address, whether or not it has an account."""

    detail: str


class PasswordResetCheckIn(StrictModel):
    """A token from a reset link."""

    token: ResetToken


class PasswordResetConfirmIn(StrictModel):
    """A token from a reset link and the new password."""

    token: ResetToken
    new_password: NewPassword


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
    remember: bool = False,
) -> SessionOut:
    """Create a session for ``user`` and set its cookies on ``response``.

    A remembered session gets persistent cookies; any other gets browser-session cookies.
    """
    token, data = await services.sessions.create(
        user.id,
        client_host(request),
        request.headers.get("user-agent", ""),
        mfa_enrolment_required=mfa_enrolment_required,
        remember=remember,
    )
    set_session_cookies(response, token, data.csrf_token, services.sessions.cookie_lifetime(data))
    return SessionOut(
        user=UserOut.of(user),
        csrf_token=data.csrf_token,
        mfa_enrolment_required=mfa_enrolment_required,
    )


async def complete_sign_in(
    services: AppServices,
    db: AsyncSession,
    request: Request,
    response: Response,
    user: User,
    *,
    remember: bool = False,
) -> SessionOut | MfaChallengeOut:
    """Finish a sign-in whose first factor passed.

    Users with TOTP get a challenge instead of a session; the challenge carries ``remember``
    to the second step. Users without it, in an organisation that requires a second factor,
    get a session that can only enrol one.
    """
    if user.totp_enabled:
        return MfaChallengeOut(mfa_token=await services.mfa.issue(user.id, remember=remember))
    required = await OrgRepository(db).any_requires_mfa(user.id)
    return await start_session(
        services, request, response, user, mfa_enrolment_required=required, remember=remember
    )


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
    return await complete_sign_in(
        services, db, request, response, user, remember=bool(body.remember)
    )


@router.get("/config", summary="What the sign-in page may offer")
async def auth_config(services: Services) -> AuthConfigOut:
    """Return whether single sign-on and password resets are available. No sign-in needed."""
    settings = services.settings
    return AuthConfigOut(
        oidc=OidcConfigOut(enabled=settings.oidc_enabled),
        password_reset=services.mailer.enabled,
        remember_days=services.sessions.remembered_lifetime.days,
    )


@router.post(
    "/password-reset/request",
    status_code=202,
    summary="Ask for a password reset link",
    responses={429: {"description": "Too many requests from this address or for this email"}},
)
async def request_password_reset(
    body: PasswordResetRequestIn,
    request: Request,
    background: BackgroundTasks,
    services: Services,
) -> PasswordResetRequestOut:
    """Email a single-use reset link valid for 30 minutes, when the account can use one.

    The answer is the same for every address, and the account lookup and the mail happen
    after it is sent, so the endpoint does not reveal who has an account. Disabled accounts
    and accounts that sign in only with single sign-on get no mail. Without a mail provider
    nothing is sent.
    """
    host = client_host(request)
    await _rate_limit(services, f"reset-request-ip:{host}", RESET_REQUESTS_PER_IP)
    await _rate_limit(
        services, f"reset-request-email:{body.email.lower()}", RESET_REQUESTS_PER_EMAIL
    )
    background.add_task(_deliver_reset_link, services, body.email, host, request)
    return PasswordResetRequestOut(detail=RESET_REQUESTED)


async def _deliver_reset_link(
    services: AppServices, email: str, host: str, request: Request
) -> None:
    try:
        await deliver_reset_link(services, email, host, request)
    except Exception:  # pylint: disable=broad-exception-caught  # after the response; log only
        _log.exception("password_reset_failed")


@router.post(
    "/password-reset/check",
    status_code=204,
    summary="Check a password reset link",
    responses={
        400: {"description": "The link is unknown, used, replaced or expired"},
        429: {"description": "Too many attempts"},
    },
)
async def check_password_reset(
    body: PasswordResetCheckIn, request: Request, services: Services, db: DbSession
) -> Response:
    """Answer 204 when the reset link still works, so the page can say so before typing."""
    await _rate_limit(services, f"reset-confirm:{client_host(request)}", RESET_CONFIRMS_PER_IP)
    await find_live_token(db, body.token)
    return Response(status_code=204)


@router.post(
    "/password-reset/confirm",
    status_code=204,
    summary="Choose a new password with a reset link",
    responses={
        400: {"description": "The link is unknown, used, replaced or expired"},
        429: {"description": "Too many attempts"},
    },
)
async def confirm_password_reset(
    body: PasswordResetConfirmIn, request: Request, services: Services, db: DbSession
) -> Response:
    """Set the new password, use up the link and end every session of the account.

    Nobody is signed in: the person signs in with the new password next, and with their
    second factor when they have one, which a reset leaves on.
    """
    await _rate_limit(services, f"reset-confirm:{client_host(request)}", RESET_CONFIRMS_PER_IP)
    await complete_reset(services, db, body.token, body.new_password, request)
    return Response(status_code=204)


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
async def me(auth: EnrollingAuth, db: DbSession) -> MeOut:
    """Return the signed-in user."""
    user = require_user(auth)
    required = not user.totp_enabled and await OrgRepository(db).any_requires_mfa(user.id)
    return MeOut(**UserOut.of(user).model_dump(), mfa_enrolment_required=required)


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
    """Change the password, end every session of the user and start a new one for the caller.

    The new session is remembered when the caller's session was.
    """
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
    remember = auth.session.remember if auth.session is not None else False
    return await start_session(services, request, response, user, remember=remember)
