"""Matrix 1: every way load changes over time at every level (:mod:`support.load_matrix`).

Every build checks all of them against arithmetic and against what has to hold for any system.
Playing them request by request takes minutes, so that runs weekly and before a release:

    uv run pytest packages/core/tests/matrix --agreement
"""

from __future__ import annotations

import pytest
from support import load_matrix
from support.matrix import Case, judged

QUICK = load_matrix.cases(requests=20_000, runs=0)
FULL = load_matrix.cases()


@pytest.mark.parametrize("case", QUICK, ids=lambda c: c.name)
def test_load_over_time(case: Case) -> None:
    found = judged(case)
    assert found.ok, found.error or [str(c) for c in found.missed]


@pytest.mark.agreement
@pytest.mark.parametrize("case", FULL, ids=lambda c: c.name)
def test_load_over_time_as_played(case: Case) -> None:
    found = judged(case)
    if not found.ok and case.name in load_matrix.KNOWN:
        pytest.xfail(load_matrix.KNOWN[case.name])
    assert found.ok, found.error or [str(c) for c in found.missed]
