"""Calls that end their pool process abruptly, as the out-of-memory killer would.

They live in an importable module so a ``spawn`` pool process can unpickle them.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MARKER_ENV = "STACKWEIGHT_TEST_CRASH_MARKER"


def crash(*_args: Any, **_kwargs: Any) -> Any:
    """End this process at once, with no clean-up."""
    os._exit(137)


def crash_once(*args: Any, **kwargs: Any) -> Any:
    """End this process the first time it runs (per marker file), then evaluate normally."""
    marker = Path(os.environ[MARKER_ENV])
    if not marker.exists():
        marker.write_text("crashed")
        os._exit(137)
    from stackweight_server.evaluation.worker import evaluate_in_worker

    return evaluate_in_worker(*args, **kwargs)


def answer(value: int) -> int:
    """Return ``value``, to show the pool still works."""
    return value
