"""Between the history here and the server's: sending what waits, and getting what others sent.

A version is recorded here first and then sent, so nothing is lost when the server cannot be
reached. Each step is saved before the next begins. Sending the same version twice, after an
answer got lost, makes one scan: the server knows it by its content.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from stackweight.history.merge import LOAD, MergeSide, merge_systems
from stackweight.repo.errors import Conflicted, RepoError
from stackweight.repo.graph import ancestors, line, title
from stackweight.repo.pricing import Side
from stackweight.repo.project import DeploymentEntry, Repository
from stackweight.repo.remote import Offline, Refused, Remote, RemoteBranch, RemoteScan
from stackweight.repo.store import Commit, Note, Refs, Sending, Store
from stackweight.repo.work import record, side_of

__all__ = [
    "DEPTH",
    "Fetched",
    "Pulled",
    "bring_load",
    "fetch",
    "moved",
    "own_line",
    "pull",
    "send_waiting",
    "take_settings",
]

DEPTH: Final = 100
"""Scans a first fetch brings; older ones stay on the server."""

type Choice = Literal["ours", "theirs"]


@dataclass(slots=True)
class Fetched:
    """What a fetch brought.

    Attributes:
        scans: The new versions, the oldest first.
        branches: The branches that moved or are new.
        deleted: Branches the server no longer has.
        left: Older scans that were not fetched.
    """

    scans: list[str] = field(default_factory=list)
    branches: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    left: int = 0


@dataclass(slots=True)
class Pulled:
    """What a pull did to the branch.

    Attributes:
        fetched: What was fetched for it.
        before: The newest version before.
        after: The newest version now.
        moved: Versions made here that now follow what others sent.
        load: What became of the load file: ``updated``, ``kept`` (it was edited here), or None.
    """

    fetched: Fetched
    before: str | None
    after: str | None
    moved: list[str] = field(default_factory=list)
    load: Literal["updated", "kept"] | None = None


def _noted(note: Note, scan: RemoteScan) -> Note:
    """Fill in what the server says about a version."""
    note.number = scan.number
    note.scan_id = scan.id
    note.short_id = scan.short_id or note.short_id
    note.total_usd = scan.total_usd if scan.total_usd is not None else note.total_usd
    note.holds_users = scan.holds_users if scan.holds_users is not None else note.holds_users
    note.web_url = scan.web_url or note.web_url
    return note


# -- getting -----------------------------------------------------------------------------------


def moved(refs: Refs, branches: list[RemoteBranch], name: str) -> RemoteBranch | None:
    """Return the server's branch when it has a scan this machine has not seen, else None."""
    found = next((b for b in branches if b.name == name), None)
    if found is None or found.head is None:
        return None
    seen = refs.server.get(name)
    note = refs.notes.get(seen) if seen is not None else None
    return None if note is not None and note.scan_id == found.head.id else found


def fetch(
    store: Store,
    refs: Refs,
    remote: Remote,
    *,
    depth: int = DEPTH,
    progress: Callable[[int, int], None] | None = None,
) -> Fetched:
    """Get the server's scans, branches and tags. Nothing on a branch here changes.

    ``refs`` is changed and has to be saved by the caller.
    """
    out = Fetched()
    known = {n.scan_id: c for c, n in refs.notes.items() if n.scan_id is not None}
    branches = remote.branches()
    listed = remote.scans()
    by_id = {s.id: s for s in listed}
    wanted = _wanted(branches, by_id, known)
    new = sorted((s for s in listed if s.id in wanted), key=lambda s: s.number)
    if len(new) > depth:
        heads = {b.head.id for b in branches if b.head is not None}
        cut = {s.id for s in new[: len(new) - depth]} - heads
        out.left = len(cut)
        new = [s for s in new if s.id not in cut]
    for done, scan in enumerate(new):
        if progress is not None:
            progress(done, len(new))
        content = remote.content(scan.id)
        commit = record(
            store,
            Side(content.stack, content.load_yaml),
            parents=[known[p] for p in scan.parents if p in known],
            message=scan.message or scan.display_name or f"Scan #{scan.number}",
            author=scan.author.name if scan.author is not None else "somebody",
            at=scan.created_at.isoformat(timespec="microseconds"),
        )
        known[scan.id] = commit.id
        out.scans.append(commit.id)
    for scan in listed:
        if scan.id in known:
            _noted(refs.note(known[scan.id]), scan)
    _branches(refs, branches, known, out)
    _tags(refs, remote, known)
    return out


