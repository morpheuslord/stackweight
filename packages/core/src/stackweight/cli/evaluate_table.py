"""Plain-text rendering of an evaluation for ``stackweight evaluate --format table``."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Final

from stackweight.cli.cluster_table import cluster_lines
from stackweight.cli.estimate_table import money, not_priced_lines, summary_lines, worked_out_lines
from stackweight.cli.load_table import timeline_lines
from stackweight.cli.tables import columns, percent, scale
from stackweight.load.bottlenecks import Bottleneck
from stackweight.load.engine import LoadResult
from stackweight.load.sweep import Sweep
from stackweight.scenario.evaluator import Evaluation

__all__ = ["DEFAULT_TOP", "render_evaluation"]

DEFAULT_TOP: Final = 10
"""How many bottlenecks the table lists unless told otherwise."""

_NOT_ASSESSABLE_PREFIX: Final = "not assessable: "


def _bottlenecks(bottlenecks: Sequence[Bottleneck], top: int) -> list[str]:
    if not bottlenecks:
        return ["Bottlenecks: none (no resource dimension has a capacity to compare with)"]
    shown = bottlenecks[:top]
    rows = [("RANK", "RESOURCE", "DIMENSION", "PEAK USE", "SATURATION SCALE")]
    rows.extend(
        (str(b.rank), b.address, b.dimension, percent(b.util_peak), scale(b.saturation_scale))
        for b in shown
    )
    return [
        f"Bottlenecks ({len(shown)} of {len(bottlenecks)}, the first to be full on top):",
        *columns(rows, frozenset({0, 3, 4})),
        "Saturation scale: the multiple of today's drivers at which peak use reaches 100%.",
    ]


def _unserved(load: LoadResult) -> list[str]:
    unserved = load.routing.unserved
    if not unserved:
        return ["Unserved demand: none"]
    lines = ["Unserved demand:"]
    lines.extend(
        f"  {u.action} {u.operation} -> {u.target}: {u.per_s_avg:.4g}/s on average"
        f" ({u.reason.replace('_', ' ')})"
        for u in unserved
    )
    return lines


def _not_assessable(load: LoadResult) -> list[str]:
    reasons = Counter(
        (u.reason or "no reason recorded").removeprefix(_NOT_ASSESSABLE_PREFIX)
        for u in load.utilisation
        if not u.assessable
    )
    if not reasons:
        return ["Not assessable: none"]
    total = sum(reasons.values())
    ordered = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
    width = len(str(ordered[0][1]))
    return [
        f"Not assessable: {total} resource dimension{'' if total == 1 else 's'}",
        *(f"  {count:>{width}}  {reason}" for reason, count in ordered),
    ]


def _sweep(sweep: Sweep) -> list[str]:
    rows = [("SCALE", "MONTHLY USD", "HIGHEST PEAK USE", "AT")]
    for point in sweep.points:
        cost = money(point.total_usd) if point.total_usd is not None else "-"
        if point.util_peak:
            pair, util = max(point.util_peak.items(), key=lambda item: (item[1], item[0]))
            rows.append((scale(point.scale), cost, percent(util), pair.replace("|", " ")))
        else:
            rows.append((scale(point.scale), cost, "-", "-"))
    return ["Sweep:", *columns(rows, frozenset({0, 1, 2}))]


def render_evaluation(
    evaluation: Evaluation, scenario: str, top: int = DEFAULT_TOP, system: Sequence[str] = ()
) -> str:
    """Render cost, clusters, bottlenecks, unserved demand, gaps and the sweep as text.

    Args:
        evaluation: The evaluation to show.
        scenario: The scenario's name.
        top: How many bottlenecks to list.
        system: Lines about the deployments and the copies, shown under the totals.

    Returns:
        The text, ending with a newline.
    """
    estimate = evaluation.estimate
    lines = [f"Scenario: {scenario}", *summary_lines(estimate), *system]
    lines.extend(worked_out_lines(estimate))
    lines.extend(not_priced_lines(estimate))
    for cluster in estimate.clusters:
        lines.extend(["", *cluster_lines(cluster)])
    if (load := evaluation.load) is not None:
        lines.append("")
        lines.extend(_bottlenecks(load.bottlenecks, top))
        lines.append("")
        lines.extend(_unserved(load))
        lines.extend(_not_assessable(load))
        warnings = [d for d in load.diagnostics if d.level == "warning"]
        lines.extend(f"Load warning: {d.path}: {d.message}" for d in warnings)
    blocked = [c for c in evaluation.access if c.allowed == "no"]
    if blocked:
        lines.append("")
        lines.append("Steps the stack's own rules do not allow:")
        lines.extend(f"  {c.source} -> {c.target}: {c.reason}" for c in blocked)
    if evaluation.timeline is not None:
        lines.append("")
        lines.extend(timeline_lines(evaluation.timeline))
    if evaluation.sweep is not None:
        lines.append("")
        lines.extend(_sweep(evaluation.sweep))
    if estimate.snapshot_ids:
        snapshots = ", ".join(f"{p} {s}" for p, s in estimate.snapshot_ids.items())
        lines.append("")
        lines.append(f"Prices: {snapshots}")
    return "\n".join(lines) + "\n"
