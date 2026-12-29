"""The security map as text for a terminal."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Final

from stackweight.history.plain import count_word
from stackweight.security.model import (
    ACTIONS,
    SEVERITIES,
    AcceptedProblem,
    Action,
    Difference,
    LiveAlert,
    MapFinding,
    MapPath,
    SecurityMap,
    SecurityProblem,
)

__all__ = ["render_security", "summary_line"]

_MAX_FINDINGS: Final = 20
_MAX_PATHS: Final = 5
_HEADS: Final[Mapping[Action, str]] = {
    "now": "Fix now",
    "soon": "Fix soon",
    "look": "Look at it",
    "fine": "Nothing gets through as it is",
}
_COUNTED: Final[Mapping[Action, str]] = {
    "now": "to fix now",
    "soon": "to fix soon",
    "look": "to look at",
}
_ORIGINS: Final = {
    "by_hand": "Changed by hand since the code was applied.",
    "not_applied": "The code was changed and is not applied yet.",
    "both": "Both the code and the running cloud changed.",
}
_WIDTH: Final = max(len(s) for s in SEVERITIES)


def summary_line(found: SecurityMap) -> str:
    """Return the map in one line."""
    counts = found.counts
    return (
        f"{counts.running} of {count_word(counts.in_code, 'resource')} found running, "
        f"{counts.open} open to the internet, {_to_do(counts.problems)}"
    )


def _to_do(problems: Mapping[Action, int]) -> str:
    told = [f"{problems[a]} {_COUNTED[a]}" for a in ACTIONS if a in problems and a != "fine"]
    return ", ".join(told) or "nothing to do"


def render_security(found: SecurityMap, *, everything: bool = False) -> str:
    """Return the map as plain text.

    Args:
        found: The map.
        everything: Whether to list every difference, way and finding as well, which the problems
            already sum up.
    """
    lines = [
        f"The running cloud, read by {found.tool} on {found.read_at:%Y-%m-%d %H:%M} UTC",
        f"  {summary_line(found)}",
        *_problems(found.problems),
        *_accepted(found.accepted),
        *_alerts(found.alerts),
        *_open(found),
        *(_lines(found) if everything else ()),
        *_refuted(found),
        *_unsure(found),
        *_gaps(found),
    ]
    return "\n".join(lines) + "\n"


def _problems(rows: Sequence[SecurityProblem]) -> Iterator[str]:
    for action in ACTIONS:
        for n, row in enumerate(r for r in rows if r.action == action):
            if n == 0:
                yield ""
                yield f"{_HEADS[action]}:"
            yield f"  {row.title}"
            origin = _ORIGINS.get(row.origin or "")
            yield from (f"      {w}" for w in [*([origin] if origin else []), *row.why])
            if row.missing:
                yield f"      Not sure: {'; '.join(row.missing)}."
            yield from (f"      {b}" for b in row.breaks)
            if row.fix:
                yield f"      Fix: {row.fix}{f' {row.keeps}' if row.keeps else ''}"


def _accepted(rows: Sequence[AcceptedProblem]) -> Iterator[str]:
    if not rows:
        return
    yield ""
    yield "Accepted, so not counted:"
    for row in rows:
        until = f", until {row.until.isoformat()}" if row.until else ""
        yield f"  {row.problem.title}"
        yield f"      {row.reason}{until}"


def _alerts(rows: Sequence[LiveAlert]) -> Iterator[str]:
    if not rows:
        return
    yield ""
    yield "GVA's own rules say of the logs, which nothing here checked:"
    for row in rows:
        by = f", {', '.join(row.by[:3])}" if row.by else ""
        times = f" {row.times} times" if row.times > 1 else ""
        yield f"  {row.severity}: {row.title}{times}{by}"


def _lines(found: SecurityMap) -> Iterator[str]:
    yield from _differences(found.differences)
    yield from _paths(found.paths, looked=found.paths_read)
    yield from _findings(found.findings)


def _open(found: SecurityMap) -> Iterator[str]:
    rows = [r for r in found.resources if r.internet == "yes"]
    yield ""
    if not rows:
        yield "Open to the internet: nothing in this code"
        return
    yield "Open to the internet:"
    wider = {a for d in found.differences if d.kind == "opened" for a in d.affects}
    width = max(len(r.address) for r in rows)
    for row in rows:
        ports = {None: "", "all": "every port"}.get(row.ports, f"ports {row.ports}")
        if row.ports and row.ports != "all" and not set(",-") & set(row.ports):
            ports = f"port {row.ports}"
        note = ""
        if row.code_level == "internet":
            note = "more open than the code" if row.address in wider else "as in the code"
        elif row.code_level not in ("unknown", None):
            note = "closed in the code"
        yield f"  {row.address:<{width}}  {ports:<14}  {note}".rstrip()


def _differences(rows: Sequence[Difference]) -> Iterator[str]:
    yield ""
    if not rows:
        yield "Different from the code: nothing"
        return
    yield "Different from the code:"
    for row in rows:
        yield f"  {row.severity:<{_WIDTH}}  {row.message}"


def _paths(rows: Sequence[MapPath], *, looked: bool) -> Iterator[str]:
    if not looked:
        return
    yield ""
    rows = [r for r in rows if r.verdict != "refuted"]
    if not rows:
        yield "Ways an attacker could take: none found"
        return
    yield "Ways an attacker could take, the most likely first:"
    for row in rows[:_MAX_PATHS]:
        steps = " > ".join(s.address or s.name for s in row.steps)
        yield f"  {row.severity:<{_WIDTH}}  {steps}"
    if len(rows) > _MAX_PATHS:
        yield f"  and {count_word(len(rows) - _MAX_PATHS, 'more')}"


def _findings(rows: Sequence[MapFinding]) -> Iterator[str]:
    yield ""
    rows = [r for r in rows if r.verdict != "refuted"]
    own = [r for r in rows if r.address is not None]
    if not own:
        yield "Findings on this code's resources: none"
    else:
        yield "Findings on this code's resources:"
        for row in own[:_MAX_FINDINGS]:
            yield f"  {row.severity:<{_WIDTH}}  {row.address}: {row.title}"
        if len(own) > _MAX_FINDINGS:
            yield f"  and {len(own) - _MAX_FINDINGS} more"
    if len(rows) > len(own):
        yield f"  {count_word(len(rows) - len(own), 'finding')} on other resources of the account"


def _refuted(found: SecurityMap) -> Iterator[str]:
    """List what the other tool said and the facts do not bear out, with the reason."""
    rows = [r for r in found.findings if r.verdict == "refuted"]
    if not rows:
        return
    yield ""
    yield f"Said by {found.tool}, but not so:"
    for row in rows[:_MAX_FINDINGS]:
        where = f"{row.address}: " if row.address else ""
        yield f"  {where}{row.title}. But {row.why}."
    if len(rows) > _MAX_FINDINGS:
        yield f"  and {len(rows) - _MAX_FINDINGS} more"


def _unsure(found: SecurityMap) -> Iterator[str]:
    rows = [r for r in found.resources if r.state == "unsure"]
    if not rows:
        return
    yield ""
    yield "Not matched to anything that runs:"
    for row in rows:
        yield f"  {row.address}: {row.why}"


def _gaps(found: SecurityMap) -> Iterator[str]:
    if found.gaps:
        yield ""
        yield "Not looked at:"
        yield from (f"  {gap}" for gap in found.gaps)