def _wanted(
    branches: list[RemoteBranch], by_id: Mapping[str, RemoteScan], known: Mapping[str, str]
) -> set[str]:
    """Return the scans some branch leads to that are not here and could be read."""
    out: set[str] = set()
    waiting = [b.head.id for b in branches if b.head is not None]
    while waiting:
        scan = by_id.get(waiting.pop())
        if scan is None or scan.id in known or scan.id in out or scan.short_id is None:
            continue
        out.add(scan.id)
        waiting.extend(scan.parents)
    return out


def _branches(
    refs: Refs, branches: list[RemoteBranch], known: Mapping[str, str], out: Fetched
) -> None:
    there: dict[str, str] = {}
    for branch in branches:
        if branch.head is not None and branch.head.id in known:
            there[branch.name] = known[branch.head.id]
        if branch.from_scan_id in known and branch.from_scan_id is not None:
            refs.started.setdefault(branch.name, known[branch.from_scan_id])
        if branch.merged_into in known and branch.merged_into is not None:
            refs.merged[branch.name] = known[branch.merged_into]
        elif branch.state == "open":
            refs.merged.pop(branch.name, None)
    out.branches = [n for n, c in there.items() if refs.server.get(n) != c]
    out.deleted = [n for n in refs.server if n not in {b.name for b in branches}]
    refs.server = there


def _tags(refs: Refs, remote: Remote, known: Mapping[str, str]) -> None:
    refs.tags.update({t.name: known[t.scan_id] for t in remote.tags() if t.scan_id in known})


def take_settings(repo: Repository, remote: Remote) -> bool:
    """Write what the project decided on the server about its deployments into the files here.

    Returns whether anything changed. A project that decided nothing there changes nothing.
    """
    found = remote.deployments()
    if found.version == 0:
        return False
    settings = found.settings
    project = repo.project()
    entries = {d.name: d for d in project.deployments}
    for d in found.deployments:
        entries.setdefault(d.name, DeploymentEntry(d.name, d.root, d.framework))
    for name, entry in entries.items():
        entry.role = settings.roles.get(name, "live")
        entry.copy_of = settings.copy_of.get(name) if entry.role == "copy" else None
        entry.cluster = settings.clusters.get(name)
    order = {name: i for i, name in enumerate(settings.order)}
    listed = sorted(entries.values(), key=lambda e: order.get(e.name, len(order)))
    changed = listed != repo.project().deployments
    if changed:
        project.deployments = listed
        repo.save_project(project)
    if dict(settings.owners) != repo.owners():
        repo.save_owners(settings.owners)
        changed = True
    return changed


# -- pulling -----------------------------------------------------------------------------------


def pull(repo: Repository, refs: Refs, fetched: Fetched, choices: Mapping[str, Choice]) -> Pulled:
    """Bring the branch up to what the server has. What was recorded here goes on top of it.

    ``refs`` is changed and has to be saved by the caller.

    Raises:
        Conflicted: Somebody else and a version made here changed the same deployment, and
            ``choices`` does not say which one counts.
        RepoError: The server has no such branch.
    """
    store = repo.store
    name = refs.head
    ours, theirs = refs.branches.get(name), refs.server.get(name)
    if theirs is None:
        if name in refs.branches and any(s.branch == name for s in refs.sending):
            return Pulled(fetched, ours, ours)
        msg = f"the server has nothing on {name} yet"
        raise RepoError(msg, hint="stackweight push sends the first scan.")
    before = store.commit(ours) if ours is not None else None
    mine = [s for s in refs.sending if s.branch == name]
    if ours is None or not mine:
        refs.branches[name] = theirs
        out = Pulled(fetched, ours, theirs)
    elif theirs in ancestors(store, ours):
        return Pulled(fetched, ours, ours)
    else:
        out = Pulled(fetched, ours, ours)
        tip = theirs
        for sending in mine:
            tip = _on_top(store, refs, store.commit(sending.id), tip, choices)
            sending.id = tip
            sending.kind, sending.of, sending.from_branch = "push", None, None
            out.moved.append(tip)
        refs.branches[name] = out.after = tip
    after = store.commit(out.after) if out.after is not None else None
    out.load = bring_load(repo, before, after)
    return out


