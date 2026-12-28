"""The security map as text for a terminal."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Final

from stackweight.history.plain import count_word
from stackweight.security.model import (
    SEVERITIES,
    Difference,
    MapFinding,
    MapPath,
    SecurityMap,
)

__all__ = ["render_security", "summary_line"]

_MAX_FINDINGS: Final = 20
_MAX_PATHS: Final = 5
_WIDTH: Final = max(len(s) for s in SEVERITIES)


def summary_line(found: SecurityMap) -> str:
    """Return the map in one line."""
    counts = found.counts
    return (
        f"{counts.running} of {count_word(counts.in_code, 'resource')} found running, "
        f"{counts.open} open to the internet, {count_word(counts.differences, 'difference')}"
    )


def render_security(found: SecurityMap) -> str:
    """Return the whole map as plain text."""
    lines = [
        f"The running cloud, read by {found.tool} on {found.read_at:%Y-%m-%d %H:%M} UTC",
        f"  {summary_line(found)}",
        *_open(found),
        *_differences(found.differences),
        *_paths(found.paths, looked=found.paths_read),
        *_findings(found.findings),
        *_unsure(found),
        *_gaps(found),
    ]
    return "\n".join(lines) + "\n"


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
