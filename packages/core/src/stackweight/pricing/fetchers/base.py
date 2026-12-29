"""Shared pieces of the price fetchers: the row model, the protocol and polite HTTP.

Fetchers are I/O at the edge of the core package. They take an ``httpx.Client`` from the
caller (constructor injection), never read settings themselves, and yield rows one at a time
so a caller can write them in batches without holding a whole price list in memory.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final, Protocol, Self, runtime_checkable
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, model_validator

from stackweight.pricing.errors import FetchError
from stackweight.pricing.money import NonNegativeAmount
from stackweight.pricing.source import Term
from stackweight.version import __version__

TOO_MANY: Final = 429
RETRY_STATUSES: Final = frozenset({TOO_MANY, 500, 502, 503, 504})
FIRST_PAUSE_SECONDS: Final = 15.0
"""The first wait after "too many requests"; each later one doubles it, up to five minutes."""
SLOWEST_SECONDS: Final = 2.0
"""The longest that the time between two requests grows to."""
MAX_RETRY_AFTER_SECONDS: Final = 300.0
MAX_PAGE_BYTES: Final = 64 * 1024 * 1024
"""The largest JSON page or index file read into memory (64 MiB)."""
USER_AGENT: Final = f"stackweight/{__version__}"
DEFAULT_TIMEOUT: Final = httpx.Timeout(60.0, connect=15.0)


class PriceRow(BaseModel):
    """One normalised price row, as fetched and as stored in snapshot files.

    Rows with the same ``provider``, ``service``, ``region``, ``sku``, ``unit`` and ``term`` are
    tiers of one price.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    service: str
    sku: str
    region: str
    unit: str
    usd_per_unit: NonNegativeAmount
    tier_start: NonNegativeAmount = Decimal(0)
    tier_end: NonNegativeAmount | None = None
    term: Term
    attributes: dict[str, str]
    effective_from: date

    @model_validator(mode="after")
    def _tier_bounds_ordered(self) -> Self:
        if self.tier_end is not None and self.tier_end <= self.tier_start:
            msg = f"tier_end {self.tier_end} must be greater than tier_start {self.tier_start}"
            raise ValueError(msg)
        return self


class PriceFetcher(Protocol):
    """Reads one provider's public price list."""

    @property
    def provider(self) -> str:
        """The provider name: ``aws``, ``azure`` or ``gcp``."""
        ...

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield the price rows of ``services``, limited to ``regions`` when given.

        Raises:
            FetchError: When the provider's API fails after retries or returns data the
                fetcher cannot read.
        """
        ...


@dataclass(frozen=True, slots=True)
class PricePart:
    """A piece of a price list that is read on its own, such as one region's file.

    Attributes:
        service: The service, as the catalog names it.
        region: The region the piece is for, or ``None`` when it holds all that was asked for.
        read: Yields the rows, from the beginning or from the ``resume_from`` of the
            :class:`FetchError` that stopped an earlier read.
        version: The provider's own mark of this edition of the list. The same mark means the
            same prices, so the piece need not be read again. ``None`` when there is none.
        resumable: Whether ``read`` can go on where it stopped, without giving a row twice.
    """

    service: str
    region: str | None
    read: Callable[[str | None], Iterator[PriceRow]]
    version: str | None = None
    resumable: bool = False


@runtime_checkable
class PartFetcher(Protocol):
    """A fetcher whose price list comes in pieces that can fail one by one."""

    @property
    def provider(self) -> str:
        """The provider name."""
        ...

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        """Return the pieces that hold ``service`` in ``regions`` (all when ``None``).

        Raises:
            FetchError: When the provider's index of the service cannot be read.
        """
        ...


def require_https(url: str) -> str:
    """Return ``url`` when it is an HTTPS URL with a host; otherwise raise.

    Raises:
        FetchError: When the scheme is not HTTPS or there is no host.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        msg = f"price fetchers only use HTTPS URLs, not {parts.scheme}://{parts.hostname or ''}"
        raise FetchError(msg)
    return url


def _https_only(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        msg = f"price fetchers only use HTTPS, refusing {request.url.scheme}://{request.url.host}"
        raise FetchError(msg)


def build_client(*, timeout: httpx.Timeout = DEFAULT_TIMEOUT) -> httpx.Client:
    """Return an HTTP client set up for the price fetchers.

    The client sends ``User-Agent: stackweight/<version>`` and nothing about the person or
    machine running it, has bounded connect and read timeouts, does not follow redirects, and
    refuses any request that is not HTTPS. Proxy and CA settings come from the environment, as
    ``httpx`` reads them by default.

    Args:
        timeout: Connect, read, write and pool timeouts.

    Returns:
        A new client; the caller closes it.
    """
    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=False,
        event_hooks={"request": [_https_only]},
    )