def _on_top(
    store: Store, refs: Refs, commit: Commit, tip: str, choices: Mapping[str, Choice]
) -> str:
    """Record a version again as if it had been made after ``tip``."""
    base = side_of(store, store.commit(commit.parents[0])) if commit.parents else None
    ours, theirs = side_of(store, store.commit(tip)), side_of(store, commit)
    # Seen from the server's branch, what was made here is the other side; people think of
    # their own work as "ours".
    flipped: dict[str, Choice] = {
        name: "theirs" if side == "ours" else "ours" for name, side in choices.items()
    }
    result = merge_systems(
        MergeSide(base.stack, base.load_yaml) if base is not None else None,
        MergeSide(ours.stack, ours.load_yaml),
        MergeSide(theirs.stack, theirs.load_yaml),
        flipped,
    )
    if result.stack is None:
        names = [c.name for c in result.conflicts]
        what = " and ".join("the load" if n == LOAD else n for n in names)
        msg = f"{title(refs, tip)} and your scan {commit.message!r} both changed {what}"
        raise Conflicted(
            msg,
            hint="Say which counts: stackweight pull --ours keeps yours, --theirs the server's.",
        )
    made = record(
        store,
        Side(result.stack, result.load_yaml),
        parents=[tip],
        message=commit.message,
        author=commit.author,
        at=commit.at,
    )
    old = refs.notes.pop(commit.id, None)
    if old is not None:
        refs.notes[made.id] = Note(unpriced=old.unpriced)
    return made.id


def bring_load(
    repo: Repository, before: Commit | None, after: Commit | None
) -> Literal["updated", "kept"] | None:
    """Bring the load file up to date, unless it was edited here since the version before."""
    if after is None or after.load is None or (before is not None and before.load == after.load):
        return None
    store = repo.store
    text = store.get(after.load).decode("utf-8")
    have = repo.load_yaml()
    if have == text:
        return None
    was = store.get(before.load).decode("utf-8") if before is not None and before.load else None
    if have is not None and have != was:
        return "kept"
    repo.save_load(text)
    return "updated"


# -- sending -----------------------------------------------------------------------------------


def send_waiting(
    store: Store,
    refs: Refs,
    remote: Remote,
    *,
    done: Callable[[Sending, RemoteScan], None] | None = None,
) -> list[RemoteScan]:
    """Send what the server does not have, in the order it was made.

    ``refs`` is saved after each one, so a break in between loses nothing and repeats nothing.

    Raises:
        Offline: The server cannot be reached; what was not sent still waits.
        Refused: The server said no; what was not sent still waits.
    """
    out = []
    while refs.sending:
        sending = refs.sending[0]
        scan = _send(store, refs, remote, sending)
        _noted(refs.note(sending.id), scan)
        refs.server[sending.branch] = sending.id
        refs.sending.pop(0)
        store.save(refs)
        out.append(scan)
        if done is not None:
            done(sending, scan)
    return out


def _there(refs: Refs, commit: str | None) -> str | None:
    """Return the server's id of a version."""
    note = refs.notes.get(commit) if commit is not None else None
    return note.scan_id if note is not None else None


def _send(store: Store, refs: Refs, remote: Remote, sending: Sending) -> RemoteScan:
    commit = store.commit(sending.id)
    parent = _there(refs, commit.parents[0] if commit.parents else None)
    if not sending.new_history and sending.branch not in refs.server and parent is not None:
        _branch_there(remote, sending.branch, parent)
    if sending.kind == "merge" and sending.from_branch is not None:
        there = refs.server.get(sending.from_branch)
        if there is not None and there == sending.of:
            return remote.merge(
                sending.from_branch, sending.branch, commit.message, sending.choices
            )
    if sending.kind == "restore" and (of := _there(refs, sending.of)) is not None:
        return remote.restore(of, sending.branch, commit.message)
    side = side_of(store, commit)
    return remote.push(
        side,
        branch=sending.branch,
        parent=None if sending.new_history else parent,
        new_history=sending.new_history or None,
        message=commit.message[:500],
        files=_files(store, sending),
    )


def _files(store: Store, sending: Sending) -> dict[str, str] | None:
    """Return the code that goes along, when it was asked for."""
    if sending.files is None:
        return None
    found = json.loads(store.get(sending.files))
    return {str(k): str(v) for k, v in found.items()}


def _branch_there(remote: Remote, name: str, start: str) -> None:
    """Start a branch on the server; one that is there already is fine."""
    try:
        remote.new_branch(name, start)
    except Offline:
        raise
    except Refused as exc:
        if exc.code != "branch_exists":
            raise


def own_line(store: Store, refs: Refs, name: str) -> list[Commit]:
    """Return the versions made on a branch since it started, the newest first."""
    tip = refs.branches.get(name) or refs.server.get(name)
    if tip is None:
        return []
    start = refs.started.get(name)
    out = []
    for commit in line(store, tip):
        if commit.id == start:
            break
        out.append(commit)
    return out
