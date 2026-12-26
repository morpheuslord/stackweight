"""The life of one resource through many versions."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal

from stackweight.history.edits import Both, attribute_changes
from stackweight.history.measure import Meter, minus, state_of, total
from stackweight.history.model import AttributeChange, ResourceVersion
from stackweight.history.system import live_stack
from stackweight.history.version import Version
from stackweight.history.words import labels_of, setting_words
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource

__all__ = ["resource_history"]

ZERO: Final = Decimal(0)


def resource_history(
    versions: Sequence[tuple[str, datetime, Version]], address: str
) -> list[ResourceVersion]:
    """Return what one resource was in each version, the oldest first.

    Args:
        versions: The name, time and content of each version, the oldest first.
        address: The resource's address in the newest version that has it. Earlier versions
            are searched under the names it had then.
    """
    names: list[str | None] = [None] * len(versions)
    here: str | None = address
    later: ParsedStack | None = None
    home: str | None = None
    for i in range(len(versions) - 1, -1, -1):
        stack = versions[i][2].stack
        present = {r.address: r.deployment for r in stack.resources}
        # The same address in another deployment may be another resource.
        same = here in present and present[here] == home
        if later is not None and here is not None and not same:
            back = {b: a for a, b in Both.of(stack, later).names.items()}
            here = back.get(here, here)
        names[i] = here if here in present else None
        if here is not None and here in present:
            later, home = stack, present[here]
    out: list[ResourceVersion] = []
    meters: dict[int, Meter] = {}
    before: tuple[Resource, Decimal | None] | None = None
    last: Resource | None = None
    earlier: ParsedStack | None = None
    for (name, at, version), where in zip(versions, names, strict=True):
        resource = (
            next((r for r in version.stack.resources if r.address == where), None)
            if where is not None
            else None
        )
        usd = _resource_cost(version, where, meters) if where is not None else None
        if resource is None:
            if last is not None:
                out.append(_gone(name, at, last))
            before = last = None
            continue
        changes: list[AttributeChange] = []
        if last is not None and earlier is not None and last != resource:
            if last.address == resource.address:
                changes = attribute_changes(last, resource)
            else:
                both = Both.of(earlier, version.stack)
                changes = both.changes(resource.address, version.evaluator.catalog)
        out.append(_seen(name, at, resource, usd, before, changes))
        before, last, earlier = (resource, usd), resource, version.stack
    return out


def _resource_cost(version: Version, address: str, meters: dict[int, Meter]) -> Decimal | None:
    if version.evaluation is not None:
        state = state_of(version.evaluation)
    else:
        meter = meters.setdefault(id(version.evaluator), Meter(version.evaluator))
        state = meter.measure(live_stack(version.stack), version.scenario, version.definitions)
    own = [v for a, v in state.costs.items() if a.partition("#")[0] == address]
    return total(own) if own or address not in state.unpriced else None


def _gone(name: str, at: datetime, resource: Resource) -> ResourceVersion:
    label = labels_of([resource])[resource.address]
    return ResourceVersion(
        version=name, at=at, usd=None, status="removed", title=f"{label} removed"
    )


def _seen(
    name: str,
    at: datetime,
    resource: Resource,
    usd: Decimal | None,
    before: tuple[Resource, Decimal | None] | None,
    changes: list[AttributeChange],
) -> ResourceVersion:
    label = labels_of([resource])[resource.address]
    if before is None:
        return ResourceVersion(version=name, at=at, usd=usd, status="added", title=f"{label} added")
    moved = minus(usd or ZERO, before[1] or ZERO)
    status: Literal["changed", "follows", "same"]
    if changes:
        status = "changed"
        title = setting_words(label, [(c.name, c.before, c.after) for c in changes], moved or None)
    elif moved:
        status, title = "follows", f"{label} is used {'more' if moved > 0 else 'less'}"
    else:
        status, title = "same", "No change"
    return ResourceVersion(
        version=name, at=at, usd=usd, status=status, title=title, attributes=changes
    )
