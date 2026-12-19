"""Evaluation order for the named values of a module, with reference cycles reported."""

from __future__ import annotations

from collections.abc import Mapping
from graphlib import TopologicalSorter


def strongly_connected(graph: Mapping[str, set[str]]) -> list[list[str]]:
    """Return the strongly connected components of ``graph`` (Tarjan, iterative).

    ``graph`` maps each node to the nodes it depends on; edges to unknown nodes are ignored.
    """
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0
    for start in sorted(graph):
        if start in index:
            continue
        work: list[tuple[str, list[str]]] = [(start, sorted(d for d in graph[start] if d in graph))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        while work:
            node, pending = work[-1]
            if pending:
                nxt = pending.pop()
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, sorted(d for d in graph[nxt] if d in graph)))
                elif nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(sorted(component))
    return components


def evaluation_order(graph: Mapping[str, set[str]]) -> tuple[list[str], list[list[str]]]:
    """Return an order that evaluates dependencies first, and the reference cycles found.

    Edges inside a cycle are dropped so every node still gets a place in the order; the caller
    treats references between members of a cycle as unknown.
    """
    cycles = [
        c
        for c in strongly_connected(graph)
        if len(c) > 1 or (len(c) == 1 and c[0] in graph.get(c[0], set()))
    ]
    member_of = {node: i for i, cycle in enumerate(cycles) for node in cycle}
    sorter: TopologicalSorter[str] = TopologicalSorter()
    for node in sorted(graph):
        deps = {
            d
            for d in graph[node]
            if d in graph and not (node in member_of and member_of.get(d) == member_of[node])
        }
        sorter.add(node, *sorted(deps))
    return list(sorter.static_order()), sorted(cycles)
