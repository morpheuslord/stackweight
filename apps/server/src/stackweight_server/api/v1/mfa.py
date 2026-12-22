"""TOTP second factor: enrolment, the sign-in step and removal."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import Field

from stackweight_server.api.v1.auth import SessionOut, start_session
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.audit.service import AuditService
from stackweight_server.auth.deps import AuthDep, DbSession, EnrollingAuth, Services, require_user
from stackweight_server.auth.mfa import MFA_COOKIE
from stackweight_server.auth.totp import TotpService
from stackweight_server.problems import (
    BadRequestProblem,
    ConflictProblem,
    TooManyRequestsProblem,
    UnauthorizedProblem,
)
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.state import AppServices

router = APIRouter(prefix="/auth/mfa/totp", tags=["auth"])

_COOKIE_PATH = "/api/v1/auth/mfa"
_USER_ATTEMPTS = 10
_BAD_CODE = "The code is not correct."

TotpCode = Annotated[str, Field(pattern=r"^\d{6}$")]
CodeOrRecovery = Annotated[str, Field(min_length=6, max_length=64)]


class TotpSetupOut(StrictModel):
    """A new secret for an authenticator app, and recovery codes shown only now."""

    secret_uri: str
    recovery_codes: list[str]


class TotpConfirmIn(StrictModel):
    """A code from the authenticator app, proving it holds the new secret."""

    code: TotpCode


class TotpVerifyIn(StrictModel):
    """The second sign-in step: the challenge from ``/auth/login`` and a code."""

    mfa_token: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    code: CodeOrRecovery
    remember: bool | None = None
    """"Keep me signed in". Left out, the choice made at the password step applies."""


class TotpDisableIn(StrictModel):
    """A current code or recovery code, needed to turn the second factor off."""

    code: CodeOrRecovery


def _totp(services: AppServices, db: DbSession) -> TotpService:
    return TotpService(db, services.secret_box, services.redis)


@router.post("/setup", summary="Start TOTP enrolment")
async def setup(auth: EnrollingAuth, services: Services, db: DbSession) -> TotpSetupOut:
    """Create a secret and recovery codes. The factor is active only after ``/confirm``."""
    user = require_user(auth)
    if user.totp_enabled:
        raise ConflictProblem("Two-factor authentication is already on.")
    uri, codes = await _totp(services, db).begin_enrolment(user)
    await db.commit()
    return TotpSetupOut(secret_uri=uri, recovery_codes=codes)


@router.post("/confirm", summary="Finish TOTP enrolment")
async def confirm(
    body: TotpConfirmIn,
    auth: EnrollingAuth,
    request: Request,
    response: Response,
    services: Services,
    db: DbSession,
) -> SessionOut:
    """Turn the factor on when the code matches, and replace the session with a full one."""
    user = require_user(auth)
    if not await _totp(services, db).confirm(user, body.code):
        raise BadRequestProblem(_BAD_CODE)
    await AuditService(db).record(
        auth.principal, "user.mfa_enabled", "user", user.id, org_id=None, request=request
    )
    await db.commit()
    if auth.token is not None:
        await services.sessions.revoke(auth.token)
    remember = auth.session.remember if auth.session is not None else False
    return await start_session(services, request, response, user, remember=remember)


@router.post(
    "/verify",
    summary="Second sign-in step",
    responses={401: {"description": "The code or challenge is not valid"}},
)
async def verify(
    body: TotpVerifyIn,
    request: Request,
    response: Response,
    services: Services,
    db: DbSession,
    sw_mfa: Annotated[str | None, Cookie()] = None,
) -> SessionOut:
    """Check the code for a pending sign-in and start the session.

    The challenge comes from the ``mfa_token`` field or, after single sign-on, the ``sw_mfa``
    cookie.
    """
    token = body.mfa_token or sw_mfa or ""
    user_id = await services.mfa.user_for(token)
    user = await UserRepository(db).get(user_id) if user_id else None
    if user is None or user.disabled_at is not None:
        raise UnauthorizedProblem(_BAD_CODE)
    limit_key = f"mfa:{user.id}"
    window = services.settings.login_window_seconds
    if not await services.rate_limiter.hit(limit_key, _USER_ATTEMPTS, window):
        raise TooManyRequestsProblem(
            "Too many attempts. Wait and try again.",
            headers={"Retry-After": str(await services.rate_limiter.retry_after(limit_key))},
        )
    if not await _totp(services, db).verify(user, body.code):
        await db.commit()
        raise UnauthorizedProblem(_BAD_CODE)
    await db.commit()
    remember = body.remember if body.remember is not None else await services.mfa.remembers(token)
    await services.mfa.finish(token)
    response.delete_cookie(MFA_COOKIE, path=_COOKIE_PATH, secure=True, httponly=True)
    return await start_session(services, request, response, user, remember=remember)


@router.delete("", status_code=204, summary="Turn TOTP off")
async def disable(
    body: TotpDisableIn, auth: AuthDep, request: Request, services: Services, db: DbSession
) -> Response:
    """Remove the second factor after checking a current code or a recovery code."""
    user = require_user(auth)
    if await OrgRepository(db).any_requires_mfa(user.id):
        raise ConflictProblem("An organisation you belong to requires two-factor authentication.")
    if not await _totp(services, db).verify(user, body.code):
        raise BadRequestProblem(_BAD_CODE)
    await _totp(services, db).disable(user)
    await AuditService(db).record(
        auth.principal, "user.mfa_disabled", "user", user.id, org_id=None, request=request
    )
    await db.commit()
    return Response(status_code=204)


def set_mfa_cookie(response: Response, token: str, max_age: int) -> None:
    """Hand a pending second-factor challenge to the browser after single sign-on."""
    response.set_cookie(
        MFA_COOKIE,
        token,
        max_age=max_age,
        path=_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )
