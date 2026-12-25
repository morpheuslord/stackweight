"""What differs between two versions, or between a version and the working folder."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from stackweight.history.model import Change
from stackweight.repo.errors import RefNotFound
from stackweight.repo.graph import line
from stackweight.repo.pricing import LocalPricer, Side
from stackweight.repo.remote import Remote
from stackweight.repo.store import Commit
from stackweight.repo.work import Session

__all__ = ["Compared", "compare", "compare_sides", "load_versions"]


class Compared(NamedTuple):
    """A comparison, and whether there is money in it."""

    change: Change
    priced: bool


def compare_sides(before: Side, after: Side, snapshots: Sequence[Path]) -> Compared:
    """Compare two systems on this machine."""
    return Compared(LocalPricer(snapshots).change(before, after), bool(snapshots))


def compare(
    session: Session,
    before: Commit,
    after: Commit,
    *,
    snapshots: Sequence[Path],
    remote: Remote | None,
) -> Compared:
    """Compare two versions: with price files here, or else by the server when it has both."""
    notes = session.refs.notes
    one, two = (n.scan_id if (n := notes.get(c.id)) is not None else None for c in (before, after))
    if not snapshots and remote is not None and one is not None and two is not None:
        return Compared(remote.change(one, two), True)
    return compare_sides(session.side(before), session.side(after), snapshots)


def load_versions(session: Session) -> list[tuple[str, Commit]]:
    """Return each version of the load definition with the scan that brought it, the oldest first.

    The first is ``load@1``. A definition that comes back later is the version it was before.
    """
    tip = session.refs.tip
    found: dict[str, Commit] = {}
    for commit in reversed(list(line(session.store, tip)) if tip is not None else []):
        if commit.load is not None:
            found.setdefault(commit.load, commit)
    return list(found.items())


def load_version(session: Session, text: str) -> tuple[str, Commit]:
    """Return the load definition ``load@3`` means, and the scan that brought it.

    Raises:
        RefNotFound: There is no such version.
    """
    versions = load_versions(session)
    number = text.removeprefix("load@")
    if not number.isdigit() or not 1 <= int(number) <= len(versions):
        known = f"load@1 to load@{len(versions)}" if versions else "none yet"
        msg = f"there is no {text} on {session.refs.head} (there is: {known})"
        raise RefNotFound(msg)
    return versions[int(number) - 1]
