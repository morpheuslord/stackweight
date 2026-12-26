"""Plain-text rendering of response times, limits and a simulated load profile."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from stackweight.cli.estimate_table import money
from stackweight.cli.tables import columns, percent, scale
from stackweight.load.engine import LoadResult
from stackweight.scenario.evaluator import Evaluation
from stackweight.timeline.findings import clock, span
from stackweight.timeline.names import base_of, group_words
from stackweight.timeline.result import CostSeries, Finding, Fix, Timeline
from stackweight.timeline.scales import figure
from stackweight.timeline.steady import ActionLatency, HandedOut

__all__ = ["render_load", "timeline_lines"]

_ROWS: Final = 13
"""Rows of the table over time."""
_EVENTS: Final = 30
"""Rows of the table of what scales."""
_UNLIKE: Final = 1.05
"""Instances whose shares differ by less are as good as alike."""
_LEVELS: Final = {"breaks": "BREAKS", "slows": "SLOWS", "costs": "COSTS", "risk": "RISK"}


def _ms(value: float | None) -> str:
    if value is None:
        return "no limit"
    return f"{value:.1f}" if value < 100 else f"{value:,.0f}"


def _range(entry: ActionLatency) -> str:
    if entry.p95_low_ms is None or entry.p95_high_ms is None:
        return ""
    return f"{_ms(entry.p95_low_ms)} to {_ms(entry.p95_high_ms)}"


def _latency(load: LoadResult) -> list[str]:
    if not load.latency:
        return ["Response time: no action is under load"]
    unsure = any(not entry.certain for entry in load.latency)
    more = ("P95 RANGE",) if unsure else ()
    rows: list[tuple[str, ...]] = [
        ("ACTION", "LOAD", "PER S", "IDLE", "MEAN", "P50", "P95", "P99", *more)
    ]
    rows.extend(
        (
            entry.action,
            entry.load,
            f"{entry.per_s:.4g}",
            _ms(entry.idle_ms),
            _ms(entry.mean_ms),
            _ms(entry.p50_ms),
            _ms(entry.p95_ms),
            _ms(entry.p99_ms),
            *((_range(entry),) if unsure else ()),
        )
        for entry in load.latency
        if entry.idle_ms > 0.001
    )
    lines = ["Response time in ms, steady load:", *columns(rows, frozenset(range(2, 9)))]
    if unsure:
        lines += [
            "Range: over 85% busy, chance decides. 8 of 10 measurements of ten minutes",
            "should be in it.",
        ]
    for entry in load.latency:
        if entry.limited_by:
            where = ", ".join(entry.limited_by)
            lines.append(f"no limit: at {entry.load} load {entry.action} waits for {where}")
    return lines


def _groups(load: LoadResult) -> list[str]:
    """Return which group answers what part, for actions that a balancer's rules divide."""
    rows: list[tuple[str, ...]] = [("ACTION", "LOAD", "HANDLED BY", "SHARE", "MEAN", "P95", "RULE")]
    for entry in load.latency:
        trace = next((r for r in load.requests if r.action == entry.action), None)
        for route in entry.routes:
            ways = [w for w in (trace.routes if trace is not None else []) if w.rules]
            same = [w for w in ways if route.to in w.at] or [
                w for w in ways if base_of(route.to) in map(base_of, w.at)
            ]
            rule = same[0].rules[-1] if same else None
            rows.append(
                (
                    entry.action,
                    entry.load,
                    route.to + (" (copies)" if route.is_copy else ""),
                    percent(route.share),
                    _ms(route.mean_ms),
                    _ms(route.p95_ms),
                    f"{rule.source}, {rule.label}" if rule is not None else "",
                )
            )
    if len(rows) == 1:
        return []
    return [
        "",
        "Which group answers, by the rules in the code:",
        *columns(rows, frozenset({3, 4, 5})),
    ]


_NOTHING_THERE: Final = 1e6
"""A limit used so many times over at the start is one of a group that starts with nothing."""


