"""Aligned columns and the figures the load tables share."""

from __future__ import annotations

from collections.abc import Sequence

__all__ = ["columns", "percent", "scale"]


def percent(util: float | None) -> str:
    """Return a utilisation as a percentage; None (no finite capacity) is ``unbounded``."""
    return "unbounded" if util is None else f"{util * 100:.1f}%"


def scale(value: float | None) -> str:
    """Return a driver scale such as ``0.06x``, or ``-`` when there is none."""
    return "-" if value is None else f"{value:.3g}x"


def columns(rows: Sequence[tuple[str, ...]], right: frozenset[int]) -> list[str]:
    """Return rows as aligned lines; the columns in ``right`` are aligned right."""
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return [
        "  ".join(
            cell.rjust(widths[i]) if i in right else cell.ljust(widths[i])
            for i, cell in enumerate(row)
        ).rstrip()
        for row in rows
    ]
