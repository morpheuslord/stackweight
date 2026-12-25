"""Plain-text rendering of a Kubernetes cluster's nodes and workloads."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from stackweight.kubernetes.model import ClusterFit, PoolFit, WorkloadFit
from stackweight.kubernetes.services import service_label

__all__ = ["cluster_lines"]

_POOLS: Final = ("NODE POOL", "MACHINE", "NODES", "CPU ASKED", "MEMORY ASKED", "MONTHLY USD")
_WORKLOADS: Final = ("WORKLOAD", "PODS", "CPU", "MEMORY GIB", "MONTHLY USD", "NOTE")
_SHOWN: Final = 25


def _money(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _share(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _nodes(pool: PoolFit) -> str:
    if pool.nodes is None:
        return "not known"
    text = _number(pool.nodes)
    if pool.nodes_lowest is not None and pool.nodes_lowest != pool.nodes_highest:
        text += f" ({pool.nodes_lowest} to {pool.nodes_highest})"
    return text


def _pool(pool: PoolFit) -> tuple[str, ...]:
    shares = (_share(pool.cpu_share), _share(pool.memory_share))
    return (pool.address, pool.machine or "-", _nodes(pool), *shares, _money(pool.monthly_usd))


def _workload(workload: WorkloadFit) -> tuple[str, ...]:
    return (
        workload.address,
        _number(workload.pods),
        _number(workload.cpu),
        _number(workload.memory_gib),
        _money(workload.monthly_usd),
        workload.note or "",
    )


def _grid(rows: Sequence[tuple[str, ...]], left: frozenset[int]) -> list[str]:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return [
        "  "
        + "  ".join(
            cell.ljust(widths[i]) if i in left else cell.rjust(widths[i])
            for i, cell in enumerate(row)
        ).rstrip()
        for row in rows
    ]


def cluster_lines(cluster: ClusterFit) -> list[str]:
    """Return one cluster's pools, workloads and waiting pods as lines of text.

    Args:
        cluster: The fit, with its costs.
    """
    lines = [f"Cluster {cluster.address} ({service_label(cluster.service, cluster.cloud)})"]
    if cluster.pools:
        lines += _grid([_POOLS, *(_pool(p) for p in cluster.pools)], frozenset({0, 1}))
        lines += [f"    {p.address}: {p.reason}" for p in cluster.pools if p.reason]
    if cluster.workloads:
        shown = cluster.workloads[:_SHOWN]
        lines += _grid([_WORKLOADS, *(_workload(w) for w in shown)], frozenset({0, 5}))
        if len(cluster.workloads) > _SHOWN:
            lines.append(f"  and {len(cluster.workloads) - _SHOWN} more workloads")
    if cluster.unused_usd is not None:
        lines.append(f"  Not asked for by any workload: {_money(cluster.unused_usd)} USD per month")
    for item in cluster.waiting:
        word = "pod waits" if item.pods == 1 else "pods wait"
        lines.append(f"  {item.address}: {item.pods} {word} for a node: {item.reason}")
    lines += [f"  Note: {note}" for note in cluster.notes]
    return lines
