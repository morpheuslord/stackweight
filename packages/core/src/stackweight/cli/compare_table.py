"""Plain-text rendering of a comparison for ``stackweight compare``."""

from __future__ import annotations

from decimal import Decimal

from stackweight.cli.tables import columns
from stackweight.history.markdown import biggest, headline, load_sentence, smaller
from stackweight.history.model import Change
from stackweight.history.scaling import scaling_sentence
from stackweight.history.words import money

__all__ = ["render_change"]


def _signed(usd: Decimal) -> str:
    """Return a difference to the cent, with no sign on nothing."""
    text = f"{usd:+.2f}"
    return "0.00" if Decimal(text) == 0 else text


def _exact(change: Change) -> list[str]:
    shown, rest = biggest(change.steps, len(change.steps))
    rows = [("A MONTH", "WHAT", "WHY", "WHERE")]
    rows += [
        (
            "not priced" if s.usd is None else _signed(s.usd),
            f"{s.title} [{s.deployment}]" if s.deployment else s.title,
            s.why,
            f"{s.file}:{s.line}" if s.file and s.line else s.file or "",
        )
        for s in shown
    ]
    if rest:
        small = sum((s.usd for s in rest if s.usd is not None), Decimal(0))
        rows.append((_signed(small), smaller(len(rest)), "", ""))
    unknown = change.not_known and not change.delta_usd
    rows.append(("not known" if unknown else _signed(change.delta_usd), "together", "", ""))
    return columns(rows, frozenset({0}))


def _load(change: Change) -> list[str]:
    lines: list[str] = []
    for scene in change.scenes:
        lines += ["", f"Load, {scene.name}:", *(f"  {s}" for s in load_sentence(scene))]
        for fix in scene.fixes:
            if fix.before and fix.after:
                word = "helps" if fix.helps else "makes it worse"
                a, b = fix.before[0], fix.after[0]
                moved = f"{a.used:.0%} to {b.used:.0%}"
                lines.append(f"  {fix.title}: {word}. {fix.label}, {a.title}, {moved}")
    return lines


def _resources(change: Change) -> list[str]:
    differ = [r for r in change.resources if r.status != "same"]
    if not differ:
        return []
    rows = [("STATUS", "RESOURCE", "BEFORE", "AFTER")]
    rows += [
        (
            r.status,
            r.address
            if r.before_address in (None, r.address)
            else f"{r.address} (was {r.before_address})",
            "-" if r.status == "added" else money(r.before_usd),
            "-" if r.status == "removed" else money(r.after_usd),
        )
        for r in differ
    ]
    return ["", *columns(rows, frozenset({2, 3}))]


def render_change(change: Change) -> str:
    """Return the comparison as text: the totals, every cause, the load and the resources."""
    lines = [headline(change), change.summary, ""]
    lines += _exact(change) if change.steps else ["Nothing changed the price."]
    if change.grouped:
        lines.append("Some lines stand for several edits; together they add up exactly.")
    lines += _load(change)
    if change.scaling:
        lines += ["", "Scaling:", *(f"  {scaling_sentence(c)}" for c in change.scaling)]
    lines += _resources(change)
    move = change.match
    if move.renamed:
        what = "1 resource" if move.matched == 1 else f"{move.matched} resources"
        lines += ["", f"{what} matched, {move.renamed} under another address."]
    if change.after.left_out:
        lines += ["", "In the code but not in the total: " + ", ".join(change.after.left_out)]
    if change.after.unpriced:
        lines += ["", "With a part that has no price: " + ", ".join(change.after.unpriced)]
    return "\n".join(lines) + "\n"
