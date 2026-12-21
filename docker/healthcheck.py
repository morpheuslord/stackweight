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

_TIMEOUT_SECONDS = 4.0


def _main_process() -> str:
    try:
        raw = Path("/proc/1/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", errors="replace")


def _api_healthy() -> bool:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:8000/healthz", timeout=_TIMEOUT_SECONDS
        ) as response:
            return bool(response.status == 200)
    except OSError:
        return False


def _redis_healthy() -> bool:
    from redis import Redis

    from stackweight_server.settings import Settings

    try:
        client = Redis.from_url(str(Settings().redis_url), socket_timeout=_TIMEOUT_SECONDS)
        return bool(client.ping())
    except Exception:  # process boundary: any failure means unhealthy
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
