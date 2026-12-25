"""Matrix 2: the shapes systems have, on every platform (:mod:`support.system_matrix`)."""

from __future__ import annotations

import pytest
from support import system_matrix
from support.matrix import Case, judged

QUICK = [
    c
    for c in system_matrix.cases(requests=6000, runs=3)
    if c.name.startswith(("one server, 80%", "one event loop", "chain", "a circle", "ten jobs",
                          "a test copy", "three clouds", "ECS tasks of two", "pods on"))
]  # fmt: skip


@pytest.mark.parametrize("case", QUICK, ids=lambda c: c.name)
def test_shape(case: Case) -> None:
    found = judged(case)
    assert found.ok, found.error or [str(c) for c in found.missed]


@pytest.mark.agreement
@pytest.mark.parametrize("case", system_matrix.cases(), ids=lambda c: c.name)
def test_shape_as_played(case: Case) -> None:
    found = judged(case)
    if not found.ok and case.name in system_matrix.KNOWN:
        pytest.xfail(system_matrix.KNOWN[case.name])
    assert found.ok, found.error or [str(c) for c in found.missed]
