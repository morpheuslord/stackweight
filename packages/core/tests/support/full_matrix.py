"""Cases of the test matrices that do not run with every build.

The matrices name every combination and most of them run each time. Those that repeat one with
another number, or need a server for long, run once a week and before a release:

    STACKWEIGHT_MATRIX=1 uv run pytest packages/core/tests/matrices apps/server/tests/history
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any, Final

import pytest

__all__ = ["WEEKLY", "full", "some"]

WEEKLY: Final = (
    pytest.mark.matrix,
    pytest.mark.skipif(
        not os.environ.get("STACKWEIGHT_MATRIX"),
        reason="a case of the full matrix; run with STACKWEIGHT_MATRIX=1",
    ),
)
"""The marks of a case that runs once a week."""


def full[F](test: F) -> F:
    """Run this test with the full matrix only."""
    for mark in WEEKLY:
        test = mark(test)  # type: ignore[operator]
    return test


def some(cases: Iterable[Any], always: Iterable[Any]) -> list[Any]:
    """Return the cases as parameters: those in ``always`` run with every build."""
    kept = list(always)
    out = []
    for case in cases:
        values = case if isinstance(case, tuple) else (case,)
        out.append(pytest.param(*values, marks=() if case in kept else WEEKLY))
    return out
