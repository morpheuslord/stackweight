"""Say in a finding that values which are not in use would let the group grow."""

from __future__ import annotations

from collections.abc import Sequence

from stackweight.environments.words import adds_instances
from stackweight.models.parsed_stack import Environment
from stackweight.timeline.findings import NOTHING_ADDS
from stackweight.timeline.result import Finding, Timeline

__all__ = ["with_unused_values"]


def _told(finding: Finding, environments: Sequence[Environment]) -> Finding:
    stuck = NOTHING_ADDS in finding.message or "maximum of" in finding.message
    if finding.address is None or not stuck:
        return finding
    more = adds_instances(environments, finding.address)
    if more is None:
        return finding
    return finding.model_copy(update={"message": f"{finding.message} {more}."})


def with_unused_values(timeline: Timeline, environments: Sequence[Environment]) -> Timeline:
    """Return the timeline with the values that would add instances named where they are missed."""
    if not any(e.sets for e in environments):
        return timeline
    findings = [_told(f, environments) for f in timeline.findings]
    longer = {
        f.message: g.message for f, g in zip(timeline.findings, findings, strict=True) if f != g
    }
    first = timeline.summary.first_problem
    summary = timeline.summary.model_copy(update={"first_problem": longer.get(first or "", first)})
    return timeline.model_copy(update={"findings": findings, "summary": summary})
