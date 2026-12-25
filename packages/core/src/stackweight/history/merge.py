"""Joining two lines of versions: each deployment from the side that changed it.

A version holds what was read from the code, not the code, so the parts that are joined are
whole deployments and the load definition. One that only one side changed since the versions
parted comes from that side. One that both changed differently is a conflict, and somebody has
to say which side to take.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Literal

from stackweight.history.ids import stack_id
from stackweight.history.system import (
    SystemSettings,
    arrange,
    deployment_stack,
    joined_stack,
    unprefixed,
)
from stackweight.models.parsed_stack import Deployment, ParsedStack

__all__ = ["LOAD", "Conflict", "MergeResult", "MergeSide", "Side", "merge_systems", "settings_of"]

LOAD: Final = "load"
"""The name of the load definition among the choices."""

type Side = Literal["ours", "theirs"]


@dataclass(frozen=True, slots=True)
class MergeSide:
    """One version to join: its system and its load definition as text."""

    stack: ParsedStack
    load_yaml: str | None = None


@dataclass(frozen=True, slots=True)
class Conflict:
    """Something both sides changed in different ways.

    Attributes:
        name: The deployment, or :data:`LOAD`.
        reason: What each side did, in plain words.
        ours: What our side did: ``added``, ``changed`` or ``removed``.
        theirs: What the other side did.
    """

    name: str
    reason: str
    ours: Literal["added", "changed", "removed"]
    theirs: Literal["added", "changed", "removed"]


@dataclass(frozen=True, slots=True)
class MergeResult:
    """The joined version, or what stands in its way.

    Attributes:
        stack: The joined system; ``None`` while there are conflicts.
        load_yaml: The load definition it goes with.
        conflicts: What needs a choice.
        taken: The side each deployment and the load definition came from. What is equal on
            both sides came from ``ours``.
    """

    stack: ParsedStack | None
    load_yaml: str | None
    conflicts: list[Conflict]
    taken: dict[str, Side] = field(default_factory=dict)


def settings_of(stack: ParsedStack) -> SystemSettings:
    """Return the decisions a system was put together with, as far as it shows them."""
    owners = {
        o.address: d
        for o in stack.overlaps
        if o.decided and (d := _deployment_of(stack, o.address)) is not None
    }
    return SystemSettings(
        roles={d.name: d.role for d in stack.deployments},
        copy_of={d.name: d.copy_of for d in stack.deployments if d.copy_of is not None},
        order=[d.name for d in stack.deployments],
        owners=owners,
    )


def _deployment_of(stack: ParsedStack, address: str) -> str | None:
    return next((r.deployment for r in stack.resources if r.address == address), None)


def _named(side: MergeSide | None) -> dict[str, Deployment]:
    if side is None:
        return {}
    if not side.stack.deployments:
        framework = side.stack.frameworks[0] if side.stack.frameworks else "terraform"
        return {"base": Deployment(name="base", root=".", framework=framework)}
    return {d.name: d for d in side.stack.deployments}


def _content(side: MergeSide | None, name: str) -> str | None:
    """Return what one side holds of a deployment, as a hash; ``None`` when it has none."""
    found = _named(side).get(name)
    if side is None or found is None:
        return None
    # A deployment's addresses change when another of its framework joins the system.
    stack = unprefixed(deployment_stack(side.stack, name), found)
    plain = found.model_copy(update={"kept_from": None, "platform": None, "providers": []})
    # Its resources only say which deployment they are in while there are several.
    unsaid: dict[str, object] = {
        name: [item.model_copy(update={"deployment": None}) for item in items]
        for name, items in (
            ("resources", stack.resources),
            ("outputs", stack.outputs),
            ("states", stack.states),
        )
    }
    return stack_id(stack.model_copy(update={**unsaid, "deployments": [plain], "warnings": []}))


def _what(before: str | None, now: str | None) -> Literal["added", "changed", "removed"]:
    if before is None:
        return "added"
    return "removed" if now is None else "changed"


def _choose(
    name: str,
    contents: tuple[str | None, str | None, str | None],
    choices: Mapping[str, Side],
    conflicts: list[Conflict],
) -> Side:
    base, ours, theirs = contents
    if theirs in (ours, base):
        return "ours"
    if ours == base:
        return "theirs"
    chosen = choices.get(name)
    if chosen is not None:
        return chosen
    a, b = _what(base, ours), _what(base, theirs)
    what = "The load definition was" if name == LOAD else f"{name} was"
    reason = (
        f"{what} {a} on both sides, in different ways"
        if a == b
        else f"{what} {a} on our side and {b} on the other"
    )
    conflicts.append(Conflict(name, reason, a, b))
    return "ours"


def merge_systems(
    base: MergeSide | None,
    ours: MergeSide,
    theirs: MergeSide,
    choices: Mapping[str, Side] | None = None,
    *,
    settings: SystemSettings | None = None,
    at: datetime | None = None,
) -> MergeResult:
    """Join two versions that parted from ``base``.

    Args:
        base: The last version both sides have; ``None`` when they have none in common.
        ours: The version that is merged into.
        theirs: The version that is merged.
        choices: ``ours`` or ``theirs`` per deployment, or for :data:`LOAD`, where both sides
            changed it.
        settings: What people decided about the deployments; read from ``ours``, then
            ``theirs``, when not given.
        at: When the joined system is put together; now when not given.
    """
    chosen = dict(choices or {})
    conflicts: list[Conflict] = []
    taken: dict[str, Side] = {}
    names = [*_named(ours), *(n for n in _named(theirs) if n not in _named(ours))]
    for name in names:
        contents = _content(base, name), _content(ours, name), _content(theirs, name)
        taken[name] = _choose(name, contents, chosen, conflicts)
    loads = (base.load_yaml if base is not None else None), ours.load_yaml, theirs.load_yaml
    taken[LOAD] = _choose(LOAD, loads, chosen, conflicts)
    load_yaml = theirs.load_yaml if taken[LOAD] == "theirs" else ours.load_yaml
    if conflicts:
        return MergeResult(None, load_yaml, conflicts, taken)
    parts: list[tuple[Deployment, ParsedStack]] = []
    for name in names:
        side = theirs if taken[name] == "theirs" else ours
        found = _named(side).get(name)
        if found is not None:
            parts.append((found, deployment_stack(side.stack, name)))
    if not parts:
        return MergeResult(ours.stack, load_yaml, [], taken)
    if settings is None:
        a, b = settings_of(ours.stack), settings_of(theirs.stack)
        roles = {**b.roles, **a.roles}
        copy_of = {**b.copy_of, **a.copy_of}
        order = [*a.order, *(n for n in b.order if n not in a.order)]
        for name, side_name in taken.items():
            if side_name == "theirs" and name in b.roles:
                roles[name] = b.roles[name]
                copy_of.pop(name, None)
                if name in b.copy_of:
                    copy_of[name] = b.copy_of[name]
        settings = SystemSettings(
            roles=roles, copy_of=copy_of, order=order, owners={**b.owners, **a.owners}
        )
    moment = at if at is not None else datetime.now(UTC)
    return MergeResult(arrange(joined_stack(parts, moment), settings), load_yaml, [], taken)
