"""A worker that takes jobs from a queue one at a time.

It says when it is ready, so the time a new one takes to start is known. A job mostly waits, as
work that calls other services does, and burns a little CPU; the application's ``/job`` answers
when it is done.
"""

from __future__ import annotations

import os
import time

import redis
from app import burn, varied

WAIT_MS = float(os.environ.get("JOB_WAIT_MS", "60"))
CPU_MS = float(os.environ.get("JOB_CPU_MS", "2"))


def main() -> None:
    """Work until the container is stopped."""
    queue = redis.Redis.from_url(os.environ["CACHE"])
    queue.rpush("ready", "1")
    while True:
        # Less than the 5 seconds after which the client gives a silent connection up.
        taken = queue.blpop(["jobs"], timeout=1)
        if taken is None:
            continue
        burn(CPU_MS)
        time.sleep(varied(WAIT_MS) / 1000)
        queue.rpush("results", taken[1])


if __name__ == "__main__":
    main()
