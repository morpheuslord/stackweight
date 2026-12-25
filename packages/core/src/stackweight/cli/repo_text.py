"""The words and columns of the history commands. Nothing here reads or changes anything."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Final

from stackweight.cli.repo_basics import users
from stackweight.history.figures import Crossing, Figures
from stackweight.history.words import count_word, join, labels_of, money
from stackweight.models.parsed_stack import Deployment, ParsedStack
from stackweight.models.resource import Resource
from stackweight.providers import PLATFORMS

__all__ = [
    "cloud_of",
    "crossing_lines",
    "deployments",
    "holds",
    "holds_line",
    "holds_words",
    "link_lines",
    "overlap_lines",
    "place",
    "price_words",
    "unpriced_words",
]

_PLATFORMS: Final[Mapping[str, str]] = {
    "eks": "AWS",
    "aks": "Azure",
    "gke": "Google Cloud",
    "self_managed": "Own machines",
}


def holds(before: Figures | None, after: Figures) -> str | None:
    """Return what a system holds against before, or ``None`` when no load says."""
    if after.unsized:
        return (
            f"not known: the size of {_things(after.unsized)} comes with a price, which is missing"
        )
    return holds_words(before.holds_users if before is not None else None, after.holds_users)


def holds_words(before: float | None, after: float | None) -> str | None:
    """Return ``1,390 to 1,410 users``; ``None`` when neither side is known."""
    if after is None:
        return f"{users(before)} users before, not known now" if before is not None else None
    if before is None:
        return f"{users(after)} users"
    if users(before) == users(after):
        return f"{users(after)} users, same as before"
    return f"{users(before)} to {users(after)} users"


def holds_line(before: Figures | None, after: Figures) -> str | None:
    """Return ``Holds   1,410 users, same as before``."""
    text = holds(before, after)
    return f"  Holds   {text}" if text is not None else None


# -- the system --------------------------------------------------------------------------------


def place(root: str, others: Iterable[str] = ()) -> str:
    """Return a deployment's folder as a path one can type.

    A template that is the only thing deployed from its folder is shown as the folder.
    """
    path = PurePosixPath(root)
    if path.suffix and path.parent.name:
        beside = [o for o in others if o != root and PurePosixPath(o).parent == path.parent]
        if not beside:
            root = path.parent.as_posix()
    return root if root.startswith(("..", "/")) or ":" in root else f"./{root}".removesuffix("/.")


def _clouds(providers: Iterable[str], platform: str | None) -> str:
    listed = list(providers)
    named = [PLATFORMS[p].label for p in listed if p in PLATFORMS and p != "kubernetes"]
    if platform is not None and _PLATFORMS[platform] not in named:
        named = [_PLATFORMS[platform], *named]
    if not named:
        return "no cluster named" if "kubernetes" in listed else "-"
    return " and ".join(named[:2]) + (f" and {len(named) - 2} more" if len(named) > 2 else "")


def cloud_of(d: Deployment) -> str:
    """Return the cloud a deployment runs on."""
    return _clouds(d.providers, d.platform)


def _things(labels: Sequence[str]) -> str:
    """Name a few things and count the rest."""
    shown = list(dict.fromkeys(labels))
    if len(shown) > 4:
        return f"{', '.join(shown[:3])} and {len(shown) - 3} more"
    return join(shown)


def _labels(stack: ParsedStack) -> dict[str, str]:
    """Return short names that are unique in their own deployment: the text around says which."""
    groups: dict[str | None, list[Resource]] = {}
    for resource in stack.resources:
        groups.setdefault(resource.deployment, []).append(resource)
    return {a: label for group in groups.values() for a, label in labels_of(group).items()}


def link_lines(stack: ParsedStack) -> list[str]:
    """Return what the deployments use of each other, a line for each two."""
    labels = _labels(stack)
    owner = {r.address: r.deployment for r in stack.resources}
    found: dict[tuple[str, str], list[str]] = {}
    for link in stack.links:
        source, target = owner.get(link.source), owner.get(link.target)
        if source is not None and target is not None and source != target:
            found.setdefault((source, target), []).append(labels[link.target])
    lines = []
    for (source, target), used in found.items():
        count = len(set(used))
        where = {1: "in", 2: "both in"}.get(count, "all in")
        lines.append(f"{source} uses {_things(sorted(used))}, {where} {target}")
    return lines


def crossing_lines(crossings: Sequence[Crossing]) -> list[str]:
    """Return what goes from one cloud to another, with its delay and price."""
    lines = []
    for c in crossings:
        text = (
            f"{c.source} to {c.target} crosses from {PLATFORMS[c.source_cloud].label} "
            f"to {PLATFORMS[c.target_cloud].label}"
        )
        if c.adds_ms is not None:
            text += f", +{c.adds_ms:.0f} ms"
        lines.append(text + (f", {money(c.usd)} a month" if c.usd is not None else ", not priced"))
    return lines


def overlap_lines(stack: ParsedStack) -> list[str]:
    """Return what more than one deployment declares, and where it is counted."""
    labels = _labels(stack)
    owner = {r.address: r.deployment or "" for r in stack.resources}
    lines = []
    for overlap in stack.overlaps:
        by = join(dict.fromkeys(owner[a] for a in (overlap.address, *overlap.others) if a in owner))
        label = labels.get(overlap.address, overlap.address)
        lines.append(f"{label} is created by {by}. Counted once, in {owner[overlap.address]}.")
    return lines


def price_words(found: Figures) -> tuple[str | None, str | None]:
    """Return which clouds there are prices for, and which not."""
    have = join(PLATFORMS[p].label for p in found.with_prices)
    lack = join(PLATFORMS[p].label for p in found.without_prices)
    them = "it" if len(found.without_prices) == 1 else "them"
    return (
        f"prices found for {have}" if have else None,
        f"no prices for {lack}, so the total leaves {them} out" if lack else None,
    )


def unpriced_words(found: Figures) -> list[str]:
    """Return ``mail has no price, so the total leaves it out``, and the same for parts."""
    lines = []
    whole, parts = found.unpriced, found.partly_priced
    if whole:
        have, them = ("has", "it") if len(whole) == 1 else ("have", "them")
        lines.append(f"{_things(whole)} {have} no price, so the total leaves {them} out")
    if parts:
        have = "has" if len(parts) == 1 else "have"
        lines.append(f"{_things(parts)} {have} a part with no price, which the total leaves out")
    return lines


def deployments(count: int) -> str:
    """Return ``4 deployments``."""
    return count_word(count, "deployment")
