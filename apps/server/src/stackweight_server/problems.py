"""RFC 9457 problem details: the one error format the API returns."""

from __future__ import annotations

import socket
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final, Self

import psycopg
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import DBAPIError, InterfaceError, InvalidRequestError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_MEDIA_TYPE = "application/problem+json"

_BAD_TEXT: Final = frozenset({"22021", "22P05"})
"""PostgreSQL's codes for a character that its text and JSON types can't hold."""

_CHANGED_MEANWHILE: Final = frozenset({"23503", "23505", "40001", "40P01"})
"""PostgreSQL's codes for a row that another request removed, made or held at the same moment:
foreign key, unique value, serialization and deadlock."""

_NO_DATABASE: Final = ("08", "53", "57P")
"""How PostgreSQL's codes start when it has no connection to give, or is stopping or starting."""

_RETRY_SECONDS: Final = 5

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


def _changed_meanwhile() -> ConflictProblem:
    return ConflictProblem(
        "Something this needs was changed or removed at the same moment. Load it again, then "
        "try once more.",
        extra={"code": "changed_meanwhile"},
    )


def _unreachable(what: str) -> ServiceUnavailableProblem:
    return ServiceUnavailableProblem(
        f"The server cannot reach its {what} at the moment. Try again shortly.",
        extra={"code": "dependency_unreachable", "retryable": True},
        headers={"Retry-After": str(_RETRY_SECONDS)},
    )


async def _handle_database(request: Request, exc: Exception) -> Response:
    """Answer for a statement that the database refused.

    422 for text that it can't hold, such as a NUL, which the caller sent; 409 when another
    request changed or removed the same thing; 503 while there is no connection.
    """
    if not isinstance(exc, DBAPIError):
        raise exc
    code = str(getattr(exc.orig, "sqlstate", None) or "")
    if code in _BAD_TEXT:
        problem: Problem = UnprocessableProblem(
            "The request holds a character that cannot be stored.", extra={"code": "bad_character"}
        )
    elif code in _CHANGED_MEANWHILE:
        problem = _changed_meanwhile()
    elif (
        exc.connection_invalidated
        or code.startswith(_NO_DATABASE)
        or (not code and isinstance(exc, OperationalError | InterfaceError))
    ):
        _log.warning("database_unreachable", error_type=type(exc.orig).__name__, sqlstate=code)
        problem = _unreachable("database")
    else:
        raise exc
    return problem_response(problem, request)


async def _handle_gone_row(request: Request, exc: Exception) -> Response:
    """Answer 409 when a row was deleted between reading and writing it."""
    # SQLAlchemy has no class of its own for a refresh that found nothing.
    if isinstance(exc, StaleDataError) or str(exc).startswith("Could not refresh instance"):
        return problem_response(_changed_meanwhile(), request)
    raise exc


async def _handle_unreachable(request: Request, exc: Exception) -> Response:
    """Answer 503 while PostgreSQL or Redis can't be reached, or every connection is taken."""
    redis = isinstance(exc, RedisConnectionError | RedisTimeoutError)
    _log.warning("dependency_unreachable", error_type=type(exc).__name__, redis=redis)
    return problem_response(_unreachable("job queue" if redis else "database"), request)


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
    for gone in (StaleDataError, InvalidRequestError):
        app.add_exception_handler(gone, _handle_gone_row)
    for lost in (
        RedisConnectionError,
        RedisTimeoutError,
        PoolTimeoutError,
        psycopg.OperationalError,  # the price source reads without SQLAlchemy
        ConnectionError,
        TimeoutError,
        socket.gaierror,
    ):
        app.add_exception_handler(lost, _handle_unreachable)
    app.add_exception_handler(Exception, _handle_unexpected)
