"""HTTP client the agent uses to talk to a Stackweight server.

Only the parsed stack is sent: a ``ParsedStack`` document as gzip-compressed JSON. Source
files never leave the machine.
"""

from __future__ import annotations

import email.utils
import gzip
import json
import secrets
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import UTC, datetime
from types import TracebackType
from typing import Final, Self

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from stackweight.cli.agent_config import AgentConfig, check_url
from stackweight.errors import StackweightError
from stackweight.models.parsed_stack import ParsedStack
from stackweight.version import __version__

USER_AGENT = f"stackweight/{__version__}"
"""User-Agent header on every request. It names the tool and version, nothing else."""

MAX_RETRIES = 3
"""Extra attempts after the first one, for connection errors and 429, 502, 503, 504."""
BACKOFF_BASE_SECONDS = 1.0
"""Wait before the first retry; it doubles for each retry after that."""
MAX_RETRY_AFTER_SECONDS = 60.0
"""Longest ``Retry-After`` the agent waits for. A longer one ends the attempt."""
TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=120.0, pool=10.0)
"""Bounded timeouts: no request waits forever on a stalled server."""

_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_CONNECT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_MAX_DETAIL_CHARS = 300
# Jitter for retry waits, taken from the operating system random source.
_JITTER = secrets.SystemRandom()


class AgentError(StackweightError):
    """The server could not be reached or refused the request."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        problem: Mapping[str, object] | None = None,
    ) -> None:
        """Keep the HTTP status and what the server said, when there was a response."""
        super().__init__(message)
        self.status = status
        self.problem = dict(problem or {})

    @property
    def code(self) -> str | None:
        """The server's short word for what went wrong, such as ``not_latest``."""
        found = self.problem.get("code")
        return found if isinstance(found, str) else None


class WhoAmI(BaseModel):
    """What the calling agent key may submit to, as ``GET /api/v1/agent/whoami`` reports.

    Fields the server adds later are ignored, so an older agent keeps working.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    project_id: str
    project_name: str
    key_id: str
    key_name: str
    expires_at: datetime


class _ScanAccepted(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    status: str
    web_url: str | None = None


class ScanRow(BaseModel):
    """A scan of the key's project, as ``GET /api/v1/projects/{id}/scans`` lists it.

    Fields the server adds later are ignored, and fields an older server does not send are
    optional, so the agent keeps working across versions.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str
    number: int | None = None
    name: str | None = None
    display_name: str | None = None
    status: str
    source: str
    stack_kind: str | None = None
    stats: dict[str, int] = {}
    created_at: datetime
    parent_scan_id: str | None = None

    @property
    def label(self) -> str:
        """The display name, or ``Scan #<number>``, or the id for an older server."""
        if self.display_name:
            return self.display_name
        return f"Scan #{self.number}" if self.number is not None else self.id


class SubmitResult(BaseModel):
    """The server's answer to a submitted scan.

    Attributes:
        scan_id: Id of the new scan.
        scan_url: API URL of the scan, for following its status.
        web_url: The scan's page in the web app, for people to open; ``None`` when the
            server is too old to say.
        status: Status when accepted, normally ``queued``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    scan_id: str
    scan_url: str
    web_url: str | None = None
    status: str


FOLLOW_SECONDS = 1800.0
"""Longest time ``follow`` waits for a scan to finish."""
_FOLLOW_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)
_TERMINAL = frozenset({"done", "failed"})


class ScanProgress(BaseModel):
    """One progress event of a scan, as ``GET /api/v1/scans/{id}/events`` sends it.

    Fields the server adds later are ignored, so an older agent keeps working.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    stage: str
    message: str
    progress: float | None = None
    done: int | None = None
    total: int | None = None
    eta_seconds: float | None = None

    @property
    def terminal(self) -> bool:
        """Whether no event follows this one."""
        return self.stage in _TERMINAL


def sse_data(lines: Iterable[str]) -> Iterator[str]:
    """Yield the data of each server-sent event in ``lines``; comments are skipped."""
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield "\n".join(data)
            data = []
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data:
        yield "\n".join(data)


def encode_payload(stack: ParsedStack) -> bytes:
    """Return the gzip-compressed JSON the server expects. The output is reproducible."""
    data = stack.model_dump(mode="json", by_alias=True)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return gzip.compress(raw.encode("utf-8"), compresslevel=9, mtime=0)


