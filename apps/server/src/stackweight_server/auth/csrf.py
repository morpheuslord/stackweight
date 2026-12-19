"""Double-submit CSRF check, bound to the session."""

from __future__ import annotations

from fastapi import Request

from stackweight_server.auth.cookies import CSRF_COOKIE, CSRF_HEADER
from stackweight_server.auth.sessions import SessionData
from stackweight_server.auth.tokens import tokens_equal
from stackweight_server.problems import ForbiddenProblem

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def check_csrf(request: Request, session: SessionData) -> None:
    """Refuse an unsafe cookie-authenticated request without a valid CSRF token.

    The ``X-CSRF-Token`` header must equal the ``sw_csrf`` cookie and the token stored with
    the session. Comparisons run in constant time.

    Raises:
        ForbiddenProblem: The token is missing or does not match.
    """
    if request.method in SAFE_METHODS:
        return
    header = request.headers.get(CSRF_HEADER, "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    valid = (
        bool(header) and tokens_equal(header, cookie) and tokens_equal(header, session.csrf_token)
    )
    if not valid:
        raise ForbiddenProblem(
            "The CSRF token is missing or does not match. Reload the page and try again.",
            extra={"code": "csrf_failed"},
        )