def _limits(evaluation: Evaluation, top: int) -> list[str]:
    load = evaluation.load
    if load is None or not load.limits:
        return ["Limits: none is known for what this load uses"]
    shown = load.limits[:top]
    units = {a: s.unit for s in evaluation.scaling for a in (s.address, *s.members)}
    scaled = any(u.instances is not None for u in shown)
    head = ("SCALED TO", "AT START") if scaled else ()
    rows: list[tuple[str, ...]] = [("RESOURCE", "LIMIT", "AVERAGE", "PEAK", *head, "HOLDS UNTIL")]
    for u in shown:
        more: tuple[str, ...] = ()
        if u.instances is not None and u.use_at_start is not None:
            unit = units.get(u.address, "instances")
            unit = unit.removesuffix("s") if u.instances == 1 else unit
            first = percent(u.use_at_start) if u.use_at_start < _NOTHING_THERE else "none there"
            more = (f"{figure(u.instances)} {unit}", first)
        rows.append(
            (u.where, u.label, percent(u.use_average), percent(u.use_peak),
             *(more or ("",) * len(head)), scale(u.holds_until))
        )  # fmt: skip
    lines = [
        f"Limits ({len(shown)} of {len(load.limits)}, the first to be full on top):",
        *columns(rows, frozenset({2, 3, 5, 6} if scaled else {2, 3, 4})),
    ]
    if scaled:
        lines += [
            "Peak: with the instances that scaling has by then. At start: the same load with those",
            "it starts with.",
        ]
    return [
        *lines,
        "Holds until: the multiple of the average load at which it is full, with every",
        "instance its scaling may add.",
    ]


_HANDS: Final = {
    "random": "any instance at random",
    "round_robin": "each instance in turn",
    "least_requests": "the instance with the fewest requests",
    "two_choices": "the better of two instances",
    "two_draws": "the better of two draws, which may be the same instance",
    "hash": "always the same instance for a client",
}


def _handed(entry: HandedOut) -> list[str]:
    source = f" ({entry.source})" if entry.source is not None else ""
    text = f"  {entry.where}: {entry.by}{source}, {_HANDS.get(entry.algorithm, entry.algorithm)}"
    if entry.sticky_s and entry.algorithm != "hash":
        text += f"; a client stays for {span(entry.sticky_s)}"
    if entry.busiest > _UNLIKE:
        text += f"; the busiest instance gets {entry.busiest:.2g} times the average"
    return [text, *(f"    not followed: {what}" for what in entry.unread)]


def _balancing(load: LoadResult) -> list[str]:
    """Return who hands out the requests of each group with several instances to choose from."""
    if not load.balancing:
        return []
    return ["", "Requests go to:", *(line for b in load.balancing for line in _handed(b))]


def _fix(fix: Fix) -> str:
    text = fix.do
    if fix.instance_class is not None:
        text += f" ({fix.instance_class})"
    if fix.usd_per_month is not None:
        text += f", {_more(fix.usd_per_month)} per month"
    else:
        text += ", cost not known"
    return text


def _finding(finding: Finding, every: Sequence[Finding]) -> list[str]:
    lines = [f"  {clock(finding.at_s):>5}  {_LEVELS[finding.severity]:<6}  {finding.message}"]
    cause = every[finding.caused_by] if finding.caused_by is not None else None
    if finding.kind == "full" and cause is not None and cause.address is not None:
        slow = group_words(cause.address, cause.members)
        lines.append(f"{'':17}because of {slow}: {cause.label or 'no room for more requests'}")
    for fix in finding.fixes:
        outcome = "holds" if fix.holds else "does not hold"
        lines.append(f"{'':17}try: {_fix(fix)}: {outcome}")
    return lines


