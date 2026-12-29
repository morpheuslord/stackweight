"""Tell when two scanners say the same thing about the same resource.

Each scanner has its own words and its own codes. Said twice, one fault counts twice and stands in
the list twice. Two findings are the same when they are about one resource and one of the topics
here, come from different scanners, and neither scanner has more to say on that topic there. In
doubt both stay: a finding too many costs a look, a hidden one can cost more.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.security.model import LiveFinding

__all__ = ["merged", "topic"]

_TOPICS: Final = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("the metadata service", r"\bimds|instance metadata|metadata service"),
        ("flow logs", r"flow ?log"),
        ("audit logs", r"audit(ing)? ?log|\bauditing\b"),
        ("access logs", r"(server |s3 |bucket )?access ?logg?(s|ing)\b"),
        ("deleting with MFA", r"mfa ?delete"),
        ("MFA", r"\bmfa\b|multi-?factor"),
        (
            "encryption on the way",
            r"in transit|secure ?transport|https[ -]only|enforces? (https|ssl)",
        ),
        ("encryption with an own key", r"\bcmk\b|customer[ -]managed"),
        ("encryption at rest", r"at rest|(storage|volume|disk|default|server.side) encrypt|sse\b"),
        ("versions", r"versioning"),
        ("rotation", r"rotat(e|ed|ion)\b"),
        ("deletion protection", r"deletion protection"),
        ("backups", r"\bbackups?\b"),
        ("small upgrades", r"minor version"),
        ("the public access block", r"block public access|public access block"),
    )
)
_FIRST: Final = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def topic(finding: LiveFinding) -> str | None:
    """Return what a finding is about, when it is one of the topics that scanners share."""
    return next((name for name, words in _TOPICS if words.search(finding.title)), None)


def merged(findings: Iterable[LiveFinding]) -> list[LiveFinding]:
    """Return the findings, with what several scanners say once. It then names all of them."""
    kept = list(findings)
    alike: dict[tuple[str, str], list[int]] = {}
    for n, finding in enumerate(kept):
        about = topic(finding)
        if about is not None and finding.resource is not None:
            alike.setdefault((finding.resource, about), []).append(n)
    gone: set[int] = set()
    for places in alike.values():
        tools = [kept[n].tool for n in places]
        if len(places) == 1 or len(set(tools)) != len(tools):
            continue
        first = min(places, key=lambda n: _rank(kept[n]))
        others = sorted(kept[n].tool for n in places if n != first)
        names = [kept[first].tool, *others]
        words = f"{', '.join(names[:-1])} and {names[-1]}"[:512]
        kept[first] = kept[first].model_copy(update={"tool": words})
        gone.update(n for n in places if n != first)
    return [f for n, f in enumerate(kept) if n not in gone]


def _rank(finding: LiveFinding) -> tuple[int, str, str]:
    order: Mapping[str, int] = _FIRST
    return order.get(finding.severity, 9), finding.tool, finding.code or ""