class PoliteHttp:
    """GET with a request rate limit, retries with exponential backoff, and ``Retry-After``.

    A server that answers "too many requests" (429) gets longer pauses, about 20 minutes in all,
    and every one of these answers halves the request rate for good.

    Args:
        client: The HTTP client; its timeouts and proxies are the caller's
            (:func:`build_client` sets safe ones).
        rate_limit_per_s: The most requests started per second.
        max_retries: Retries after the first attempt for 5xx answers and transport errors.
        max_pauses: Retries of a request after a 429 answer.
        backoff_s: The first retry delay; each later retry doubles it.
        max_bytes: The largest response body read; a larger one raises :class:`FetchError`.
        sleep: Called to wait; injected so tests do not sleep.
        clock: A monotonic clock in seconds.
        on_pause: Called with a message before each pause after a 429 answer.
    """

    def __init__(
        self,
        client: httpx.Client,
        *,
        rate_limit_per_s: float = 5.0,
        max_retries: int = 5,
        max_pauses: int = 8,
        backoff_s: float = 1.0,
        max_bytes: int = MAX_PAGE_BYTES,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_pause: Callable[[str], None] | None = None,
    ) -> None:
        """Set up the limiter."""
        if rate_limit_per_s <= 0:
            msg = "rate_limit_per_s must be positive"
            raise ValueError(msg)
        self._client = client
        self._interval = 1.0 / rate_limit_per_s
        self._max_retries = max_retries
        self._max_pauses = max_pauses
        self._on_pause = on_pause
        self._backoff = backoff_s
        self._max_bytes = max_bytes
        self._sleep = sleep
        self._clock = clock
        self._last_start: float | None = None

    def _pace(self) -> None:
        now = self._clock()
        if self._last_start is not None:
            wait = self._last_start + self._interval - now
            if wait > 0:
                self._sleep(wait)
                now += wait
        self._last_start = now

    def get(self, url: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        """GET ``url`` and return the successful response, read in full.

        Raises:
            FetchError: When the URL is not HTTPS, on a non-retryable error status, when the
                body is larger than ``max_bytes``, or when retries run out.
        """
        require_https(url)
        attempt = pauses = 0
        while True:
            self._pace()
            try:
                response = self._read(url, params)
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    msg = f"request to {_display(url)} failed: {type(exc).__name__}"
                    raise FetchError(msg) from exc
                self._sleep(self._backoff * 2**attempt)
                attempt += 1
                continue
            if response.status_code == TOO_MANY:
                if pauses < self._max_pauses:
                    pauses += 1
                    self._pause(url, response, pauses)
                    continue
            elif response.status_code in RETRY_STATUSES and attempt < self._max_retries:
                self._sleep(_retry_delay(response, self._backoff * 2**attempt))
                attempt += 1
                continue
            if response.is_success:
                return response
            msg = f"{_display(url)} answered HTTP {response.status_code}"
            raise FetchError(msg, final=response.status_code not in RETRY_STATUSES)

    def _pause(self, url: str, response: httpx.Response, pauses: int) -> None:
        """Wait as long as a server that has too many requests asks for, and go slower after."""
        usual = min(FIRST_PAUSE_SECONDS * 2 ** (pauses - 1), MAX_RETRY_AFTER_SECONDS)
        delay = _retry_delay(response, usual)
        self._interval = max(self._interval, min(2 * self._interval, SLOWEST_SECONDS))
        if self._on_pause is not None:
            self._on_pause(
                f"{urlsplit(url).hostname} asks for fewer requests: going on in {delay:.0f} "
                f"seconds (pause {pauses} of up to {self._max_pauses})"
            )
        self._sleep(delay)

    def _read(self, url: str, params: Mapping[str, str] | None) -> httpx.Response:
        with self._client.stream("GET", url, params=params) as response:
            declared = response.headers.get("Content-Length")
            if declared is not None and declared.isdigit() and int(declared) > self._max_bytes:
                raise _too_large(url, self._max_bytes)
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > self._max_bytes:
                    raise _too_large(url, self._max_bytes)
                chunks.append(chunk)
        headers = [
            (k, v)
            for k, v in response.headers.multi_items()
            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
        ]
        return httpx.Response(
            response.status_code,
            headers=headers,
            content=b"".join(chunks),
            request=response.request,
        )


def _too_large(url: str, limit: int) -> FetchError:
    return FetchError(f"{_display(url)} sent more than {limit} bytes")


def _retry_delay(response: httpx.Response, fallback: float) -> float:
    header = response.headers.get("Retry-After")
    if header is not None:
        try:
            value = float(header)
        except ValueError:
            return fallback
        if 0 <= value <= MAX_RETRY_AFTER_SECONDS:
            return max(value, fallback)
    return fallback


def _display(url: str) -> str:
    """Return ``url`` without its query string, which can hold an API key."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def require_same_origin(url: str, origin: str) -> str:
    """Return ``url`` when it is HTTPS on ``origin``'s host; otherwise raise.

    Paging links come from the provider's response. Following one to another host would let
    a tampered response point the fetcher anywhere, so links must stay on the API's host.

    Raises:
        FetchError: When the scheme is not HTTPS or the host differs.
    """
    parts = urlsplit(url)
    expected = urlsplit(origin)
    if parts.scheme != "https" or parts.hostname != expected.hostname:
        msg = f"refusing to follow a paging link to {parts.scheme}://{parts.hostname}"
        raise FetchError(msg)
    return url
