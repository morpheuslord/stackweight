"""Prometheus metrics and the middleware that records request counts and latency."""

from __future__ import annotations

import ipaddress
import time
from collections.abc import Mapping
from datetime import UTC, datetime

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class Metrics:
    """The server's metrics, kept in a registry owned by one application instance."""

    def __init__(self) -> None:
        """Create the registry and every metric."""
        self.registry = CollectorRegistry(auto_describe=True)
        self.requests = Counter(
            "stackweight_http_requests",
            "HTTP requests handled, by method, route template and status.",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.request_seconds = Histogram(
            "stackweight_http_request_duration_seconds",
            "HTTP request latency, by method and route template.",
            ["method", "route"],
            registry=self.registry,
        )
        self.job_seconds = Histogram(
            "stackweight_job_duration_seconds",
            "Background job duration, by job name and outcome.",
            ["job", "outcome"],
            registry=self.registry,
        )
        self.evaluation_seconds = Histogram(
            "stackweight_evaluation_duration_seconds",
            "Scenario evaluation duration, by kind (interactive or sweep).",
            ["kind"],
            registry=self.registry,
        )
        self.price_snapshot_age = Gauge(
            "stackweight_price_snapshot_age_seconds",
            "Age of the active price snapshot, by provider.",
            ["provider"],
            registry=self.registry,
        )

    def set_price_ages(self, activated: Mapping[str, datetime]) -> None:
        """Say how old each provider's price list is; a provider without one has no value."""
        now = datetime.now(UTC)
        self.price_snapshot_age.clear()
        for provider, at in activated.items():
            self.price_snapshot_age.labels(provider).set(max((now - at).total_seconds(), 0.0))

    def render(self) -> bytes:
        """Return the metrics in the Prometheus text format."""
        return generate_latest(self.registry)


def client_allowed(host: str | None, cidrs: list[str]) -> bool:
    """Return whether a client address falls inside one of the allowed networks.

    Args:
        host: The client address as seen by the server, or ``None`` when unknown.
        cidrs: Allowed networks in CIDR notation.
    """
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(c, strict=False) for c in cidrs)


class MetricsMiddleware:
    """ASGI middleware that counts requests and observes their latency."""

    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        """Wrap ``app`` and record into ``metrics``."""
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI call."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            method = str(scope.get("method", ""))
            self.metrics.requests.labels(method, template, str(status)).inc()
            self.metrics.request_seconds.labels(method, template).observe(
                time.perf_counter() - start
            )
