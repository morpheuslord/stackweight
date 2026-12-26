"""Read a stack for an environment, and write down which others there are."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

from stackweight.environments.effects import changed_sizes
from stackweight.environments.found import Found, Picked, Place
from stackweight.environments.names import canonical, is_known, matches
from stackweight.errors import StackweightError
from stackweight.ingest.environments import Environments
from stackweight.models.parsed_stack import Environment, ParsedStack, StackWarning, ValueSet
from stackweight.parsers.base import ParseOptions

__all__ = [
    "NOT_FOUND",
    "UnknownEnvironment",
    "check_found",
    "described",
    "not_found",
    "picks",
    "with_effects",
]

NOT_FOUND: Final = "environment_not_found"
"""Code of the warning about an environment that was asked for and that the code does not have."""


class UnknownEnvironment(StackweightError):
    """The code has no values for the environment that was asked for."""


_MOST_TRIED: Final = 6
_LARGEST: Final = 3000
"""Resources that may be read again in all, to say what environments would change."""


def picks(found: Environments, options: ParseOptions) -> dict[str, Picked]:
    """Return what each root is read with, by its framework and path."""
    out: dict[str, Picked] = {}
    for framework, roots in found.inventory.roots.items():
        for root in roots:
            place = Place(framework, root.as_posix())
            wanted = options.environments.get(place.root) or options.environment
            picked = found.picked(place, wanted) if wanted else None
            if picked is not None:
                out[place.key] = picked
    return out


def _status(
    items: list[Found], picked: Picked | None, options: ParseOptions, read: set[str]
) -> str:
    if picked is not None:
        return "picked" if matches(picked.name, items[0].name) else "unused"
    for item in items:
        if item.way == "setting" and item.setting in options.var_overrides | options.extra_vars:
            given = (options.var_overrides | options.extra_vars)[item.setting]
            if str(given) == item.name:
                return "default"
        elif item.current or (item.way == "workspace" and options.workspace == item.name):
            return "default"
    files = {f for i in items if i.way in ("files", "inventory", "group") for f in i.files}
    return "default" if files and files <= read else "unused"


def described(
    found: Environments, options: ParseOptions, read: Mapping[str, set[str]]
) -> list[Environment]:
    """Return the environments of the roots that were read, as they are kept with the stack.

    Args:
        found: What there is.
        options: What the stack was read with.
        read: The files read for each root.
    """
    groups: dict[tuple[Place | None, str], list[Found]] = {}
    for item in found.found:
        if item.place is None or item.place.key in read:
            groups.setdefault((item.place, canonical(item.name)), []).append(item)
    out = []
    for (place, _), items in groups.items():
        key = place.key if place is not None else None
        picked = options.picked.get(key) if key is not None else None
        status = _status(items, picked, options, read.get(key or "", set()))
        settings = [i.setting for i in items if i.way == "setting"]
        out.append(
            Environment.model_validate(
                {
                    "name": items[0].name,
                    "files": list(dict.fromkeys(f for i in items for f in i.files)),
                    "deployment": key,
                    "status": status,
                    "setting": settings[0] if settings else None,
                    "unread": next((i.why for i in items if i.why), None),
                }
            )
        )
    return out


def with_effects(
    stack: ParsedStack, options: ParseOptions, read_again: Callable[[ParseOptions], ParsedStack]
) -> ParsedStack:
    """Say what each environment that is not in use would change about counts and scaling.

    Nothing is said about a deployment somebody picked an environment for: the others are left
    out on purpose there. A large stack is not read again.

    Args:
        stack: The stack as it was read.
        options: What it was read with.
        read_again: Reads the same roots with other options.
    """
    settled = {e.deployment for e in stack.environments if e.status == "picked"}
    open_ = [
        e
        for e in stack.environments
        if e.status == "unused" and e.unread is None and e.deployment not in settled
    ]
    names = list(dict.fromkeys(canonical(e.name) for e in open_))
    names.sort(key=lambda n: not is_known(n))
    if not names or options.environment or len(stack.resources) > _LARGEST:
        return stack
    roots = {d.name: d.root for d in stack.deployments}
    alone = len(roots) == 1
    sets: dict[tuple[str, str | None], list[ValueSet]] = {}
    affordable = _LARGEST // max(len(stack.resources), 1)
    for name in names[: min(_MOST_TRIED, affordable)]:
        mine = {e.deployment for e in open_ if canonical(e.name) == name}
        chosen = {root: name for d, root in roots.items() if alone or d in mine}
        again = read_again(options.model_copy(update={"environments": chosen}))
        owner = {r.address.partition("[")[0]: r.deployment for r in again.resources}
        for change in changed_sizes(stack, again):
            of = None if alone else owner.get(change.address.partition("[")[0])
            sets.setdefault((name, of), []).append(change)
    return stack.model_copy(
        update={
            "environments": [
                e.model_copy(update={"sets": sets.get((canonical(e.name), e.deployment), [])})
                if e in open_
                else e
                for e in stack.environments
            ]
        }
    )


def not_found(found: Environments, options: ParseOptions) -> list[StackWarning]:
    """Say which names that were asked for no root has values for."""
    wanted = [options.environment] if options.environment else []
    wanted += [n for r, n in options.environments.items() if not _has(found, r, n)]
    known = ", ".join(found.names()) or "none"
    return [
        StackWarning(
            code=NOT_FOUND,
            message=_wrapped(found, name)
            or f"there is no environment called {name} (there are: {known})",
            what=name,
        )
        for name in dict.fromkeys(wanted)
        if name != options.environment or not found.has(name)
    ]


def _wrapped(found: Environments, name: str) -> str | None:
    """Say why an environment that is there can't be read, when that is so."""
    for item in found.found:
        if item.way == "unread" and matches(item.name, name):
            return f"{name} is in {', '.join(item.files)}, which is not read. {item.why}"
    return None


def check_found(stack: ParsedStack) -> None:
    """Refuse a stack that was asked for an environment it does not have.

    Its figures would be those of other values than the person thinks.

    Raises:
        UnknownEnvironment: It does not have one.
    """
    for warning in stack.warnings:
        if warning.code == NOT_FOUND:
            raise UnknownEnvironment(warning.message)


def _has(found: Environments, root: str, name: str) -> bool:
    return any(
        f.place is not None and f.place.root == root and f.way != "unread" and matches(f.name, name)
        for f in found.found
    )
