"""Container health check for the Stackweight server image.

The image runs the HTTP API, a background worker or the price refresh scheduler, so the check
looks at the main process (PID 1) to decide what to test:

* the API (uvicorn): ``GET /healthz`` on port 8000 answers 200;
* a worker (dramatiq) or the scheduler: Redis answers a ping, using the server's own settings;
* anything else (a one-off command): healthy.

Exit status 0 means healthy, 1 means unhealthy, as Docker expects.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

_TIMEOUT_SECONDS: Final = 4.0
_API_HEALTH_URL: Final = "http://127.0.0.1:8000/healthz"
_ALLOWED_SCHEMES: Final = frozenset({"http", "https"})


def _main_process() -> str:
    try:
        raw = Path("/proc/1/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", errors="replace")


def _api_healthy(url: str = _API_HEALTH_URL) -> bool:
    """Return whether ``url`` answers 200; only plain HTTP(S) URLs with a host are opened."""
    parts = urlsplit(url)
    if parts.scheme not in _ALLOWED_SCHEMES or not parts.hostname:
        return False
    # The scheme is checked above, so file: and custom schemes never reach urlopen.
    request = urllib.request.Request(url, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310  # nosec B310
            return bool(response.status == 200)
    except OSError:
        return False


def _redis_healthy() -> bool:
    from redis import Redis

    from stackweight_server.settings import Settings

    try:
        client = Redis.from_url(str(Settings().redis_url), socket_timeout=_TIMEOUT_SECONDS)
        return bool(client.ping())
    except Exception:  # pylint: disable=broad-exception-caught  # any failure means unhealthy
        return False


def main() -> int:
    """Return the exit status for the container health check."""
    process = _main_process()
    if "uvicorn" in process:
        return 0 if _api_healthy() else 1
    if "dramatiq" in process or "stackweight_server.jobs.scheduler" in process:
        return 0 if _redis_healthy() else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
