"""Single sign-on through OpenID Connect."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlencode

import structlog
from fastapi import APIRouter, Cookie, Query, Request
from fastapi.responses import RedirectResponse

from stackweight_server.api.v1.auth import start_session
from stackweight_server.api.v1.mfa import set_mfa_cookie
from stackweight_server.auth.crypto import SecretBoxError
from stackweight_server.auth.deps import DbSession, Services
from stackweight_server.auth.oidc import (
    COOKIE_PATH,
    STATE_COOKIE,
    STATE_TTL_SECONDS,
    OidcError,
    OidcService,
)
from stackweight_server.problems import NotFoundProblem
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.state import AppServices

router = APIRouter(prefix="/auth/oidc", tags=["auth"])
_log = structlog.get_logger(__name__)

QueryValue = Annotated[str | None, Query(max_length=2048)]


def _service(services: AppServices) -> OidcService:
    if services.oidc is None:
        raise NotFoundProblem("Single sign-on is not configured on this server.")
    return services.oidc


def _seal_browser_binding(services: AppServices, binding: str) -> str:
    """Encrypt the flow's random browser binding value for its cookie.

    The value is a one-time random string that ties the callback to the browser that started
    the sign-in; the server stores only its hash. It is still sealed with the server's Fernet
    keys, so the cookie never carries it in clear.
    """
    return services.secret_box.seal(binding.encode()).decode()


def _open_browser_binding(services: AppServices, sealed: str | None) -> str | None:
    """Return the browser binding from its cookie, or ``None`` when it is missing or altered."""
    if not sealed:
        return None
    try:
        return services.secret_box.open(sealed.encode()).decode()
    except SecretBoxError:
        return None


def _web_url(services: AppServices, path: str) -> str:
    return str(services.settings.public_base_url).rstrip("/") + path


def _failed(services: AppServices, exc: OidcError) -> RedirectResponse:
    """Send the browser to the sign-in page with a short reason; the log has the long one."""
    _log.info("sso_failed", reason=exc.code, detail=str(exc))
    back = _web_url(services, "/sign-in?" + urlencode({"sso_error": exc.code}))
    return RedirectResponse(back, status_code=302)


@router.get("/login", status_code=302, summary="Start single sign-on")
async def login(services: Services, remember: bool = False) -> RedirectResponse:
    """Redirect to the identity provider with state, nonce and a PKCE challenge.

    ``?remember=true`` asks for a "Keep me signed in" session once the sign-in finishes. When
    the provider cannot be reached, the browser goes back to the sign-in page, which says so.
    """
    try:
        start = await _service(services).start(remember=remember)
    except OidcError as exc:
        return _failed(services, exc)
    response = RedirectResponse(start.url, status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        _seal_browser_binding(services, start.browser_binding),
        max_age=STATE_TTL_SECONDS,
        path=COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback", status_code=302, summary="Finish single sign-on")
async def callback(
    request: Request,
    services: Services,
    db: DbSession,
    state: QueryValue = None,
    code: QueryValue = None,
    error: QueryValue = None,
    sw_oidc: Annotated[str | None, Cookie()] = None,
) -> RedirectResponse:
    """Check the provider's answer, sign the user in and send the browser to the web app.

    Failures redirect to the sign-in page with ``sso_error`` set to a short reason.
    """
    oidc = _service(services)
    try:
        signed_in = await oidc.finish(
            db,
            state=state,
            code=code,
            error=error,
            browser_binding=_open_browser_binding(services, sw_oidc),
        )
    except OidcError as exc:
        await db.rollback()
        failed = _failed(services, exc)
        failed.delete_cookie(STATE_COOKIE, path=COOKIE_PATH, secure=True, httponly=True)
        return failed
    await db.commit()
    user, remember = signed_in.user, signed_in.remember
    if user.totp_enabled:
        response = RedirectResponse(_web_url(services, "/sign-in/totp"), status_code=302)
        challenge = await services.mfa.issue(user.id, remember=remember)
        set_mfa_cookie(response, challenge, services.mfa.ttl_seconds)
    else:
        response = RedirectResponse(_web_url(services, "/"), status_code=302)
        required = await OrgRepository(db).any_requires_mfa(user.id)
        await start_session(
            services,
            request,
            response,
            user,
            mfa_enrolment_required=required,
            remember=remember,
        )
    response.delete_cookie(STATE_COOKIE, path=COOKIE_PATH, secure=True, httponly=True)
    _log.info("sso_succeeded", user_id=str(user.id))
    return response
