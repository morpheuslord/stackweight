"""Recording one version and sending it: the whole system or nothing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from stackweight.hiding.files import holds_secret
from stackweight.repo.errors import BadProject, RepoError
from stackweight.repo.graph import check_name, line
from stackweight.repo.look import Look
from stackweight.repo.pricing import LocalPricer, Side, compiled
from stackweight.repo.project import DeploymentEntry
from stackweight.repo.remote import Offline, Refused, Remote, RemoteScan
from stackweight.repo.store import MAIN, Commit, Kind, Refs, Sending, Store, canonical
from stackweight.repo.sync import moved, send_waiting
from stackweight.repo.work import Session, author_name, index_path, record

__all__ = [
    "Behind",
    "Code",
    "Saved",
    "Wanted",
    "add",
    "check_code",
    "check_latest",
    "everything",
    "first_branch",
    "price_saved",
    "remember",
    "save",
    "save_look",
    "waiting_on",
]

_MOST_CODE = 20 * 1024 * 1024


class Behind(RepoError):
    """Somebody else pushed in the meantime."""


@dataclass(frozen=True, slots=True)
class Wanted:
    """How a version is to be recorded.

    Attributes:
        message: What changed.
        branch: The branch it goes on.
        new_history: Start a history of its own on that branch.
        kind: How it was made.
        of: The version it was made from, for a merge or a restore.
        from_branch: The branch that was merged.
        choices: The sides taken in a merge.
        second_parent: The other parent of a merge.
        files: Code to send along, by path.
    """

    message: str
    branch: str
    new_history: bool = False
    kind: Kind = "push"
    of: str | None = None
    from_branch: str | None = None
    choices: Mapping[str, str] = field(default_factory=dict)
    second_parent: str | None = None
    files: Mapping[str, str] | None = None


@dataclass(slots=True)
class Saved:
    """What was recorded.

    Attributes:
        commit: The version.
        sent: The scan it is on the server; ``None`` when it waits here.
        waiting: Why it was not sent: no server, or it cannot be reached.
        others: Earlier versions that went with it.
    """

    commit: Commit
    sent: RemoteScan | None = None
    waiting: str | None = None
    others: list[RemoteScan] = field(default_factory=list)


def check_latest(session: Session, remote: Remote) -> None:
    """Refuse early when the server's branch has something this machine has not seen.

    Raises:
        Behind: It has.
    """
    ahead = moved(session.refs, remote.branches(), session.refs.head)
    if ahead is not None and ahead.head is not None:
        by = f" by {ahead.head.author.name}" if ahead.head.author is not None else ""
        msg = f"{ahead.name} has a newer scan, #{ahead.head.number}{by}. Nothing was saved"
        raise Behind(msg, hint="Get it first with stackweight pull, then push again.")


@dataclass(frozen=True, slots=True)
class Code:
    """The code that goes along with a push.

    Attributes:
        files: The text of each file, by path.
        left_out: Files that stay here, because a password or key is written in them.
    """

    files: dict[str, str]
    left_out: list[str]


def check_code(look: Look) -> Code:
    """Return the project's code files as text, to send along with a push.

    Raises:
        RepoError: They are too large.
    """
    out: dict[str, str] = {}
    left_out: list[str] = []
    size = 0
    root = look.session.repo.root
    for name in look.files:
        path = Path(root, name)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if name.startswith("../") or name.startswith(".stackweight/") or _private(name):
            continue
        if holds_secret(name, text):
            left_out.append(name)
            continue
        size += len(text)
        out[name] = text
    if size > _MOST_CODE:
        msg = f"the code is {size // 1024 // 1024} MB, too much to send along"
        raise RepoError(msg, hint="Push without --with-code; the results are all it needs.")
    return Code(out, left_out)


def _private(name: str) -> bool:
    """Whether a file usually holds values that nobody else should read."""
    return name.endswith((".tfvars", ".tfvars.json", ".tfstate", ".env")) or "vault" in name.lower()


def add(session: Session, side: Side, wanted: Wanted) -> Commit:
    """Record a version on a branch here, to be sent later. The caller holds the lock."""
    store, refs = session.store, session.refs
    compiled(side.load_yaml)
    tip = None if wanted.new_history else refs.branches.get(wanted.branch)
    parents = [p for p in (tip, wanted.second_parent) if p is not None]
    commit = record(
        store,
        side,
        parents=parents,
        message=wanted.message,
        author=author_name(session.project),
    )
    refs.branches[wanted.branch] = commit.id
    refs.head = wanted.branch
    if session.project.server is not None and session.project.project_id is not None:
        files = store.put(canonical(dict(wanted.files))) if wanted.files is not None else None
        refs.sending.append(
            Sending(
                id=commit.id,
                branch=wanted.branch,
                kind=wanted.kind,
                of=wanted.of,
                from_branch=wanted.from_branch,
                choices=dict(wanted.choices),
                new_history=wanted.new_history,
                files=files,
            )
        )
    else:
        refs.note(commit.id).number = refs.next_number()
    return commit


def save(session: Session, side: Side, wanted: Wanted, remote: Remote | None) -> Saved:
    """Record a version and send it with everything that waits.

    When the server refuses it, what was recorded is taken back, so here and there stay alike.

    Raises:
        Behind: Somebody else pushed first.
        Refused: The server does not take it.
        BadProject: The load definition or the branch's name is not valid.
    """
    store = session.store
    with store.changing() as refs:
        session.refs = refs
        before = refs.head, refs.branches.get(wanted.branch), wanted.branch in refs.branches
        if wanted.new_history and (wanted.branch in refs.branches or wanted.branch in refs.server):
            msg = f"there is a branch {wanted.branch} already"
            raise BadProject(msg, hint="Name another one with --branch.")
        check_name(wanted.branch)
        commit = add(session, side, wanted)
        out = Saved(commit)
        if session.project.server is None or session.project.project_id is None:
            out.waiting = "alone"
            return out
        store.save(refs)
        if remote is None:
            out.waiting = "later"
            return out
        try:
            sent = send_waiting(store, refs, remote)
        except Offline:
            out.waiting = "offline"
            return out
        except Refused as exc:
            _take_back(refs, commit, wanted, before)
            store.save(refs)
            if exc.code == "not_latest":
                number = exc.problem.get("head_number")
                msg = f"{wanted.branch} has a newer scan, #{number}. Nothing was saved"
                hint = "Get it first with stackweight pull, then push again."
                raise Behind(msg, hint=hint) from None
            raise
        out.sent, out.others = sent[-1], sent[:-1]
        return out


def _take_back(
    refs: Refs, commit: Commit, wanted: Wanted, before: tuple[str, str | None, bool]
) -> None:
    """Forget a version that was just recorded."""
    head, tip, known = before
    refs.sending = [s for s in refs.sending if s.id != commit.id]
    refs.notes.pop(commit.id, None)
    refs.head = head
    if known:
        refs.branches[wanted.branch] = tip
    else:
        refs.branches.pop(wanted.branch, None)


def save_look(look: Look, wanted: Wanted, remote: Remote | None) -> Saved:
    """Record what a look found, and remember the files and deployments it was read from."""
    session = look.session
    out = save(session, look.side, wanted, remote)
    if look.after is not None and look.priced:
        with session.store.changing() as refs:
            note = refs.note(out.commit.id)
            note.total_usd = str(look.after.total_usd)
            note.holds_users = look.after.holds_users
            note.unpriced = list(look.after.unpriced)
            session.refs = refs
    look.index.remember(out.commit.id, look.files)
    look.index.switched = []
    look.index.write(index_path(session.repo))
    _write_deployments(look)
    return out


def price_saved(
    session: Session, commit: Commit, snapshots: Sequence[Path], remote: Remote | None
) -> None:
    """Note what a version that no scan looked at costs, from price files here or the server.

    It is recorded already, so a server that can't answer now is no reason to fail; the next
    pull brings the figures.
    """
    side = session.side(commit)
    if snapshots:
        found = LocalPricer(snapshots).figures(side)
    elif remote is not None:
        try:
            found = remote.preview(side, session.refs.head, None).after
        except Refused:
            return
    else:
        return
    with session.store.changing() as refs:
        note = refs.note(commit.id)
        note.total_usd = str(found.total_usd)
        note.holds_users = found.holds_users
        note.unpriced = list(found.unpriced)
        session.refs = refs


def _write_deployments(look: Look) -> None:
    """Keep the names and roots in the ``project`` file, so every machine uses the same ones."""
    session = look.session
    project = session.repo.project()  # as it is on disk, without what the environment adds
    before = [replace(e) for e in project.deployments]
    entries = []
    for d in look.stack.deployments:
        entry = project.entry(d.name) or DeploymentEntry(d.name, d.root)
        entry.root, entry.framework = d.root, d.framework
        entries.append(entry)
    if entries != before:
        project.deployments = entries
        session.repo.save_project(project)


def first_branch(refs: Refs) -> str:
    """Return the name of the branch a history starts with."""
    return MAIN if MAIN in refs.branches else next(iter(refs.branches), MAIN)


def everything(store: Store, refs: Refs) -> list[Sending]:
    """Return every version here, as it goes to a server that has none: in the order made.

    Each goes on the branch it was made on. The first branch comes first, then those that others
    started from, so a branch gets only what is its own. A merge goes as the version it made.
    """
    first = first_branch(refs)
    lines = {name: list(line(store, tip)) for name, tip in refs.branches.items() if tip is not None}
    found: dict[str, tuple[Commit, Sending]] = {}
    for name in sorted(lines, key=lambda n: (n != first, len(lines[n]), n)):
        for commit in lines[name]:
            alone = not commit.parents and name != MAIN
            goes = Sending(commit.id, name, new_history=alone)
            found.setdefault(commit.id, (commit, goes))

    def when(entry: tuple[Commit, Sending]) -> tuple[bool, int, str]:
        note = refs.notes.get(entry[0].id)
        number = note.number if note is not None else None
        return number is None, number or 0, entry[0].at

    return [sending for _, sending in sorted(found.values(), key=when)]


def waiting_on(store: Store, refs: Refs) -> list[Commit]:
    """Return what the server does not have yet, in order."""
    return [store.commit(s.id) for s in refs.sending]


def remember(look: Look, commit: str | None) -> None:
    """Save what the files look like after a scan."""
    if commit is not None:
        look.index.remember(commit, look.files)
    look.index.write(index_path(look.session.repo))