class AgentClient:
    """Talk to the agent endpoints of one Stackweight server with one agent key."""

    def __init__(
        self,
        config: AgentConfig,
        key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
        retries: int = MAX_RETRIES,
    ) -> None:
        """Prepare a client; no request is made yet.

        Raises:
            AgentConfigError: The URL is plain ``http://`` without ``allow_http``, or not
                acceptable for another reason (see :func:`check_url`).
        """
        check_url(config)
        self.config = config
        self._sleep = sleep or time.sleep
        self._retries = retries
        verify: str | bool = str(config.ca_bundle) if config.ca_bundle else True
        self._http = httpx.Client(
            base_url=config.base_url,
            headers={
                "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
            },
            timeout=TIMEOUT,
            verify=verify,
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self) -> Self:
        """Use the client as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the connection pool."""
        self.close()

    def close(self) -> None:
        """Close the connection pool."""
        self._http.close()

    def whoami(self) -> WhoAmI:
        """Return the project and expiry of the key.

        Raises:
            AgentError: The request failed or the answer was not understood.
        """
        response = self._request("GET", "/api/v1/agent/whoami")
        return _parse(WhoAmI, response)

    def submit(self, stack: ParsedStack) -> SubmitResult:
        """Send a parsed stack as a new scan of the configured project.

        Raises:
            AgentError: The request failed or the answer was not understood.
        """
        path = f"/api/v1/projects/{self.config.project_id}/scans/agent"
        response = self._request(
            "POST",
            path,
            content=encode_payload(stack),
            headers={"Content-Type": "application/gzip"},
        )
        accepted = _parse(_ScanAccepted, response)
        return SubmitResult(
            scan_id=accepted.id,
            scan_url=f"{self.config.base_url}/api/v1/scans/{accepted.id}",
            web_url=_web_url(accepted.web_url),
            status=accepted.status,
        )

    def list_scans(self) -> list[ScanRow]:
        """Return the project's scans, newest first. The key needs ``results.read``.

        Raises:
            AgentError: The request failed or the answer was not understood.
        """
        response = self._request(
            "GET", f"/api/v1/projects/{self.config.project_id}/scans", hints=_SCAN_HINTS
        )
        try:
            body = json.loads(response.content)
        except ValueError:
            body = None
        if not isinstance(body, list):
            msg = f"the server's answer was not understood (HTTP {response.status_code})"
            raise AgentError(msg, status=response.status_code)
        try:
            return [ScanRow.model_validate(row) for row in body]
        except ValidationError:
            msg = f"the server's answer was not understood (HTTP {response.status_code})"
            raise AgentError(msg, status=response.status_code) from None

    def rename_scan(self, scan_id: str, name: str | None) -> ScanRow:
        """Set a scan's display name; ``None`` goes back to ``Scan #<number>``.

        The key needs the ``scans.manage`` scope.

        Raises:
            AgentError: The id is not valid, or the request failed.
        """
        response = self._request(
            "PATCH",
            f"/api/v1/scans/{_scan_id(scan_id)}",
            content=json.dumps({"name": name}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            hints=_SCAN_HINTS,
        )
        return _parse(ScanRow, response)

    def delete_scan(self, scan_id: str) -> None:
        """Delete a scan with its scenarios and results. The key needs ``scans.manage``.

        Raises:
            AgentError: The id is not valid, or the request failed.
        """
        self._request("DELETE", f"/api/v1/scans/{_scan_id(scan_id)}", hints=_SCAN_HINTS)

    def follow(
        self, scan_id: str, *, max_seconds: float = FOLLOW_SECONDS
    ) -> Iterator[ScanProgress]:
        """Yield a scan's progress events until it is done or failed.

        The server sends its last stored event first, so a stream that drops is opened
        again. The key needs the ``results.read`` scope.

        Raises:
            AgentError: The scan id is not valid, the request was refused, the server could
                not be reached, or the scan did not finish within ``max_seconds``.
        """
        try:
            checked = uuid.UUID(scan_id)
        except ValueError:
            raise AgentError("the server answered with a scan id that is not valid") from None
        path = f"/api/v1/scans/{checked}/events"
        deadline = time.monotonic() + max_seconds
        drops = 0
        while time.monotonic() < deadline:
            try:
                with self._http.stream(
                    "GET", path, headers={"Accept": "text/event-stream"}, timeout=_FOLLOW_TIMEOUT
                ) as response:
                    if not 200 <= response.status_code < 300:
                        response.read()
                        raise _status_error(response)
                    for data in sse_data(response.iter_lines()):
                        try:
                            event = ScanProgress.model_validate_json(data)
                        except ValidationError:
                            continue
                        yield event
                        if event.terminal:
                            return
                self._sleep(BACKOFF_BASE_SECONDS)
            except (httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                drops += 1
                if drops > MAX_RETRIES:
                    raise _transport_error(exc) from None
            except httpx.TransportError as exc:
                raise _transport_error(exc) from None
        raise AgentError("the scan did not finish in time; see it on the project page")

    def _request(
        self,
        method: str,
        path: str,
        *,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        hints: Mapping[int, str] | None = None,
    ) -> httpx.Response:
        for attempt in range(self._retries + 1):
            last = attempt == self._retries
            try:
                response = self._http.request(method, path, content=content, headers=headers)
            except httpx.TransportError as exc:
                # A POST that may have reached the server is not repeated, so a slow
                # answer cannot create two scans.
                retryable = isinstance(exc, _CONNECT_ERRORS) or method == "GET"
                if last or not retryable:
                    raise _transport_error(exc) from None
                self._sleep(_backoff(attempt))
                continue
            if 200 <= response.status_code < 300:
                return response
            if response.status_code not in _RETRY_STATUSES or last:
                raise _status_error(response, hints)
            wait = _retry_after(response)
            if wait is None:
                wait = _backoff(attempt)
            elif wait > MAX_RETRY_AFTER_SECONDS:
                raise _status_error(response, hints)
            response.close()
            self._sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover


def _backoff(attempt: int) -> float:
    """Exponential backoff with a little jitter so many agents do not retry together."""
    return float(BACKOFF_BASE_SECONDS * 2**attempt + _JITTER.uniform(0, 0.25))


def _retry_after(response: httpx.Response) -> float | None:
    """Read ``Retry-After`` as seconds, from either a number or an HTTP date."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _transport_error(exc: httpx.TransportError) -> AgentError:
    if isinstance(exc, httpx.TimeoutException):
        return AgentError("the server did not answer in time")
    reason = str(exc) or type(exc).__name__
    return AgentError(f"cannot reach the server: {reason}")


_SCAN_HINTS: Final[Mapping[int, str]] = {
    403: "the agent key may not do this; listing needs the results.read scope, renaming and "
    "deleting need scans.manage",
    404: "the scan was not found in this key's project; check the scan id",
    422: "the server refused the request",
}


def _scan_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise AgentError(f"not a scan id: {value[:80]}") from None


def _web_url(value: str | None) -> str | None:
    """Keep the server's page address only when it is a plain http(s) URL."""
    if value is None:
        return None
    text = value.strip()
    if not text.startswith(("https://", "http://")) or not text.isprintable() or " " in text:
        return None
    return text[:2000]


def _status_error(
    response: httpx.Response, overrides: Mapping[int, str] | None = None
) -> AgentError:
    status = response.status_code
    detail = _problem_detail(response)
    hints = {
        401: "the agent key was refused; it may be wrong, expired or revoked",
        403: "the agent key may not do this",
        404: "the project was not found for this key; check the project id",
        413: "the parsed stack is larger than the server accepts",
        422: "the server rejected the parsed stack",
        429: "the server is limiting submissions from this key",
        **(overrides or {}),
    }
    message = hints.get(status, f"the server answered {status}")
    if status == 429 and (wait := _retry_after(response)) is not None:
        message += f"; try again in {int(wait)} seconds"
    if 300 <= status < 400:
        message = f"the server answered with a redirect ({status}); check the URL"
    if detail:
        message += f": {detail}"
    return AgentError(message, status=status, problem=_problem(response))


def _problem(response: httpx.Response) -> dict[str, object]:
    """Return an RFC 9457 problem answer; empty for anything else."""
    try:
        body = response.json()
    except (ValueError, UnicodeDecodeError):
        return {}
    return body if isinstance(body, dict) else {}


def _problem_detail(response: httpx.Response) -> str:
    """Return the ``detail`` or ``title`` of a problem answer, shortened."""
    body = _problem(response)
    text = body.get("detail") or body.get("title") or ""
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    return text[:_MAX_DETAIL_CHARS]


def _parse[M: BaseModel](model: type[M], response: httpx.Response) -> M:
    try:
        return model.model_validate_json(response.content)
    except ValidationError:
        msg = f"the server's answer was not understood (HTTP {response.status_code})"
        raise AgentError(msg, status=response.status_code) from None
