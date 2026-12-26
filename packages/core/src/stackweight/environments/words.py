"""Say in plain words which environments a stack has, and what the ones not in use would change."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Final

from stackweight.environments.names import main_first
from stackweight.history.plain import count_word
from stackweight.history.words import join
from stackweight.models.parsed_stack import Environment, ParsedStack, ValueSet

__all__ = ["adds_instances", "effect_words", "unused_words"]

_NAMED: Final = 4
_MOST_FIRST: Final = ("max", "target", "desired", "count", "min")


def _weight(change: ValueSet) -> int:
    """Rank changes: what lets a group grow says the most."""
    name = (change.attribute or "").rpartition(".")[2]
    if change.attribute is None:
        return 1
    return next((i for i, w in enumerate(_MOST_FIRST) if w in name), len(_MOST_FIRST)) * 2


def effect_words(change: ValueSet) -> str:
    """Return what one value does, such as ``sets max_size of aws_autoscaling_group.web to 20``."""
    if change.attribute is None:
        return f"adds {change.address}{f' to {change.scales}' if change.scales else ''}"
    if change.attribute == "count":
        return f"makes {change.value} of {change.address} (there are {change.now} now)"
    now = f" (it is {change.now} now)" if change.now is not None else ""
    return f"sets {change.attribute} of {change.address} to {change.value}{now}"


def _behind(environment: Environment) -> str:
    """Return what to call an environment's values: its files, or its name."""
    if environment.setting is not None:
        return f"{environment.setting}={environment.name}"
    names = [PurePosixPath(f).name for f in environment.files]
    if any(n == "samconfig.toml" for n in names):
        return f"[{environment.name}] of samconfig.toml"
    if len(set(names)) < 2 and len(environment.files) == 1:
        return environment.files[0]
    return f"the values of {environment.name}"


def _effects(environment: Environment, most: int) -> str | None:
    ranked = sorted(environment.sets, key=_weight)
    if not ranked:
        return None
    said = [effect_words(c) for c in ranked[:most]]
    left = len(ranked) - len(said)
    if left:
        said.append(f"changes {count_word(left, 'more setting')} of size and scaling")
    return f"{_behind(environment)} {join(said)}"


def unused_words(stack: ParsedStack) -> list[str]:
    """Return a line for each deployment whose code has values for environments nobody picked."""
    out = []
    several = len(stack.deployments) > 1
    settled = {e.deployment for e in stack.environments if e.status == "picked"}
    for name in dict.fromkeys(e.deployment for e in stack.environments):
        if name in settled:
            continue
        mine = [e for e in stack.environments if e.deployment == name]
        unused = sorted((e for e in mine if e.status == "unused"), key=lambda e: main_first(e.name))
        readable = [e for e in unused if e.unread is None]
        for item in unused:
            if item.unread is not None:
                out.append(f"{', '.join(item.files)} is not read. {item.unread}.")
        if not readable:
            continue
        where = f"{name}: " if several and name is not None else ""
        used = [e for e in mine if e.status == "default"]
        shown = [_behind(e) for e in readable[:_NAMED]]
        more = len(readable) - len(shown)
        listed = join([*shown, f"{more} more"] if more else shown)
        verb = "is" if len(readable) == 1 else "are"
        head = f"{where}{listed} {verb} not in use"
        if used:
            head += f"; it is read for {join([e.name for e in used])}"
        effects = [text for e in readable if (text := _effects(e, 2)) is not None]
        tail = f" {effects[0]}." if effects else ""
        out.append(f"{head}. Pick one with --env {readable[0].name}.{tail}")
    return list(dict.fromkeys(out))


def adds_instances(environments: Sequence[Environment], group: str) -> str | None:
    """Return which values that are not in use would let a group grow, or ``None``.

    Args:
        environments: Those of the stack.
        group: The address of the group.
    """
    for item in sorted(environments, key=lambda e: main_first(e.name)):
        for change in sorted(item.sets, key=_weight) if item.status == "unused" else ():
            leaf = (change.attribute or "").rpartition(".")[2]
            if group in (change.address, change.scales) and ("max" in leaf or not leaf):
                return f"{_behind(item)}, which is not in use, {effect_words(change)}"
    return None
