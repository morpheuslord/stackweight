"""How work reaches the parts of a system that a load file does not cover yet."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from stackweight.define.model import NOTHING
from stackweight.define.parts import Delivery, Parts, Store, Worker
from stackweight.define.phrases import happened
from stackweight.history.words import join
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.fitting import puts
from stackweight.load.targets import resolve_target

__all__ = ["ALL", "CODE", "PEOPLE", "SCHEDULE", "Origin", "Reach"]

PEOPLE: Final = "people"
SCHEDULE: Final = "schedule"
CODE: Final = "code"
"""The answer that leaves it to what the code delivers, when several things do."""
ALL: Final = "all"
"""The answer that takes work from everything that puts some on the same queue."""
_NOT_HANDED: Final = frozenset({PEOPLE, SCHEDULE, CODE, NOTHING})

_RARE: Final = 0.1
"""The part of requests that leave work behind, until somebody says."""
_MOST_GUESSED: Final = 20
"""With more unknown workers than this, one is no longer assumed to call all the others."""
_MOST_CHOICES: Final = 12


@dataclass(frozen=True, slots=True)
class Origin:
    """A way work may reach a worker.

    Attributes:
        value: The key of another worker, the name of an action the file has, or one of the
            words above.
        say: The same as a sentence.
        through: What carries it, when something does.
        amount: Pieces of work per event that the load file already counts.
        inferred: The code delivers it, so the load engine finds the way by itself.
        parts: For :data:`ALL`, the origins it stands for.
    """

    value: str
    say: str
    through: Store | None = None
    amount: float | None = None
    inferred: bool = False
    parts: tuple[Origin, ...] = ()

    @property
    def handed(self) -> tuple[Origin, ...]:
        """The actions that hand the work over; none for people, a schedule or no work."""
        if self.value == ALL:
            return self.parts
        return () if self.value in _NOT_HANDED else (self,)


class Reach:
    """Finds how work may reach each new worker.

    Args:
        parts: The system.
        defs: The load file, under full addresses.
        named: The addresses it names.
        new: The workers it does not name.

    Attributes:
        origins: For each new worker, by key: the ways, the likeliest first, and whether the code
            settles which it is.
    """

    def __init__(
        self,
        parts: Parts,
        defs: CompiledDefinitions | None,
        named: frozenset[str],
        new: Sequence[Worker],
    ) -> None:
        """Work out the origins of every new worker."""
        self.parts = parts
        self.defs = defs
        self.named = named
        self.new = tuple(new)
        self.by_key = {w.key: w for w in new}
        self.fed = puts(defs, parts.graph) if defs is not None else {}
        self.read = {s.key for w in parts.workers for d in w.deliveries for s in d.way}
        self.origins = {w.key: self._origins(w) for w in self.new}

    @property
    def old_actions(self) -> list[str]:
        """The actions the load file has, without those that say a part has no work."""
        if self.defs is None:
            return []
        return [n for n, a in self.defs.doc.actions.items() if a.rate is None or a.rate != "0"]

    def _worker(self, key: str) -> Worker | None:
        return self.by_key.get(key)

    def action_of(self, value: str) -> str:
        """Return an origin's action as it is called while its own origin is not settled."""
        worker = self._worker(value)
        if worker is None:
            return value
        fed = bool(worker.deliveries) or worker.support
        return f"{'run' if fed and not worker.open else 'use'}_{worker.key}"

    def _producers(self, store: Store) -> list[tuple[str, float | None]]:
        """Return what puts work on a store, with the amount when the load file has it."""
        found = {a: n for m in sorted(store.members) for a, n in self.fed.get(m, ())}
        found = {a: n for a, n in found.items() if a not in self._takers(store)}
        out: list[tuple[str, float | None]] = [*found.items()]
        for worker in self.new:
            if any(u.writes and u.store.key == store.key for u in worker.uses):
                out.append((worker.key, None))
        return out

    def _takers(self, store: Store) -> set[str]:
        """Return the actions that take work from a store: they ask for messages, not send them."""
        if self.defs is None:
            return set()
        resources = self.parts.graph.resources
        out = {
            h.target
            for h in self.defs.handoffs
            if h.through is not None and store.members & {*resolve_target(h.through, resources)}
        }
        fed = {
            a
            for w in self.parts.workers
            if any(store in d.way for d in w.deliveries)
            for a in w.members
        }
        for name, action in self.defs.doc.actions.items():
            if action.runs_on is not None and fed & {*resolve_target(action.runs_on, resources)}:
                out.add(name)
        return out

    def _waiting_queues(self, worker: Worker) -> list[Store]:
        """Return the queues beside a worker that nothing is known to read."""
        return [
            s
            for s in self.parts.stores
            if s.kind == "queue"
            and s.key not in self.read
            and s.deployment == worker.deployment
            and not s.members & self.named
        ]

    def _origins(self, worker: Worker) -> tuple[tuple[Origin, ...], bool]:
        """Return the ways work may reach a worker, and whether the code settles which."""
        shown = [o for d in worker.deliveries for o in self._shown(d, worker)]
        if worker.open:
            shown.insert(0, Origin(PEOPLE, "From people who use it"))
        if len(shown) < 2:
            return (tuple(shown), True) if shown else (tuple(self._possible(worker)), False)
        idle = Origin(NOTHING, "It has no work")
        if all(o.inferred and (o.amount or o.value == SCHEDULE) for o in shown):
            ways = join(dict.fromkeys(o.say[:1].lower() + o.say[1:] for o in shown))
            return (Origin(CODE, f"As the code shows: {ways}", inferred=True),), True
        if all(o.through is not None for o in shown):
            carriers = join(dict.fromkeys(o.through.label for o in shown if o.through))
            every = Origin(ALL, f"From everything that puts work on {carriers}", parts=(*shown,))
            return (every, *shown, idle), False
        return (*shown, idle), False

    def _shown(self, delivery: Delivery, worker: Worker) -> list[Origin]:
        """Return the origins one delivery of the code comes to."""
        if not delivery.way:
            text = delivery.schedule or ""
            return [Origin(SCHEDULE, f"On its schedule, {text}", inferred=delivery.pushed)]
        first, last = delivery.way[0], delivery.way[-1]
        return [
            Origin(
                value,
                f"From {last.label}, when {happened(self.action_of(value), self.parts.names)}",
                last,
                amount,
                delivery.pushed,
            )
            for value, amount in self._producers(first)
            if value != worker.key
        ]

    def _possible(self, worker: Worker) -> list[Origin]:
        """Return what a person may choose from when the code shows nothing."""
        known = next((d.way[-1] for d in worker.deliveries if d.way), None)
        queue = known or next(iter(self._waiting_queues(worker)), None)
        before = self._before(worker)
        others = [
            *(w.key for w in before if w.open),
            *self.old_actions,
            *(w.key for w in before if not w.open and not _is_timed(w) and not w.support),
        ]
        called = []
        for value in others:
            when = happened(self.action_of(value), self.parts.names)
            if queue is not None:
                called.append(Origin(value, f"From {queue.label}, when {when}", queue))
            else:
                called.append(Origin(value, f"When {when}, which calls it"))
        people = Origin(PEOPLE, "From people who use it", known)
        timed, idle = Origin(SCHEDULE, "On a schedule"), Origin(NOTHING, "It has no work")
        if worker.support:
            return [idle, people, *called, timed]
        called = called[:_MOST_CHOICES]
        if not called or sum(not w.open for w in self.new) > _MOST_GUESSED:
            return [people, *called, timed, idle]
        return [*called, people, timed, idle]

    def _before(self, worker: Worker) -> list[Worker]:
        """Return the new workers asked about before this one; one after it could be a circle."""
        return self.ordered[: self.ordered.index(worker)]

    @cached_property
    def ordered(self) -> list[Worker]:
        """The new workers: what users call, what is not known, then what is handed work."""
        return sorted(
            self.new, key=lambda w: (not w.open, any(d.way for d in w.deliveries), w.support)
        )

    def usual(self, origin: Origin) -> float:
        """Return how often an action hands work over: what the file counts, or what is usual."""
        if origin.amount is not None:
            return origin.amount
        source = self._worker(origin.value)
        # A server puts something on a queue for some of its requests, not for each.
        asked = source is not None and self.origins[source.key][0][0].value == PEOPLE
        return _RARE if asked and origin.through is not None else 1.0


def _is_timed(worker: Worker) -> bool:
    return any(not d.way for d in worker.deliveries)
