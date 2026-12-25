"""Walking the parent links of a project's scans."""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Mapping, Sequence

type Links = Mapping[uuid.UUID, Sequence[uuid.UUID]]
"""The parents of each scan, in order. A scan without parents may be left out."""


def ancestors(links: Links, head: uuid.UUID | None) -> set[uuid.UUID]:
    """Return ``head`` and every scan it follows, directly or not."""
    if head is None:
        return set()
    seen = {head}
    waiting = deque([head])
    while waiting:
        for parent in links.get(waiting.popleft(), ()):
            if parent not in seen:
                seen.add(parent)
                waiting.append(parent)
    return seen


def first_line(links: Links, head: uuid.UUID | None) -> list[uuid.UUID]:
    """Return the scans a branch went through, the newest first: first parents only."""
    out: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    while head is not None and head not in seen:
        out.append(head)
        seen.add(head)
        parents = links.get(head, ())
        head = parents[0] if parents else None
    return out


def merge_base(links: Links, ours: uuid.UUID, theirs: uuid.UUID) -> uuid.UUID | None:
    """Return the newest scan both sides have, or ``None`` when they share nothing.

    It is the first scan both hold that a walk back from ``theirs`` reaches and that no other
    shared scan follows, so a branch that was merged before parts from its last merge.
    """
    shared = ancestors(links, ours) & ancestors(links, theirs)
    if not shared:
        return None
    older: set[uuid.UUID] = set()
    for scan in shared:
        for parent in links.get(scan, ()):
            older.add(parent)
    # What another shared scan follows is not the newest one.
    best = shared - older
    waiting, seen = deque([theirs]), {theirs}
    while waiting:
        scan = waiting.popleft()
        if scan in best:
            return scan
        for parent in links.get(scan, ()):
            if parent not in seen:
                seen.add(parent)
                waiting.append(parent)
    return None  # pragma: no cover - the best shared scan is always reachable from both
