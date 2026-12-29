"""Plain-text rendering of an estimate for ``stackweight estimate --format table``."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from stackweight.cli.cluster_table import cluster_lines
from stackweight.estimate.model import Estimate, LineItem, ResourceState

__all__ = [
    "money",
    "not_priced_lines",
    "own_price_lines",
    "render_table",
    "summary_lines",
    "worked_out_lines",
]

HEADERS: Final = ("RESOURCE", "COMPONENT", "CATEGORY", "QUANTITY", "MONTHLY USD")
_CENT: Final = Decimal("0.005")
_RIGHT: Final = frozenset({3, 4})
"""Columns aligned to the right (quantity and cost)."""

_STATE_WORDS: Final = (
    (ResourceState.PRICED, "priced"),
    (ResourceState.PRICED_WITH_ASSUMPTIONS, "with assumptions"),
    (ResourceState.FREE, "free"),
    (ResourceState.UNPRICED, "not priced"),
    (ResourceState.EXCLUDED, "excluded"),
)


def money(value: Decimal) -> str:
    """Return a US dollar amount with two decimal places."""
    return f"{value:.2f}"


def _quantity(item: LineItem) -> str:
    if item.quantity is None:
        return "-"
    text = f"{item.quantity:.4f}".rstrip("0").rstrip(".")
    return f"{text} {item.unit}" if item.unit else text


def _row(item: LineItem) -> tuple[str, ...]:
    cost = money(item.monthly_usd) if item.monthly_usd is not None else "-"
    component = item.label or item.component_id
    return (item.address, component, item.category, _quantity(item), cost)


def _grid(rows: Sequence[tuple[str, ...]]) -> list[str]:
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADERS))]
    lines = []
    for row in rows:
        cells = [
            cell.rjust(widths[i]) if i in _RIGHT else cell.ljust(widths[i])
            for i, cell in enumerate(row)
        ]
        lines.append("  ".join(cells).rstrip())
    return lines


def coverage_text(score: float) -> str:
    """Return a coverage score as a percentage; only a complete one reads 100%."""
    return f"{min(score, 0.99) if score < 1 else score:.0%}"


def summary_lines(estimate: Estimate) -> list[str]:
    """Return the total, the range, the display currency and coverage, one per line."""
    lines = [f"Total: {money(estimate.totals.total_usd)} USD per month"]
    nothing = bool(estimate.coverage.counts.get(ResourceState.UNPRICED, 0)) and not any(
        item.priced for item in estimate.line_items
    )
    if nothing:
        lines = ["Total: not known, because nothing that costs money has a price yet"]
    elif estimate.range_usd is not None:
        low, high = estimate.range_usd
        lines.append(f"Range: {money(low)} to {money(high)} USD per month")
    if not nothing and (worked := estimate.worked_out) is not None:
        lines.append(
            f"  of which worked out: ${money(worked.usd)}, between ${money(worked.low_usd)} "
            f"and ${money(worked.high_usd)}"
        )
    if (display := estimate.display) is not None:
        low, high = display.range
        lines.append(
            f"In {display.code}: {display.total:.2f} ({low:.2f} to {high:.2f}), {display.note}"
        )
    counts = estimate.coverage.counts
    words = [f"{counts.get(state, 0)} {word}" for state, word in _STATE_WORDS]
    if partly := estimate.coverage.partly_priced:
        words.insert(2 if counts.get(ResourceState.PRICED_WITH_ASSUMPTIONS) else 1, "")
        words[words.index("")] = f"{partly} of them only in part"
    parts = ", ".join(words)
    lost = estimate.coverage.left_out
    if not estimate.resource_states and not lost:
        return [*lines, "Coverage: the stack has no resources"]
    if lost:
        parts += f", {sum(x.count for x in lost)} left out"
    lines.append(f"Coverage: {coverage_text(estimate.coverage.score)} of resources ({parts})")
    if missing := _parts_without_price(estimate):
        what = "1 charge has" if len(missing) == 1 else f"{len(missing)} charges have"
        lines.append(f"Not in the total: {what} no price, on resources that are priced otherwise")
    for offer in estimate.alternatives:
        lines.append(
            f"Could save {money(offer.saving_usd)} USD per month: {offer.title} for "
            f"{offer.address} ({money(offer.monthly_usd)} instead of "
            f"{money(offer.replaces_usd)}; not in the total)"
        )
    return lines


def _parts_without_price(estimate: Estimate) -> list[LineItem]:
    """Return the charges without a price of resources whose other charges have one."""
    states = estimate.resource_states
    return [
        item
        for item in estimate.line_items
        if not item.priced and states.get(item.address) is not ResourceState.UNPRICED
    ]


def not_priced_lines(estimate: Estimate) -> list[str]:
    """Return what the total leaves out and why, one line for each, or nothing."""
    lines = [
        f"  {address}: {estimate.resource_reasons.get(address, 'no reason recorded')}"
        for address, state in estimate.resource_states.items()
        if state is ResourceState.UNPRICED
    ]
    lines.extend(f"  {x.name}: {x.reason}" for x in estimate.coverage.left_out)
    lines.extend(
        f"  {item.address} ({item.rule_id or item.component_id}): {item.reason}"
        for item in _parts_without_price(estimate)
    )
    return ["Not priced:", *lines] if lines else []


def worked_out_lines(estimate: Estimate) -> list[str]:
    """Return the usage figures nobody gave that the total rests on, one line for each reason."""
    found: dict[tuple[str, str], tuple[Decimal, list[str]]] = {}
    for item in estimate.line_items:
        cost = item.worked_out
        for figure in cost.figures if cost is not None else ():
            usd, on = found.get((figure.key, figure.reason), (Decimal(0), []))
            if item.address not in on:
                on = [*on, item.address]
            found[figure.key, figure.reason] = (usd + (item.monthly_usd or 0), on)
    lines = [
        f"  {key} of {on[0] if len(on) == 1 else f'{len(on)} resources'} (${money(usd)}): {reason}"
        for (key, reason), (usd, on) in sorted(found.items())
        if usd >= _CENT
    ]
    return ["Worked out, as nobody gave the figure:", *lines] if lines else []


def own_price_lines(estimate: Estimate) -> list[str]:
    """Return the lines priced with a figure a person entered, and where it comes from."""
    lines = []
    for item in estimate.line_items:
        if (own := item.own_price) is None:
            continue
        per = own.unit if own.per == 1 else f"{own.per:f} {own.unit}"
        by = f", entered by {own.entered_by}" if own.entered_by else ""
        instead = ", instead of the pulled price" if own.instead_of_pulled else ""
        price = f"{own.amount:f} {own.currency} per {per}"
        lines.append(f"  {item.address} {item.component_id}: {price} ({own.note}{by}){instead}")
    return ["Your own prices:", *lines] if lines else []


def render_table(estimate: Estimate, system: Sequence[str] = ()) -> str:
    """Render line items as aligned columns followed by totals, coverage and snapshots.

    Args:
        estimate: The estimate to show.
        system: Lines about the deployments and the copies, shown under the totals.

    Returns:
        The text, ending with a newline.
    """
    lines = _grid([HEADERS, *(_row(item) for item in estimate.line_items)])
    lines.append("")
    lines.extend(summary_lines(estimate))
    lines.extend(system)
    lines.extend(own_price_lines(estimate))
    lines.extend(worked_out_lines(estimate))
    lines.extend(not_priced_lines(estimate))
    for cluster in estimate.clusters:
        lines.extend(["", *cluster_lines(cluster), ""])
    if estimate.snapshot_ids:
        snapshots = ", ".join(f"{p} {s}" for p, s in estimate.snapshot_ids.items())
        lines.append(f"Prices: {snapshots}")
    return "\n".join(lines) + "\n"
