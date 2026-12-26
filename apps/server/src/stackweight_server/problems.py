"""RFC 9457 problem details: the one error format the API returns."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final, Self

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_MEDIA_TYPE = "application/problem+json"

_BAD_TEXT: Final = frozenset({"22021", "22P05"})
"""PostgreSQL's codes for a character that its text and JSON types can't hold."""

_log = structlog.get_logger(__name__)


class Problem(Exception):
    """An error rendered as ``application/problem+json``.

    Args:
        detail: Human-readable explanation specific to this occurrence.
        status: HTTP status code.
        title: Short summary of the problem type.
        type: URI reference that identifies the problem type.
        extra: Extension members added to the body.
        headers: Extra response headers.
    """

    status: int = 500
    title: str = "Internal server error"
    type: str = "about:blank"

    def __init__(
        self,
        detail: str | None = None,
        *,
        status: int | None = None,
        title: str | None = None,
        type: str | None = None,
        extra: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Create a problem; omitted fields keep the class defaults."""
        if status is not None:
            self.status = status
        if title is not None:
            self.title = title
        if type is not None:
            self.type = type
        self.detail = detail
        self.extra: dict[str, Any] = dict(extra or {})
        self.headers: dict[str, str] = dict(headers or {})
        super().__init__(detail or self.title)

    def body(self, instance: str | None = None) -> dict[str, Any]:
        """Return the JSON body for this problem."""
        data: dict[str, Any] = {"type": self.type, "title": self.title, "status": self.status}
        if self.detail is not None:
            data["detail"] = self.detail
        if instance is not None:
            data["instance"] = instance
        for key, value in self.extra.items():
            if key not in data:
                data[key] = value
        return data


class BadRequestProblem(Problem):
    """The request is malformed (400)."""

    status = 400
    title = "Bad request"


class UnauthorizedProblem(Problem):
    """No valid credentials were presented (401)."""

    status = 401
    title = "Authentication required"


class ForbiddenProblem(Problem):
    """The caller can see the object but may not perform the action (403)."""

    status = 403
    title = "Forbidden"


class NotFoundProblem(Problem):
    """The object does not exist or the caller cannot read it (404)."""

    status = 404
    title = "Not found"


class ConflictProblem(Problem):
    """The request conflicts with the current state (409)."""

    status = 409
    title = "Conflict"


class GoneProblem(Problem):
    """What was asked for existed for a while and does not any more (410)."""

    status = 410
    title = "Gone"


class PayloadTooLargeProblem(Problem):
    """The request body exceeds a size limit (413)."""

    status = 413
    title = "Payload too large"


class UnprocessableProblem(Problem):
    """The request is well formed but cannot be processed (422)."""

    status = 422
    title = "Unprocessable content"


class TooManyRequestsProblem(Problem):
    """A rate limit was reached (429)."""

    status = 429
    title = "Too many requests"

    @classmethod
    def after(cls, reached: str, seconds: int) -> Self:
        """Say what was reached and when to try again, in the words and in ``Retry-After``."""
        minutes = max(1, -(-seconds // 60))
        wait = "a minute" if minutes == 1 else f"{minutes} minutes"
        return cls(f"{reached} Try again in {wait}.", headers={"Retry-After": str(seconds)})


class BadGatewayProblem(Problem):
    """A service the server called answered with an error (502)."""

    status = 502
    title = "Bad gateway"


class ServiceUnavailableProblem(Problem):
    """A dependency the request needs is not reachable (503)."""

    status = 503
    title = "Service unavailable"


def problem_response(problem: Problem, request: Request | None = None) -> JSONResponse:
    """Render a problem as a JSON response with the problem media type."""
    instance = request.url.path if request is not None else None
    return JSONResponse(
        problem.body(instance),
        status_code=problem.status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=problem.headers or None,
    )


def _validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    # Only location, message and type are returned. The rejected input is never echoed,
    # because it may hold a password or a token.
    return [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": str(err.get("msg", "")),
            "type": str(err.get("type", "")),
        }
        for err in exc.errors()
    ]


async def _handle_problem(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, Problem):
        raise exc
    return problem_response(exc, request)


async def _handle_http(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    try:
        title = HTTPStatus(exc.status_code).phrase
    except ValueError:
        title = "Error"
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != title else None
    problem = Problem(detail, status=exc.status_code, title=title, headers=exc.headers)
    return problem_response(problem, request)


async def _handle_validation(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    problem = UnprocessableProblem(
        "The request body or parameters are not valid.",
        extra={"errors": _validation_errors(exc)},
    )
    return problem_response(problem, request)


async def _handle_database(request: Request, exc: Exception) -> Response:
    """Answer 422 for text that the database can't hold, such as a NUL; the caller sent it."""
    if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) in _BAD_TEXT:
        problem = UnprocessableProblem(
            "The request holds a character that cannot be stored.", extra={"code": "bad_character"}
        )
        return problem_response(problem, request)
    raise exc


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # Process boundary: log the error type only and return a generic problem.
    _log.error("unhandled_error", error_type=type(exc).__name__, path=request.url.path)
    return problem_response(Problem("The server could not complete the request."), request)


def install_problem_handlers(app: FastAPI) -> None:
    """Register exception handlers that render every error as a problem."""
    app.add_exception_handler(Problem, _handle_problem)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(DBAPIError, _handle_database)
    app.add_exception_handler(Exception, _handle_unexpected)
