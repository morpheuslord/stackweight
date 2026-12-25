"""The words and columns of the history commands. Nothing here reads or changes anything."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final

import typer

from stackweight.history.figures import Crossing, Figures
from stackweight.history.words import FRAMEWORK_NAMES, count_word, join, labels_of, money
from stackweight.models.parsed_stack import Deployment, Framework, ParsedStack
from stackweight.models.resource import Resource
from stackweight.providers import PLATFORMS

__all__ = [
    "FOLLOWS",
    "MINUS",
    "cloud_of",
    "crossing_lines",
    "delta",
    "deployments",
    "framework",
    "holds",
    "holds_line",
    "link_lines",
    "overlap_lines",
    "place",
    "plain",
    "price_line",
    "price_words",
    "say",
    "table",
    "unpriced_words",
    "users",
    "when",
]

_WHOLE: Final = 10
_PLATFORMS: Final[Mapping[str, str]] = {
    "eks": "AWS",
    "aks": "Azure",
    "gke": "Google Cloud",
    "self_managed": "Own machines",
}
MINUS: Final = "\N{MINUS SIGN}"
FOLLOWS: Final = "\N{DOWNWARDS ARROW WITH TIP RIGHTWARDS}"
_ASCII: Final[Mapping[str, str]] = {MINUS: "-", FOLLOWS: ">", "…": "..."}


def plain(text: str) -> str:
    """Return text a terminal without these signs can still show (some of Windows' can't)."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        for sign, instead in _ASCII.items():
            text = text.replace(sign, instead)
    return text


def say(text: str = "") -> None:
    """Print a line of an answer."""
    typer.echo(plain(text))


def framework(name: str) -> str:
    """Return a framework as people write it."""
    return FRAMEWORK_NAMES.get(_known(name), name)


def _known(name: str) -> Framework:
    return name  # type: ignore[return-value]  # an unknown one falls back to itself


def when(at: str) -> str:
    """Return a time in this machine's own zone, to the minute."""
    return datetime.fromisoformat(at).astimezone().strftime("%Y-%m-%d %H:%M")


# -- money and users ---------------------------------------------------------------------------


def delta(value: Decimal) -> str:
    """Return a difference with its sign, coloured by what it means for the bill."""
    text = money(value, signed=True).replace("-", MINUS)
    if value == 0:
        return "+$0"
    return typer.style(text, fg=typer.colors.RED if value > 0 else typer.colors.GREEN)


def users(value: float | None) -> str:
    """Return a number of users as people say it."""
    return "an unknown number of" if value is None else f"{value:,.0f}"


def price_line(before: Decimal | None, after: Decimal) -> str:
    """Return ``Price   $1,148 to $1,203    +$55``."""
    if before is None:
        return f"  Price   {money(after)} a month"
    if before == after:
        return f"  Price   {money(after)}, same as before"
    return f"  Price   {money(before)} to {money(after)}    {delta(_shown(after) - _shown(before))}"


def _shown(value: Decimal) -> Decimal:
    """Return an amount as :func:`money` rounds it, so the difference shown fits the two."""
    return round(value, 0 if abs(value) >= _WHOLE else 2)


def holds(before: float | None, after: float | None) -> str | None:
    """Return what a system holds against before, or ``None`` when no load says."""
    if after is None:
        return None
    if before is None:
        return f"{users(after)} users"
    if users(before) == users(after):
        return f"{users(after)} users, same as before"
    return f"{users(before)} to {users(after)} users"


def holds_line(before: float | None, after: float | None) -> str | None:
    """Return ``Holds   1,410 users, same as before``."""
    text = holds(before, after)
    return f"  Holds   {text}" if text is not None else None


# -- the system --------------------------------------------------------------------------------


def place(root: str) -> str:
    """Return a deployment's folder as a path one can type."""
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


def table(rows: Sequence[Sequence[str]], *, right: frozenset[int] = frozenset()) -> list[str]:
    """Return rows as columns, two spaces in and three apart."""
    if not rows:
        return []
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = [
            cell.rjust(max(widths[i], 3)) if i in right else cell.ljust(widths[i])
            for i, cell in enumerate(row)
        ]
        lines.append(f"  {'   '.join(cells)}".rstrip())
    return lines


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


def unpriced_words(labels: Sequence[str]) -> str:
    """Return ``mail has no price, so the total leaves it out``."""
    if len(labels) == 1:
        return f"{labels[0]} has no price, so the total leaves it out"
    return f"{_things(labels)} have no price, so the total leaves them out"


def deployments(count: int) -> str:
    """Return ``4 deployments``."""
    return count_word(count, "deployment")
