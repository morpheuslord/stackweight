from __future__ import annotations

from decimal import Decimal

from stackweight.load.capacity import Utilisation
from stackweight.load.sweep import run_sweep


def test_run_sweep_reports_each_point() -> None:
    calls: list[tuple[int, int]] = []

    def at(scale: float) -> tuple[Decimal | None, list[Utilisation]]:
        return Decimal(str(scale)), []

    sweep = run_sweep(at, [1.0, 2.0, 3.0], on_point=lambda done, total: calls.append((done, total)))
    assert calls == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert [p.total_usd for p in sweep.points] == [Decimal("1.0"), Decimal("2.0"), Decimal("3.0")]
