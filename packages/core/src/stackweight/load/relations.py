"""Relation structure: the targets a relation names, cycles, and checks against a scan."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING

from stackweight.load.request_schema import RequestDef
from stackweight.load.schema import (
    ActionDef,
    DefinitionDoc,
    Diagnostic,
    HopDef,
    RelationDef,
    Target,
)
from stackweight.load.targets import ResourceGraph, resolve_target, target_key
from stackweight.models.resource import Resource

if TYPE_CHECKING:
    from stackweight.load.definitions import CompiledDefinitions

__all__ = [
    "cycle_errors",
    "handoff_targets",
    "relation_targets",
    "request_targets",
    "timeline_targets",
    "validate_against_graph",
]


def _hops(first: Target, then: HopDef | None, path: str) -> Iterator[tuple[Target, str]]:
    yield first, f"{path}.to"
    hop_path = f"{path}.then"
    while then is not None:
        yield then.to, f"{hop_path}.to"
        then, hop_path = then.then, f"{hop_path}.then"


def relation_targets(relation: RelationDef, index: int) -> Iterator[tuple[Target, str]]:
    """Yield every target a relation names, with its diagnostic path.

    Args:
        relation: The relation.
        index: Its position in ``relations``.

    Yields:
        ``(target, path)`` for ``to`` and each ``then`` hop, each replica, ``miss_to`` and
        each ``via``.
    """
    base = f"relations[{index}]"
    if relation.to is not None:
        yield from _hops(relation.to, relation.then, base)
    single = not isinstance(relation.replicate_to, list)
    for j, replica in enumerate(relation.replicas()):
        yield replica, f"{base}.replicate_to" + ("" if single else f"[{j}]")
    if isinstance(relation.miss_to, HopDef):
        yield from _hops(relation.miss_to.to, relation.miss_to.then, f"{base}.miss_to")
    elif relation.miss_to is not None:
        yield relation.miss_to, f"{base}.miss_to"
    single = not isinstance(relation.via, list)
    for j, via in enumerate(relation.vias()):
        yield via, f"{base}.via" + ("" if single else f"[{j}]")


def _chain_edges(relation: RelationDef) -> list[tuple[Target, Target]]:
    """Return the hop-to-hop steps an operation takes along one relation."""
    if relation.to is None:
        return []
    edges: list[tuple[Target, Target]] = []
    current, then = relation.to, relation.then
    while then is not None:
        edges.append((current, then.to))
        current, then = then.to, then.then
    miss = relation.miss_hop()
    if miss is not None:
        edges.append((relation.to, miss.to))
        current, then = miss.to, miss.then
        while then is not None:
            edges.append((current, then.to))
            current, then = then.to, then.then
    return edges


def _find_cycle(edges: Mapping[str, set[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(edges.get(node, ())):
            if state.get(nxt) == 1:
                return [*stack[stack.index(nxt) :], nxt]
            if nxt not in state and (found := visit(nxt)) is not None:
                return found
        stack.pop()
        state[node] = 2
        return None

    for start in sorted(edges):
        if start not in state and (found := visit(start)) is not None:
            return found
    return None


def cycle_errors(
    relations: Sequence[RelationDef], keys: Callable[[Target], Iterable[str]], what: str
) -> list[Diagnostic]:
    """Return an error for each operation whose relations route around a cycle.

    Args:
        relations: The definition's relations.
        keys: Maps a target to the node names it stands for (its text, or matched addresses).
        what: The plural noun used in messages, such as ``relations``.

    Returns:
        One error per operation with a cycle, naming the cycle.
    """
    found: list[Diagnostic] = []
    by_op: dict[str, list[int]] = {}
    for i, relation in enumerate(relations):
        by_op.setdefault(relation.op, []).append(i)
    for op, indexes in sorted(by_op.items()):
        edges: dict[str, set[str]] = {}
        owner: dict[tuple[str, str], int] = {}
        for i in indexes:
            for a, b in _chain_edges(relations[i]):
                for x in keys(a):
                    for y in keys(b):
                        edges.setdefault(x, set()).add(y)
                        owner.setdefault((x, y), i)
        cycle = _find_cycle(edges)
        if cycle is not None:
            index = owner[cycle[-2], cycle[-1]]
            message = f"{what} for {op} form a cycle: {' -> '.join(cycle)}"
            found.append(Diagnostic(level="error", path=f"relations[{index}]", message=message))
    return found


def request_targets(name: str, request: RequestDef) -> Iterator[tuple[Target, str]]:
    """Yield every target an action's request names, with its path in the document."""
    base = f"actions.{name}.request"
    yield from ((t, f"{base}.path[{i}]") for i, t in enumerate(request.path))
    if request.at is not None:
        yield request.at, f"{base}.at"
    for i, step in enumerate(request.steps):
        if step.to is not None:
            yield step.to, f"{base}.steps[{i}].to"
        if step.via is not None:
            yield step.via, f"{base}.steps[{i}].via"
        for j, then in enumerate(step.then):
            if then.through is not None:
                yield then.through, f"{base}.steps[{i}].then[{j}].through"