def _over_time(timeline: Timeline) -> list[str]:
    count = len(timeline.times_s)
    size = max(1, -(-count // _ROWS))
    actions = [a for a in timeline.actions if any(a.offered_per_s)]
    groups = [p for p in timeline.pools if p.scales_by is not None and len(set(p.paid)) > 1][:3]
    late = [a for a in actions if a.external]
    queues = [p for p in timeline.pools if max(p.oldest_s or [0.0]) > 1]
    header = ["TIME", "PER S", "SERVED", "FAILED", "P95 MS", "FULLEST LIMIT", "USE"]
    header += [f"{group_words(q.address, q.members)} WAIT" for q in queues]
    header += [f"{group_words(g.address, g.members)} INSTANCES" for g in groups]
    rows = [tuple(header)]
    for start in range(0, count, size):
        points = range(start, min(start + size, count))
        offered = sum(a.offered_per_s[n] for a in actions for n in points) / len(points)
        served = sum(a.served_per_s[n] for a in actions for n in points) / len(points)
        failed = max((a.error_rate[n] for a in actions for n in points), default=0.0)
        p95 = max((a.p95_ms[n] for a in late for n in points), default=0.0)
        fullest = max(
            (
                (max(u.use[n] for n in points), f"{group_words(u.address, u.members)} {u.label}")
                for u in timeline.limits
            ),
            default=(0.0, "-"),
        )
        rows.append(
            (
                clock(timeline.times_s[start]),
                f"{offered:.4g}",
                f"{served:.4g}",
                percent(failed),
                _ms(p95),
                fullest[1],
                percent(fullest[0]),
                *(span(max((q.oldest_s or [0.0])[n] for n in points)) for q in queues),
                *(f"{max(g.paid[n] for n in points):.3g}" for g in groups),
            )
        )
    return [
        "Over time (averages of requests, the worst of the rest):",
        *columns(rows, frozenset({1, 2, 3, 4, 6, *range(7, len(header))})),
    ]


def _bounds(low: float, high: float | None) -> str:
    return f"{figure(low)} to {figure(high)}" if high is not None else f"{figure(low)} or more"


def _parts(evaluation: Evaluation) -> list[str]:
    """Return every part that can scale, with its bounds and what makes its count change."""
    if not evaluation.scaling:
        return []
    rows: list[tuple[str, ...]] = [("RESOURCE", "NOW", "BOUNDS", "CHANGES WITH")]
    for s in evaluation.scaling:
        causes = [t.text for t in s.triggers]
        more = f" (and {len(causes) - 2} more)" if len(causes) > 2 else ""
        rows.append(
            (
                group_words(s.address, s.members),
                figure(s.now) if s.now is not None else "-",
                f"{_bounds(s.low, s.high)} {s.unit}",
                "; ".join(causes[:2]) + more or s.by,
            )
        )
    return ["", "What scales:", *columns(rows, frozenset({1}))]


def _scale_events(timeline: Timeline) -> list[str]:
    """Return every change of a count in time order, with its reason and cost."""
    found = sorted(
        ((e, t) for t in timeline.scaling for e in t.events),
        key=lambda pair: (pair[0].at_s, pair[1].address),
    )
    if not found:
        return []
    rows: list[tuple[str, ...]] = [("TIME", "RESOURCE", "COUNT", "WHY", "USD PER HOUR")]
    for event, track in found[:_EVENTS]:
        count = f"{figure(event.before)} to {figure(event.after)} {track.unit}"
        usd = event.usd_per_hour
        rows.append(
            (
                clock(event.at_s),
                group_words(track.address, track.members),
                count + (", the most" if event.at_most else ""),
                event.text,
                f"{usd:+.2f}" if usd is not None else "",
            )
        )
    lines = ["", "What scales, and when:", *columns(rows, frozenset({4}))]
    if len(found) > _EVENTS:
        lines.append(f"and {len(found) - _EVENTS} more, in the JSON output under timeline.scaling")
    return lines


def _cost(cost: CostSeries) -> list[str]:
    lines = [f"Cost of this time: {money(cost.total_usd)} USD"]
    if cost.usd_per_month is not None:
        lines[0] += f", {money(cost.usd_per_month)} USD per month if it repeats"
    if cost.extra_usd is not None:
        lines[0] += f", {_more(cost.extra_usd, 'than')} at the usual load"
    if cost.steady_usd_per_month is not None:
        lines.append(f"Without a profile: {money(cost.steady_usd_per_month)} USD per month")
    for address, average in cost.average_instances.items():
        lines.append(f"  {address}: {average:.3g} on average")
    return lines


def _more(usd: Decimal, link: str = "") -> str:
    """Return a difference in words, without a sign: ``3.20 USD more``, ``the same cost``."""
    shown = money(abs(usd))
    if Decimal(shown) == 0:
        return "the same cost as" if link else "at the same cost"
    return f"{shown} USD {'more' if usd > 0 else 'less'}{f' {link}' if link else ''}"


def timeline_lines(timeline: Timeline, *, assumptions: bool = False) -> list[str]:
    """Return the lines that describe a simulated profile.

    Args:
        timeline: The result.
        assumptions: List every figure used with its source, not only the assumed ones.
    """
    profile, summary = timeline.profile, timeline.summary
    lines = [
        f"Profile: {profile.kind}, {span(profile.duration_s)} in steps of "
        f"{span(profile.step_s)}, peak {profile.peak:.3g}x the average at "
        f"{clock(profile.peak_at_s)}",
        f"Requests: {summary.requests:,.0f}, {summary.failed:,.0f} failed "
        f"({percent(summary.error_rate)})",
        f"Breaks first: {summary.first_problem}"
        if summary.first_problem is not None
        else "Breaks first: nothing breaks",
        "",
        *_over_time(timeline),
        *_scale_events(timeline),
    ]
    if timeline.findings:
        lines += ["", "What happens:"]
        for finding in timeline.findings:
            lines += _finding(finding, timeline.findings)
    survival = timeline.survival
    if survival is not None:
        total = survival.usd_per_month
        cost = f", {_more(total)} per month" if total is not None else ""
        holds = "What holds together" if survival.holds else "The best found, which does not hold"
        lines += ["", f"{holds}{cost}:"]
        lines += [f"  {n}. {_fix(step)}" for n, step in enumerate(survival.steps, start=1)]
    if timeline.cost is not None:
        lines += ["", *_cost(timeline.cost)]
    shown = [a for a in timeline.assumptions if assumptions or a.basis == "assumed"]
    if shown:
        lines += ["", "Assumed (change them in the definitions):" if not assumptions else "Used:"]
        for a in shown:
            source = f" ({a.basis}: {a.url or a.note or 'no source'})" if assumptions else ""
            lines.append(f"  {a.what}: {a.value:g} {a.unit}{source}".rstrip())
    if timeline.gaps:
        lines += ["", "Not known, so not part of the simulation:"]
        lines += [f"  {address} {limit}: {reason}" for address, limit, reason in timeline.gaps]
    return lines


def render_load(
    evaluation: Evaluation,
    scenario: str,
    top: int,
    *,
    assumptions: bool = False,
    system: Sequence[str] = (),
) -> str:
    """Render response times, limits and the simulated profile as text.

    Args:
        evaluation: The evaluation to show.
        scenario: The scenario's name.
        top: How many limits to list.
        assumptions: List every figure used with its source.
        system: Lines about the deployments and the copies, shown first.
    """
    lines = [f"Scenario: {scenario}", *system]
    if evaluation.load is not None:
        lines += [
            "",
            *_latency(evaluation.load),
            *_groups(evaluation.load),
            "",
            *_limits(evaluation, top),
            *_balancing(evaluation.load),
            *_parts(evaluation),
        ]
        warnings = [d for d in evaluation.load.diagnostics if d.level == "warning"]
        lines += [f"Load warning: {d.path}: {d.message}" for d in warnings]
    if evaluation.timeline is not None:
        lines += ["", *timeline_lines(evaluation.timeline, assumptions=assumptions)]
    else:
        lines += ["", "No load profile: give --profile, --csv or a load_profile to simulate one."]
    return "\n".join(lines) + "\n"
