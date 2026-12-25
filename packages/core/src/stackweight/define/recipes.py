"""What a request or a piece of work does until somebody measures it.

The scan shows which things a worker uses, never how much. A load file needs figures for that,
so new actions start with the ones here. They are assumptions, chosen to be ordinary for a web
application, and they are written into the file under a comment that says so.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from stackweight.define.parts import Store, Use, Worker

__all__ = ["ASSUMED", "IDLE", "request_steps", "size_of_work"]

ASSUMED: Final = "Starting figures, not measured. Set the times and sizes you see in production."
"""The comment above an action whose times and sizes nobody has given."""
IDLE: Final = "Nothing reaches this now."

_ANSWER_MS: Final = "10ms"
"""CPU time of one request that mostly waits for a database."""
_WORK_MS: Final = "50ms"
"""CPU time of one piece of background work."""
_RARE: Final = 0.2
"""The part of requests that change something; the others only look."""
_FILE: Final = "200KB"
"""A web-sized picture or document."""


def size_of_work(worker: Worker) -> dict[str, Any]:
    """Return where a user's request is handled and how large it is."""
    out: dict[str, Any] = {"path": list(worker.path)} if worker.path else {}
    return out | {"at": worker.target, "body": "1KB", "reply": "10KB"}


def _steps_for(use: Use, *, asked: bool) -> Iterable[Mapping[str, Any]]:
    """Yield what one use comes to. ``asked`` is a user's request, not background work."""
    to = use.store.target
    part: dict[str, Any] = {"share": _RARE} if asked else {}
    match use.store.kind:
        case "cache":
            if use.reads:
                yield {"do": "cache_read", "to": to}
            if use.writes:
                yield {"do": "cache_write", "to": to, "share": _RARE}
        case "database":
            if use.reads:
                yield {"do": "db_read", "to": to}
            if use.writes:
                yield {"do": "db_write", "to": to} | (part if use.reads else {})
        case "bucket":
            if use.reads:
                yield {"do": "object_get", "to": to, "receive": _FILE} | part
            if use.writes:
                yield {"do": "object_put", "to": to, "send": _FILE} | part
        case "queue":
            if use.writes:
                yield {"do": "queue_message", "to": to} | part
        case "topic":
            if use.writes:
                yield {"do": "push_notification", "to": to} | part


_ORDER: Final = ("cache", "database", "bucket", "queue", "topic")


def request_steps(
    uses: Iterable[Use], *, asked: bool, handed: Iterable[Store] = ()
) -> list[dict[str, Any]]:
    """Return the steps of one request or one piece of work.

    Args:
        uses: What the worker uses.
        asked: Whether a user waits for it.
        handed: What the work arrived through: a bucket it then reads the new file from.
    """
    found = [*(Use(s, reads=True, writes=False) for s in handed if s.kind == "bucket"), *uses]
    once = {(u.store.key): u for u in found}
    ordered = sorted(once.values(), key=lambda u: (_ORDER.index(u.store.kind), u.store.key))
    steps: list[dict[str, Any]] = [{"do": "compute", "time": _ANSWER_MS if asked else _WORK_MS}]
    steps += [dict(step) for use in ordered for step in _steps_for(use, asked=asked)]
    return steps