def handoff_targets(name: str, action: ActionDef) -> Iterator[tuple[Target, str]]:
    """Yield what carries the work an action hands to others, with its path."""
    for i, then in enumerate(action.then):
        if then.through is not None:
            yield then.through, f"actions.{name}.then[{i}].through"


def timeline_targets(doc: DefinitionDoc) -> Iterator[tuple[Target, str]]:
    """Yield every target that ``runtime`` and ``load_profile`` name, with its path."""
    for i, entry in enumerate(doc.runtime):
        base = f"runtime[{i}]"
        yield entry.target, f"{base}.target"
        for j, pool in enumerate(entry.connections):
            yield pool.to, f"{base}.connections[{j}].to"
        if entry.hosts is not None and entry.hosts.group is not None:
            yield entry.hosts.group, f"{base}.hosts.group"
    for i, event in enumerate(doc.load_profile.events if doc.load_profile is not None else []):
        if event.target is not None:
            yield event.target, f"load_profile.events[{i}].target"


def _request_targets(
    defs: CompiledDefinitions, resources: Mapping[str, Resource]
) -> Iterator[Diagnostic]:
    for name, action in defs.original.actions.items():
        if action.request is None:
            continue
        for target, path in request_targets(name, action.request):
            if not resolve_target(target, resources):
                message = f"{target_key(target)} matches no resource in this scan"
                yield Diagnostic(level="warning", path=path, message=message)


def validate_against_graph(defs: CompiledDefinitions, graph: ResourceGraph) -> list[Diagnostic]:
    """Check a compiled set against a scanned stack.

    Args:
        defs: The compiled definitions.
        graph: The stack's resources by address.

    Returns:
        A warning for every target or weight that matches no resource (relations, an action's
        ``runs_on``, the ``usage`` figures, ``runtime`` and the profile's events), and
        an error for each operation whose relations route around a cycle of resources.
    """
    out: list[Diagnostic] = []
    resources = graph.resources
    doc = defs.original
    out += [Diagnostic(level="warning", path=p, message=m) for p, m in defs.fit.notes]
    for name, action in doc.actions.items():
        if action.runs_on is not None and not resolve_target(action.runs_on, resources):
            message = f"{target_key(action.runs_on)} matches no resource in this scan"
            out.append(Diagnostic(level="warning", path=f"actions.{name}.runs_on", message=message))
    for name, service in doc.services.items():
        if service.resource is not None and service.resource not in resources:
            message = f"{service.resource} matches no resource in this scan"
            out.append(
                Diagnostic(level="warning", path=f"services.{name}.resource", message=message)
            )
    for j, entry in enumerate(doc.usage):
        if not resolve_target(entry.target, resources):
            message = f"{target_key(entry.target)} matches no resource in this scan"
            out.append(Diagnostic(level="warning", path=f"usage[{j}].target", message=message))
    out += _request_targets(defs, resources)
    carriers = [t for n, a in doc.actions.items() for t in handoff_targets(n, a)]
    for target, path in (*carriers, *timeline_targets(doc)):
        if not resolve_target(target, resources):
            message = f"{target_key(target)} matches no resource in this scan"
            out.append(Diagnostic(level="warning", path=path, message=message))
    for i, relation in enumerate(doc.relations):
        base = f"relations[{i}]"
        for target, path in relation_targets(relation, i):
            if not resolve_target(target, resources):
                message = f"{target_key(target)} matches no resource in this scan"
                out.append(Diagnostic(level="warning", path=path, message=message))
        hops: list[tuple[Target, dict[str, float] | None, str]] = []
        if relation.to is not None:
            hops.append((relation.to, relation.weights, base))
        then, hop_path = relation.then, f"{base}.then"
        while then is not None:
            hops.append((then.to, then.weights, hop_path))
            then, hop_path = then.then, f"{hop_path}.then"
        miss: HopDef | None = relation.miss_to if isinstance(relation.miss_to, HopDef) else None
        hop_path = f"{base}.miss_to"
        while miss is not None:
            hops.append((miss.to, miss.weights, hop_path))
            miss, hop_path = miss.then, f"{hop_path}.then"
        for target, weights, path in hops:
            matched = set(resolve_target(target, resources))
            for address in sorted((weights or {}).keys() - matched):
                message = f"{address} is not one of the matched targets"
                out.append(Diagnostic(level="warning", path=f"{path}.weights", message=message))
    out += cycle_errors(doc.relations, lambda t: resolve_target(t, resources), "targets")
    return out
