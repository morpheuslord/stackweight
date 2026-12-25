"""Two versions on one diagram: every resource of either side once, marked with its change."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from stackweight.graph.build import StackGraph
from stackweight.graph.grouping import group_tree, security_group_hulls
from stackweight.history.model import Change, TrafficChange
from stackweight.history.traffic import traffic_between
from stackweight.load.engine import LoadResult
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight_server.history.views import ChangeDiagram, DiagramEdge, DiagramNode, NodeStatus


def _node(
    resource: Resource,
    status: NodeStatus,
    before_address: str | None,
    before_usd: Decimal | None,
    after_usd: Decimal | None,
) -> DiagramNode:
    # Validated with its stack already; doing it again is most of the time of this answer.
    return DiagramNode.model_construct(
        **dict(resource),
        status=status,
        before_address=before_address,
        before_usd=before_usd,
        after_usd=after_usd,
    )


def _joined(before: StackGraph, after: StackGraph, names: dict[str, str]) -> StackGraph:
    """Return a graph of both sides under the later addresses, for groups and hulls."""
    resources = {
        names.get(a, a): r.model_copy(update={"address": names.get(a, a)})
        for a, r in before.resources.items()
    }
    resources.update(after.resources)
    edges = [
        *after.edges,
        *(
            e.model_copy(
                update={
                    "source": names.get(e.source, e.source),
                    "target": names.get(e.target, e.target),
                }
            )
            for e in before.edges
        ),
    ]
    return StackGraph(resources=resources, edges=edges, zonal_types=after.zonal_types)


def _key(edge: Edge, names: dict[str, str]) -> tuple[str, str, str, str | None]:
    source, target = names.get(edge.source, edge.source), names.get(edge.target, edge.target)
    return source, target, edge.kind.value, edge.attribute


def _derived_names(before: StackGraph, after: StackGraph, names: dict[str, str]) -> dict[str, str]:
    """Return the names with those of the parts a resource brings along, such as its disk.

    ``web#root`` belongs to ``web``, so it moves when ``web`` does.
    """
    out = dict(names)
    for address in before.resources:
        owner, found, part = address.partition("#")
        moved = f"{names[owner]}#{part}" if found and owner in names else None
        if moved is not None and address not in out and moved in after.resources:
            out[address] = moved
    return out


def _traffic_edges(
    traffic: list[TrafficChange], known: set[tuple[str, str]], nodes: dict[str, NodeStatus]
) -> list[DiagramEdge]:
    """Return a link for traffic between two parts that no link in the code joins.

    The code rarely says that a server reads a database; the load definition does.
    """
    out = []
    for flow in traffic:
        ends = flow.source, flow.target
        if ends in known or not set(ends) <= nodes.keys():
            continue
        state: Literal["added", "removed", "same"] = "same"
        if "added" in (nodes[ends[0]], nodes[ends[1]]) or flow.before_per_s == 0:
            state = "added"
        elif "removed" in (nodes[ends[0]], nodes[ends[1]]) or flow.after_per_s == 0:
            state = "removed"
        edge = {"from": ends[0], "to": ends[1], "kind": EdgeKind.DATA_FLOW, "status": state}
        out.append(DiagramEdge.model_validate(edge))
    return out


def change_diagram(
    before: StackGraph,
    after: StackGraph,
    change: Change | None,
    costs: tuple[dict[str, Decimal], dict[str, Decimal]],
    loads: tuple[LoadResult | None, LoadResult | None] = (None, None),
) -> ChangeDiagram:
    """Return both sides on one diagram.

    Args:
        before: The earlier graph.
        after: The later graph.
        change: The comparison, once it is worked out. Without it resources are paired by
            address and only additions and removals are marked.
        costs: The monthly cost per address of either side.
        loads: The load either side was worked out with.
    """
    listed = {r.address: r for r in change.resources} if change is not None else {}
    names = {
        r.before_address: r.address
        for r in listed.values()
        if r.before_address is not None and r.status != "removed"
    }
    names = _derived_names(before, after, names)
    olds = {names.get(a, a): a for a in before.resources}
    nodes: list[DiagramNode] = []
    for address, resource in after.resources.items():
        entry = listed.get(address)
        old = olds.get(address)
        status: NodeStatus = "added" if old is None else "same"
        if entry is not None and entry.status != "removed":
            status = entry.status
        nodes.append(
            _node(
                resource,
                status,
                old if old != address else None,
                costs[0].get(old) if old is not None else None,
                costs[1].get(address),
            )
        )
    nodes.extend(
        _node(before.resources[old], "removed", None, costs[0].get(old), None)
        for address, old in olds.items()
        if address not in after.resources
    )
    first = {_key(e, names) for e in before.edges}
    second = {_key(e, {}) for e in after.edges}
    edges: list[DiagramEdge] = []
    for key in sorted(first | second, key=lambda k: (k[0], k[1], k[2], k[3] or "")):
        state: Literal["added", "removed", "same"] = "same"
        if key not in first:
            state = "added"
        elif key not in second:
            state = "removed"
        edges.append(
            DiagramEdge.model_validate(
                {"from": key[0], "to": key[1], "kind": key[2], "attribute": key[3], "status": state}
            )
        )
    traffic = traffic_between(*loads, names)
    drawn = {n.address: n.status for n in nodes}
    edges.extend(_traffic_edges(traffic, {(e.source, e.target) for e in edges}, drawn))
    both = _joined(before, after, names)
    return ChangeDiagram(
        resources=nodes,
        edges=edges,
        groups=group_tree(both),
        security_group_hulls=security_group_hulls(both),
        traffic=[t for t in traffic if t.source in drawn and t.target in drawn],
    )
