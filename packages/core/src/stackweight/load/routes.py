"""Where each action's requests go, by the rules of the balancers in the code.

An action says what it asks for (``url``) and the rules say who answers. An action that names its
handlers itself (``at``, or a relation's ``then``) keeps them; when a balancer's rule gives those
the only shares there are, the requests are divided by them instead of evenly. A split that the
definition gives always wins.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from stackweight.graph.build import StackGraph
from stackweight.load.balancers import Balancer, RequestLine, Rule, Way, follow, read_balancers
from stackweight.load.balancers.naming import Names
from stackweight.load.balancers.revisions import revisions
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.handoff import HopWeights
from stackweight.load.parts import Part, part_names
from stackweight.load.request_schema import RequestDef
from stackweight.load.schema import HopDef, RelationDef
from stackweight.load.targets import resolve_target
from stackweight.load.targets_schema import GroupDef, Target
from stackweight.timeline.names import base_of

__all__ = ["Routed", "routes_of"]

_SAME: Final = 1e-9


@dataclass(slots=True)
class Routed:
    """What the code's rules say about a definition; see :class:`~stackweight.load.handoff.Fit`."""

    routes: dict[str, tuple[Part, ...]] = field(default_factory=dict)
    weights: dict[tuple[int, int], HopWeights] = field(default_factory=dict)
    notes: list[tuple[str, str]] = field(default_factory=list)


