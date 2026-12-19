"""Session and CSRF cookies."""

from __future__ import annotations

from datetime import timedelta

from fastapi import Response

SESSION_COOKIE = "sw_session"
CSRF_COOKIE = "sw_csrf"
CSRF_HEADER = "X-CSRF-Token"


def set_session_cookies(
    response: Response, token: str, csrf_token: str, lifetime: timedelta
) -> None:
    """Set the session cookie (HttpOnly) and the CSRF cookie the web app reads.

    Both are ``Secure`` and ``SameSite=Lax`` and last no longer than the session.
    """
    max_age = int(lifetime.total_seconds())
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=False,
        samesite="lax",
    )


def clear_session_cookies(response: Response) -> None:
    """Remove both cookies from the browser."""
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=True, httponly=False, samesite="lax")
