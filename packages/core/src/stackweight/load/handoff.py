"""Work one action hands to another, so one request can be followed through the whole system.

``then`` says that an action sets off another one: a photo that is shared is resized three
times, by a function in another deployment. The other action then runs as often as it is handed
work; it needs no rate of its own. :func:`chains` puts the actions in an order in which each
one comes after everything that hands it work, and refuses a circle.

What carries the work (``through``) gets the messages: the sender puts one there for each run,
and the worker takes it away again.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from stackweight.load.operations import Operation
from stackweight.load.parts import Part
from stackweight.load.schema import ActionDef, DefinitionDoc
from stackweight.load.targets import target_key
from stackweight.load.targets_schema import SelectorDef, Target

__all__ = [
    "ASSUMED_MESSAGE_BYTES",
    "NO_FIT",
    "Call",
    "Fit",
    "HandOff",
    "HopWeights",
    "chains",
    "declared_handoffs",
    "is_carrier",
    "message_calls",
]

ASSUMED_MESSAGE_BYTES: Final = 1024.0
"""Bytes of one message when the definition does not say."""

_CARRIERS: Final = re.compile(
    r"queue|topic|pubsub|event_bus|eventbus|stream|servicebus|eventhub|event_hub|eventgrid|broker"
)
_POLLED: Final = re.compile(r"sqs_queue")
"""Queues whose worker asks for messages and then deletes them, two requests a run."""
_PUSHED: Final = re.compile(r"sns_topic|cloudwatch_event_(?:bus|rule)")
"""Carriers that deliver by themselves at no charge: only what is put there counts."""
_TOPICS: Final = re.compile(r"sns_topic")
"""Carriers whose messages are counted as notifications."""


@dataclass(frozen=True, slots=True)
class HandOff:
    """One action setting off another.

    Attributes:
        source: The action that hands the work over; empty for a schedule.
        target: The action that does it.
        times: Pieces of work per event of the source that hands any over.
        share: The part of the source's events that do.
        batch: Pieces of work done in one run.
        through: What carries the work, when something does.
        message: Bytes of one message, and whether they are assumed.
        wait: The source waits until the work is done.
        path: Where it is written in the definition; empty when the code shows it.
        reason: What in the code shows it.
        way: For what the code shows, the addresses the work passes, first to last.
        counted: The source and the target already count the messages themselves.
        per_s: For a schedule, how often it runs.
    """

    source: str
    target: str
    times: float = 1.0
    share: float = 1.0
    batch: float = 1.0
    through: Target | None = None
    message: tuple[float, bool] = (ASSUMED_MESSAGE_BYTES, True)
    wait: bool = False
    path: str = ""
    reason: str = ""
    way: tuple[str, ...] = ()
    counted: bool = False
    per_s: float = 0.0

    @property
    def runs(self) -> float:
        """Runs of the target per event of the source."""
        return self.times * self.share / self.batch


@dataclass(frozen=True, slots=True)
class HopWeights:
    """The shares a balancer's rule gives the targets of a relation's hop, by address."""

    weights: Mapping[str, float]
    source: str


@dataclass(frozen=True, slots=True)
class Fit:
    """What the system tells about a definition: see :mod:`stackweight.load.fitting`.

    Attributes:
        delays: Milliseconds a step's call spends between regions, by action and step.
        inferred: Work the code shows being handed over.
        far: Milliseconds of network between the two ends of a hand-over, by the two actions.
        why: Where each of those figures comes from.
        routes: Where the requests of an action go, for those the code's rules decide it for.
        weights: Shares of a relation's hop that the code gives and the definition doesn't, by
            the relation's position and the hop's (0 for ``to``), with where they come from.
        notes: What to tell about either, as ``(path, words)``.
    """

    delays: Mapping[tuple[str, int], float] = field(default_factory=dict)
    inferred: tuple[HandOff, ...] = ()
    far: Mapping[tuple[str, str], float] = field(default_factory=dict)
    why: Mapping[tuple[str, str], str] = field(default_factory=dict)
    routes: Mapping[str, tuple[Part, ...]] = field(default_factory=dict)
    weights: Mapping[tuple[int, int], HopWeights] = field(default_factory=dict)
    notes: tuple[tuple[str, str], ...] = ()


NO_FIT: Final = Fit()


@dataclass(frozen=True, slots=True)
class Call:
    """Messages an action puts on a carrier or takes from it, beside its own steps."""

    to: Target
    amount: float
    send: float
    receive: float
    assumed: bool
    path: str

    @property
    def operation(self) -> Operation:
        """What the carrier counts it as."""
        if _TOPICS.search(_type_of(self.to)):
            return Operation.PUSH_NOTIFICATION
        return Operation.QUEUE_MESSAGE


def _type_of(target: Target) -> str:
    return target.type if isinstance(target, SelectorDef) else target


def is_carrier(target: Target) -> bool:
    """Whether a target holds messages, so that handing work through it costs some."""
    return _CARRIERS.search(_type_of(target)) is not None


def declared_handoffs(doc: DefinitionDoc) -> list[HandOff]:
    """Return every ``then`` of the definition, those of steps included."""
    out: list[HandOff] = []
    for name, action in doc.actions.items():
        for i, then in enumerate(action.then):
            message = (then.message, False) if then.message is not None else None
            out.append(
                HandOff(
                    source=name,
                    target=then.action,
                    times=then.times,
                    share=then.share,
                    batch=then.batch,
                    through=then.through,
                    message=message or (ASSUMED_MESSAGE_BYTES, True),
                    wait=then.wait,
                    path=f"actions.{name}.then[{i}]",
                )
            )
        steps = action.request.steps if action.request is not None else []
        for i, step in enumerate(steps):
            for j, then in enumerate(step.then):
                out.append(
                    HandOff(
                        source=name,
                        target=then.action,
                        times=then.times * step.times,
                        share=then.share * step.share,
                        batch=then.batch,
                        # The step itself is the message.
                        through=then.through or step.to,
                        message=(step.send, False)
                        if step.send is not None
                        else (ASSUMED_MESSAGE_BYTES, True),
                        wait=then.wait,
                        path=f"actions.{name}.request.steps[{i}].then[{j}]",
                    )
                )
    return out


def chains(names: Iterable[str], handoffs: Sequence[HandOff]) -> tuple[list[str], list[str] | None]:
    """Order actions so that each comes after what hands it work.

    Returns:
        The order, and the circle when there is one (its first name again at the end).
    """
    into: dict[str, set[str]] = {n: set() for n in names}
    onward: dict[str, list[str]] = {n: [] for n in into}
    for h in handoffs:
        if h.source in into and h.target in into:
            into[h.target].add(h.source)
            onward[h.source].append(h.target)
    left = {n: len(sources) for n, sources in into.items()}
    ready = [n for n, count in left.items() if count == 0]
    order: list[str] = []
    while ready:
        name = ready.pop(0)
        order.append(name)
        for target in sorted(set(onward[name])):
            left[target] -= 1
            if left[target] == 0:
                ready.append(target)
    if len(order) == len(into):
        return order, None
    stuck = {n for n, count in left.items() if count > 0}
    path = [min(stuck)]
    while True:  # every stuck action has a stuck source, so walking back meets itself
        source = min(into[path[-1]] & stuck)
        if source in path:
            return order, [source, *reversed(path[path.index(source) :])]
        path.append(source)


def message_calls(name: str, action: ActionDef, handoffs: Sequence[HandOff]) -> list[Call]:
    """Return the messages ``action`` sends and takes that its own steps do not count."""
    used = {
        target_key(s.to)
        for s in (action.request.steps if action.request is not None else [])
        if s.to is not None
    }
    out: list[Call] = []
    taken: set[str] = set()
    for h in handoffs:
        if h.counted:
            continue
        size, assumed = h.message
        if h.source == name:
            out += [
                Call(to, h.times * h.share, size, 0.0, assumed, h.path)
                for to in _sent_to(h)
                if is_carrier(to) and target_key(to) not in used
            ]
        through = h.through
        if h.target != name or through is None or not is_carrier(through):
            continue
        key = target_key(through)
        if key not in used and key not in taken and not _PUSHED.search(_type_of(through)):
            taken.add(key)
            requests = 2.0 if _POLLED.search(_type_of(through)) else h.batch
            out.append(Call(through, requests, 0.0, size * h.batch / requests, assumed, h.path))
    return [call for call in out if call.operation not in action.ops]


def _sent_to(handoff: HandOff) -> Sequence[Target]:
    """Return what gets a message of its own when the work is handed over."""
    if handoff.way:
        return handoff.way[1:]  # the source's step puts it on the first
    if ".steps[" in handoff.path or handoff.through is None:
        return ()
    return (handoff.through,)
