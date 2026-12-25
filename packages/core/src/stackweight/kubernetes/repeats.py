"""Notice directories that declare the same workloads.

A repository often holds one application several times: an overlay per environment, a chart
and the plain manifests made from it. Each is a deployment of its own and is counted, which is
right for environments and wrong for copies. Only a person knows which it is, so they are told.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Final

from stackweight.kubernetes.choice import scope_of
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.models.parsed_stack import StackWarning
from stackweight.models.resource import Resource

__all__ = ["repeated_workloads"]

_ENOUGH: Final = 0.5
"""Share of the smaller root's workloads that have to be in both."""
_LISTED: Final = 6


def repeated_workloads(resources: Iterable[Resource]) -> list[StackWarning]:
    """Return a warning when several roots declare largely the same workloads."""
    names: dict[str, set[str]] = defaultdict(set)
    for resource in resources:
        if resource.type in WORKLOAD_TYPES and resource.mode == "managed":
            names[scope_of(resource)].add(f"{resource.type}/{resource.name}")
    if len(names) < 2:
        return []
    where: dict[str, list[str]] = defaultdict(list)
    for scope, workloads in names.items():
        for workload in workloads:
            where[workload].append(scope)
    shared: dict[tuple[str, str], int] = defaultdict(int)
    for scopes in where.values():
        first, *others = sorted(scopes)
        for other in others:
            shared[first, other] += 1
    groups: dict[str, set[str]] = defaultdict(set)
    for (first, other), count in shared.items():
        if count >= _ENOUGH * min(len(names[first]), len(names[other])):
            groups[first] |= {first, other}
    out = []
    for group in groups.values():
        roots = sorted(s.removeprefix("kubernetes.").rstrip(":.") or "." for s in group)
        more = f" and {len(roots) - _LISTED} more" if len(roots) > _LISTED else ""
        out.append(
            StackWarning(
                code="kubernetes_same_workloads",
                message=(
                    f"{', '.join(roots[:_LISTED])}{more} declare the same workloads, and each is "
                    "counted as a deployment of its own; scan one directory if they are copies"
                ),
            )
        )
    return out
