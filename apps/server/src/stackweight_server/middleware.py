"""Request ID binding, access logging and the request body limit."""

from __future__ import annotations

import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stackweight_server.problems import PayloadTooLargeProblem, problem_response
from stackweight_server.settings import Settings

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_log = structlog.get_logger("stackweight_server.access")


class RequestContextMiddleware:
    """Binds a request ID to every log line of a request and writes one access log line.

    An incoming ``X-Request-ID`` header is reused when it is short and plain; otherwise a new
    ID is generated. The ID is returned in the ``X-Request-ID`` response header.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI call."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = ""
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        status = 500
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                route = scope.get("route")
                _log.info(
                    "request",
                    method=scope.get("method"),
                    route=getattr(route, "path", None) or "unmatched",
                    status=status,
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                )


_STREAMED_BODIES = re.compile(
    r"^/api/v1/(projects/[^/]+/(scans/(upload|agent)|live-cloud)|pricing/import"
    r"|scanner/scans/[^/]+/result)$"
)
"""Endpoints that stream their bodies and enforce their own, larger limits."""


class BodyLimitMiddleware:
    """Refuses request bodies larger than ``MAX_REQUEST_BODY_BYTES`` with a 413 problem.

    ``Content-Length`` is checked first; bodies without it (chunked) are counted as they are
    read. The upload, agent and price import endpoints are left to their own limits.

    Args:
        app: The application.
        settings: Configuration; the limit is read on each request.
    """

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        """Wrap ``app``."""
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI call."""
        if scope["type"] != "http" or _STREAMED_BODIES.match(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        limit = self.settings.max_request_body_bytes
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() and int(value) > limit:
                response = problem_response(too_large_body(limit))
                await response(scope, receive, send)
                return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # FastAPI turns other errors raised while reading a body into 400; it
                    # passes HTTPException through to the problem handler.
                    raise HTTPException(413, too_large_body(limit).detail)
            return message

        await self.app(scope, limited_receive, send)


def too_large_body(limit: int) -> PayloadTooLargeProblem:
    """Return the problem for a request body over ``limit`` bytes."""
    return PayloadTooLargeProblem(
        f"The request body is larger than the limit of {limit} bytes.",
        extra={"code": "payload_too_large", "limit_bytes": limit},
    )
