"""Calls that end their pool process abruptly, as the out-of-memory killer would, or that fail.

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


def _no_such_driver() -> Any:
    from stackweight.load.definitions import DefinitionError
    from stackweight.load.schema import Diagnostic

    problem = Diagnostic(level="error", path="driver_values.x", message="no such driver")
    raise DefinitionError([problem])


def _no() -> Any:
    msg = "no"
    raise ValueError(msg)


def misfit() -> Any:
    """Fail with an error that cannot be made again from its own arguments."""
    from stackweight_server.evaluation.worker import sendable

    return sendable(_no_such_driver)()


def refuse() -> Any:
    """Fail with an ordinary error."""
    from stackweight_server.evaluation.worker import sendable

    return sendable(_no)()