class _Reader:
    """Asks the balancers of one graph, which are only read when something needs them."""

    def __init__(self, graph: StackGraph) -> None:
        self.graph = graph
        self.names = Names(graph)
        self._found: list[Balancer] | None = None
        self.out = Routed()

    @property
    def balancers(self) -> list[Balancer]:
        if self._found is None:
            self._found = read_balancers(self.graph)
        return self._found

    def matched(self, target: Target) -> list[str]:
        return resolve_target(target, self.graph.resources)

    # By url ----------------------------------------------------------------------------------

    def by_url(self, name: str, request: RequestDef, url: str) -> None:
        """Follow one action's url."""
        where = f"actions.{name}.request.url"
        line = RequestLine.read(url, request.headers)
        before, starts = self._starts(request.path)
        if request.path and not starts:
            self.out.notes.append((where, "the code gives no rules for what 'path' names"))
            self.out.routes[name] = (Part(name, name, url),)
            return
        found = follow(self.balancers, line, starts)
        self.out.notes += [(where, note) for note in found.notes]
        for note in revisions(self.names, [a for way in found.ways for a in way.at]):
            self.out.notes.append((where, note))
        if not found.ways:
            self.out.notes.append((where, f"it reaches nothing: {found.problem}"))
            self.out.routes[name] = (Part(name, name, url),)
            return
        for way in found.ways:
            if way.missing:
                self.out.notes.append(
                    (where, f"{way.share:.4g} of it is for {way.missing}, "
                            "and nothing in the code is registered there")
                )  # fmt: skip
            elif way.answered:
                source, label = way.rules[-1]
                said = f"{source} ({label}) gives {way.answered}; it reaches no server"
                self.out.notes.append((where, said))
        self.out.routes[name] = self._parts(name, found.ways, before)

    def _starts(self, path: Sequence[Target]) -> tuple[list[Target], list[str]]:
        """Return what of a given path comes before the first balancer, and that balancer."""
        known = {b.address for b in self.balancers} | {b.works for b in self.balancers if b.works}
        before: list[Target] = []
        for target in path:
            if isinstance(target, str) and target in known:
                return before, [target]
            here = [a for a in self.matched(target) if a in known]
            if here:
                return before, here
            before.append(target)
        return before, []

    def _parts(self, name: str, ways: Sequence[Way], before: Sequence[Target]) -> tuple[Part, ...]:
        # A group that is only there for when another one fails is a part too; one that never
        # gets a request isn't.
        used = [w for w in ways if w.share > 0 or any(p.fails_over for p in w.picks)]
        asked = [w for w in used if not w.mirror]
        if len(asked) > 1 and all((w.at, w.path, w.answered) == (asked[0].at, asked[0].path, "")
                                  for w in asked):  # fmt: skip
            # Several names for one group: its versions share the servers.
            used = [replace(asked[0], share=1.0, picks=()), *(w for w in used if w.mirror)]
        named = part_names(name, len(used))
        return tuple(
            Part(
                name=part,
                action=name,
                at=self._group(way.at) if way.at else f"nothing registered with {way.missing}",
                path=() if way.mirror else (*before, *(a for a in way.path if a not in way.at)),
                share=way.share,
                picks=way.picks if len(used) > 1 else (),
                rules=way.rules,
                mirror=way.mirror,
                answered=way.answered,
                missing=way.missing,
                begins=way.begins,
            )
            for part, way in zip(named, used, strict=True)
        )

    def _group(self, addresses: Sequence[str]) -> Target:
        """Return the shortest target that names exactly these resources."""
        if len(addresses) == 1:
            return addresses[0]
        base = base_of(addresses[0])
        if self.matched(base) == sorted(addresses):
            return base
        kind = self.graph.resources[addresses[0]].type
        return GroupDef(type=kind, addresses=tuple(sorted(addresses)))

    # By the shares of what is named ----------------------------------------------------------

    def _shares(
        self, sources: Iterable[str], targets: Sequence[str], where: str
    ) -> tuple[Rule, list[Way]] | None:
        """Return the rule of ``sources`` that divides requests among just ``targets``.

        None when there is none, or when several do and give other shares, which is told.
        """
        behind = {b.works or b.address: b for b in self.balancers} | {
            b.address: b for b in self.balancers
        }
        wanted = set(targets)
        found: list[tuple[Rule, list[Way]]] = []
        for source in sources:
            balancer = behind.get(source)
            if balancer is None:
                continue
            for listener in balancer.listeners:
                for rule in listener.rules:
                    sends = [s for s in rule.sends if s.weight > 0 and s.rank == 0]
                    reached = {a for s in sends for a in s.to}
                    if len({s.through for s in sends}) < 2 or reached != wanted:
                        continue
                    alone = replace(rule, matches=())
                    one = replace(balancer, listeners=(replace(listener, rules=(alone,)),))
                    ways = follow([one], RequestLine(), [one.address]).ways
                    found.append((rule, [w for w in ways if not w.mirror]))
        if not found:
            return None
        first = {w.at: w.share for w in found[0][1]}
        for rule, others in found[1:]:
            if any(abs(first.get(w.at, 0.0) - w.share) > _SAME for w in others):
                self.out.notes.append(
                    (
                        where,
                        f"{found[0][0].source} and {rule.source} give these groups other shares, "
                        "so they are divided evenly; a request's 'url' says which rule is meant",
                    )
                )
                return None
        return found[0]

    def by_path(self, name: str, request: RequestDef) -> None:
        """Divide the requests of an action that names several handlers behind one balancer."""
        if request.at is None or not request.path:
            return
        targets = self.matched(request.at)
        if len(targets) < 2:
            return
        found = self._shares(self.matched(request.path[-1]), targets, f"actions.{name}.request.at")
        if found is None:
            return
        parts = self._parts(name, found[1], ())
        self.out.routes[name] = tuple(
            replace(p, path=tuple(request.path), given=True) for p in parts
        )

    def by_relation(self, index: int, relation: RelationDef) -> None:
        """Give the hops of a relation the shares of the balancer before them."""
        source: Target | None = relation.to
        hop: HopDef | None = relation.then
        position = 1
        while hop is not None and source is not None:
            if "split" not in hop.model_fields_set:
                targets = self.matched(hop.to)
                if len(targets) > 1:
                    found = self._shares(self.matched(source), targets, f"relations[{index}].then")
                    if found is not None:
                        rule, ways = found
                        weights = {a: w.share / len(w.at) for w in ways for a in w.at}
                        said = f"{rule.source} ({rule.label})"
                        self.out.weights[index, position] = HopWeights(weights, said)
            source, hop, position = hop.to, hop.then, position + 1


def routes_of(defs: CompiledDefinitions, graph: StackGraph) -> Routed:
    """Return where the requests of ``defs`` go on ``graph`` where only the code says it."""
    reader = _Reader(graph)
    doc = defs.original
    for name, action in doc.actions.items():
        request = action.request
        if request is None:
            continue
        if request.url is not None:
            reader.by_url(name, request, request.url)
        else:
            reader.by_path(name, request)
    for index, relation in enumerate(doc.relations):
        if relation.then is not None:
            reader.by_relation(index, relation)
    return reader.out
