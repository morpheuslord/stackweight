"""Splitting an action whose requests go to several groups into one part for each.

A canary gets 10% of the requests of an action and the stable group 90%. Each has its own
servers, queue, scaling rule and bill, so the load model treats them as two actions; what a person
sees is one action again (:mod:`stackweight.load.joined`). A part's name is that of its action,
an ``@`` and a number, which no action can have by itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from stackweight.load.balancers.model import Pick
from stackweight.load.request_schema import RequestDef
from stackweight.load.schema import ActionDef, DefinitionDoc
from stackweight.load.targets_schema import Target
from stackweight.timeline.schema import LoadProfileDef

__all__ = ["STANDBY", "Part", "owner_of", "part_names", "with_part_shapes", "with_parts"]

_MARK: Final = "@"
STANDBY: Final = 1e-9
"""The share of a group that only gets requests when another one fails."""


@dataclass(frozen=True, slots=True)
class Part:
    """The requests of an action that go one way.

    Attributes:
        name: The name the part goes by inside the load model.
        action: The action it belongs to.
        at: What handles them.
        path: What they pass before.
        share: Its part of the action's requests.
        picks: The choices that led there, so that they can be made again while groups fail.
        rules: What sent them there, as ``(resource, words)``.
        mirror: They are copies that nobody waits for.
        answered: What the last balancer answers by itself, when no group is reached.
        missing: What they are for when the code registers nothing there.
        begins: For copies, the balancer that makes them.
        given: Whether the definition says where they go, so that only the shares are the code's.
    """

    name: str
    action: str
    at: Target
    path: tuple[Target, ...] = ()
    share: float = 1.0
    picks: tuple[Pick, ...] = ()
    rules: tuple[tuple[str, str], ...] = ()
    mirror: bool = False
    answered: str = ""
    missing: str = ""
    begins: str = ""
    given: bool = field(default=False, compare=False)

    @property
    def rate_share(self) -> float:
        """The share its rate is worked out with, which is never quite nothing."""
        return max(self.share, STANDBY)


def owner_of(name: str) -> str:
    """Return the action that a part belongs to; an action is its own."""
    return name.partition(_MARK)[0]


def part_names(action: str, count: int) -> list[str]:
    """Return names for the parts of an action; one part keeps the action's own."""
    return [action] if count == 1 else [f"{action}{_MARK}{n + 1}" for n in range(count)]


def _request(request: RequestDef, part: Part) -> RequestDef:
    changed: dict[str, object] = {
        "at": part.at,
        "path": list(part.path),
        "url": None,
        "headers": {},
    }
    if part.answered:  # nobody does the work
        changed |= {"steps": [], "memory": None, "reply": 0.0}
    if part.mirror:  # the answer to a copy is thrown away where the copy was made
        changed["reply"] = 0.0
    return request.model_copy(update=changed)


def with_parts(doc: DefinitionDoc, routes: Mapping[str, Sequence[Part]]) -> DefinitionDoc:
    """Return ``doc`` with each action in ``routes`` replaced by its parts."""
    if not routes:
        return doc
    actions: dict[str, ActionDef] = {}
    for name, action in doc.actions.items():
        parts = routes.get(name)
        if parts is None or action.request is None:
            actions[name] = action
            continue
        for part in parts:
            changed: dict[str, object] = {"request": _request(action.request, part)}
            if part.answered:
                changed["then"] = []
            actions[part.name] = action.model_copy(update=changed)
    relations = [
        r.model_copy(update={"actions": _named(r.actions, routes)}) if r.actions else r
        for r in doc.relations
    ]
    profile = with_part_shapes(doc.load_profile, routes) if doc.load_profile is not None else None
    return doc.model_copy(
        update={"actions": actions, "relations": relations, "load_profile": profile}
    )


def _named(names: Sequence[str], routes: Mapping[str, Sequence[Part]]) -> list[str]:
    return [
        n for name in names for n in ([p.name for p in routes[name]] if name in routes else [name])
    ]


def with_part_shapes(
    profile: LoadProfileDef, routes: Mapping[str, Sequence[Part]]
) -> LoadProfileDef:
    """Return the profile with the shape an action has of its own given to each of its parts."""
    if not profile.per_action or not routes:
        return profile
    shapes = {
        n: shape for name, shape in profile.per_action.items() for n in _named([name], routes)
    }
    return profile.model_copy(update={"per_action": shapes})
