"""A comparison as Markdown: the comment on a pull request.

It says what the change costs, why, what the system then holds and what breaks first, and
folds the rest away. Names come from the code that is compared, so everything is escaped: no
name can add a link, a mention or a table row.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from stackweight.history.model import Capacity, Change, LoadScene, Step
from stackweight.history.plain import few, whole_users
from stackweight.history.scaling import scaling_sentence
from stackweight.history.words import money, number

__all__ = ["biggest", "change_markdown", "escape", "headline", "load_sentence", "smaller"]

_MOST_STEPS: Final = 10
_MOST_LISTED: Final = 40
_MOST_SCALING: Final = 5
_CENT: Final = Decimal("0.005")
"""Less than this shows as nothing, so it is not worth a row of its own."""
_LONGEST: Final = 300
_JOINER: Final = "&#8288;"
_UNSEEN: Final = frozenset({"Cc", "Cf", "Co", "Cs"})
_NUMBER: Final = re.compile(r"!(?=\d)")
"""What GitLab takes for a merge request."""
_SPECIAL: Final = re.compile(r"([\\`*_\[\]#|~>])")


def escape(text: str) -> str:
    """Return text that shows as it is in Markdown, on one line.

    GitHub and GitLab look for mentions, issues and addresses in the finished page, where an
    escaped sign is a sign again. A joiner that takes no room keeps those from matching.
    """
    # Signs nobody sees, such as those that turn the direction of writing, could hide a part.
    seen = "".join(c for c in text if c.isspace() or unicodedata.category(c) not in _UNSEEN)
    plain = " ".join(seen.split())
    if len(plain) > _LONGEST:
        plain = plain[: _LONGEST - 1] + "…"
    plain = plain.replace("&", "&amp;").replace("<", "&lt;")
    plain = _SPECIAL.sub(r"\\\1", plain).replace("\\#", f"\\#{_JOINER}")
    plain = _NUMBER.sub(f"!{_JOINER}", plain).replace("@", f"&#64;{_JOINER}")
    if plain.startswith("/"):  # GitLab runs a line such as "/close" as a command.
        plain = f"&#47;{plain[1:]}"
    return plain.replace("://", f":{_JOINER}&#47;/").replace("www.", f"www{_JOINER}&#46;")


def headline(change: Change) -> str:
    """Return the difference and both totals in one line."""
    before, after = change.before.total_usd, change.after.total_usd
    if change.lost_price:
        some = len(change.lost_price)
        what = "1 resource has" if some == 1 else f"{some} resources have"
        return (
            f"cost not known: {what} no price any more "
            f"({money(before)} before, {money(after)} without)"
        )
    if change.not_known and change.delta_usd == 0:
        has = "has" if len(change.not_known) == 1 else "have"
        return (
            f"cost not known: {few(change.not_known)} {has} no known price "
            f"({money(after)} a month without)"
        )
    without = f", not counting {few(change.not_known)}" if change.not_known else ""
    if change.delta_usd == 0:
        return f"no change, {money(after)} a month"
    share = f", {abs(change.delta_usd) / before:.0%}" if before > 0 else ""
    word = "more" if change.delta_usd > 0 else "less"
    size = money(abs(change.delta_usd))
    return f"{size} a month {word} ({money(before)} to {money(after)}{share}){without}"


def _users(value: float | None) -> str:
    return "not known" if value is None else number(whole_users(value))


def _first(side: Capacity) -> str:
    if side.first is None:
        return "What breaks first is not known: no limit is known for what the load uses."
    where = f"{side.first.label}, {side.first.title}"
    asked = f"with {number(side.users)} users" if side.users else "with this load"
    if side.first.used > 1:
        return f"Breaks {asked}: {where}, needs {side.first.used:.0%} of what it can take."
    return f"Would break first: {where}, {side.first.used:.0%} full {asked} at the peak."


def load_sentence(scene: LoadScene) -> list[str]:
    """Return what both sides hold and what is full first, a sentence each."""
    before, after = scene.before, scene.after
    out = []
    if before.holds_users is None and after.holds_users is None:
        out.append("How many users it holds is not known.")
    elif before.holds_users is not None and after.holds_users is not None:
        now, was = _users(after.holds_users), _users(before.holds_users)
        out.append(
            f"Still holds {now} users." if now == was else f"Holds {now} users, {was} before."
        )
    elif after.holds_users is None:
        out.append(
            f"How many users it holds is not known now, {_users(before.holds_users)} before."
        )
    else:
        out.append(f"Holds {_users(after.holds_users)} users, not known before.")
    out.append(_first(after))
    if after.hours_over:
        out.append(f"Over that limit {number(after.hours_over)} hours of the day.")
    return out


def _step_row(step: Step) -> str:
    usd = money(step.usd, signed=True)
    where = escape(step.deployment) if step.deployment else ""
    return f"| {usd} | {escape(step.title)} | {escape(step.why)} | {where} |"


def biggest(steps: Sequence[Step], most: int = _MOST_STEPS) -> tuple[list[Step], list[Step]]:
    """Return the steps that moved the price most, in their own order, and the others."""
    seen = [s for s in steps if s.usd is None or abs(s.usd) >= _CENT or s.kind != "follow"]
    ranked = sorted(seen, key=lambda s: (s.usd is not None, -abs(s.usd or Decimal(0))))
    top = {s.id for s in ranked[:most]}
    return [s for s in steps if s.id in top], [s for s in steps if s.id not in top]


def _others(steps: Sequence[Step]) -> str:
    known = sum((s.usd for s in steps if s.usd is not None), Decimal(0))
    return f"| {money(known, signed=True)} | {smaller(len(steps))} | | |"


def smaller(count: int) -> str:
    """Return the name of the row for changes too small for one of their own."""
    return "1 smaller change" if count == 1 else f"{count} smaller changes together"


def _why(change: Change) -> list[str]:
    if not change.steps:
        return []
    top, rest = biggest(change.steps)
    lines = ["", "| A month | What | Why | Deployment |", "| ---: | --- | --- | --- |"]
    lines += [_step_row(s) for s in top]
    if rest:
        lines.append(_others(rest))
    return lines


def _load(change: Change) -> list[str]:
    lines: list[str] = []
    for scene in change.scenes:
        lines += ["", f"**Load, {escape(scene.name)}.** " + escape(" ".join(load_sentence(scene)))]
        for fix in scene.fixes[:_MOST_LISTED]:
            if not fix.before or not fix.after:
                continue
            word = "helps" if fix.helps else "makes it worse"
            was, now = fix.before[0], fix.after[0]
            moved = f"{fix.label}, {was.title}, {was.used:.0%} to {now.used:.0%}"
            lines.append(f"- {escape(f'{fix.title}: {word}. {moved}')}")
    return lines


def _scaling(change: Change) -> list[str]:
    if not change.scaling:
        return []
    lines = [f"- {escape(scaling_sentence(c))}" for c in change.scaling[:_MOST_SCALING]]
    more = len(change.scaling) - len(lines)
    if more > 0:
        lines.append(f"- and {more} more")
    if len(lines) == 1:
        return ["", f"**Scaling.** {lines[0].removeprefix('- ')}"]
    return ["", "**Scaling.**", "", *lines]


def _folded(title: str, lines: Sequence[str]) -> list[str]:
    if not lines:
        return []
    shown = [*lines[:_MOST_LISTED]]
    if len(lines) > _MOST_LISTED:
        shown.append(f"- and {len(lines) - _MOST_LISTED} more")
    return ["", "<details>", f"<summary>{title}</summary>", "", *shown, "", "</details>"]


def _resources(change: Change) -> list[str]:
    out = []
    for r in change.resources:
        if r.status == "same":
            continue
        was = (
            f", was {escape(r.before_address)}" if r.before_address not in (None, r.address) else ""
        )
        moved = f"{money(r.before_usd)} to {money(r.after_usd)}"
        if r.status == "added":
            moved = money(r.after_usd)
        elif r.status == "removed":
            moved = f"was {money(r.before_usd)}"
        out.append(f"- {r.status}: {escape(r.address)}{was} ({moved})")
    return out


def change_markdown(change: Change, *, title: str = "Cost and load") -> str:
    """Return the comparison as a short Markdown comment.

    Args:
        change: The comparison.
        title: Its heading.
    """
    lines = [f"### {escape(title)}: {headline(change)}", "", escape(change.summary)]
    lines += _why(change)
    lines += _load(change)
    lines += _scaling(change)
    listed = _resources(change)
    differ = "1 resource differs" if len(listed) == 1 else f"{len(listed)} resources differ"
    lines += _folded(differ, listed)
    unpriced = [f"- {escape(label)}" for label in change.after.unpriced]
    have = "1 resource has" if len(unpriced) == 1 else f"{len(unpriced)} resources have"
    lines += _folded(f"{have} a part with no known price", unpriced)
    lost = [f"- {escape(name)}" for name in change.after.left_out]
    lines += _folded("In the code but not read or not known, so not in the total", lost)
    if change.grouped:
        lines += ["", "Some rows stand for several edits; together they add up exactly."]
    return "\n".join(lines) + "\n"
