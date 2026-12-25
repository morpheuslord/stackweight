"""Plain-text rendering of a request flow for ``stackweight load --follow``."""

from __future__ import annotations

from stackweight.cli.tables import columns
from stackweight.history.flow import Flow, FlowHop
from stackweight.history.words import money, number

__all__ = ["render_flow"]


def _name(hop: FlowHop) -> str:
    where = f" [{hop.deployment}]" if hop.deployment else ""
    return f"{'  ' * hop.level}{hop.label}{where}"


def _time(hop: FlowHop) -> str:
    if hop.adds_ms is None:
        return "-"
    return f"{number(round(hop.adds_ms, 1))} ms"


def render_flow(flow: Flow) -> list[str]:
    """Return the hops of an action, each under the one that set it off."""
    rows = [("WHERE", "WHAT", "CALLS", "PER S", "TIME", "WAITED FOR", "FULL", "A MONTH")]
    rows += [
        (
            _name(hop),
            hop.detail,
            number(hop.calls),
            number(hop.per_s),
            _time(hop),
            "yes" if hop.waits else "no",
            "-" if hop.used is None else f"{hop.used:.0%}",
            "-" if hop.usd is None else money(hop.usd),
        )
        for hop in flow.hops
    ]
    scale = f" at {flow.scale:g} times today's rate" if flow.scale != 1 else ""
    lines = [
        f"{flow.title}{scale}: {number(flow.per_s)} a second at the peak, "
        f"{money(flow.total_usd)} a month",
        *columns(rows, frozenset({2, 3, 4, 6, 7})),
    ]
    if flow.waited_ms is not None:
        lines.append(f"The answer takes {number(round(flow.waited_ms, 1))} ms when nothing queues.")
    names = {h.id: h.label for h in flow.hops}
    if flow.over:
        over = ", ".join(dict.fromkeys(names[i] for i in flow.over))
        lines.append(f"Over its limit: {over}")
    if flow.unpriced:
        lines.append(f"With a part that has no price: {', '.join(flow.unpriced)}")
    return [*lines, *flow.notes]
