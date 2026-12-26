"""``branch``, ``switch``, ``merge``, ``tag``, ``live``, ``undo`` and ``restore``."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final, Literal

import typer

from stackweight.cli.repo_basics import (
    Folder,
    Json,
    answering,
    fail,
    framework,
    say,
    table,
    users,
)
from stackweight.cli.repo_common import connect, how_to_change, opened, snapshots_of
from stackweight.history.merge import LOAD, MergeSide, merge_systems
from stackweight.history.plain import join, money
from stackweight.repo.errors import EXIT_USAGE, Conflicted, RefNotFound, RepoError
from stackweight.repo.files_index import Index
from stackweight.repo.graph import ancestors, check_name, merge_base, resolve, title
from stackweight.repo.pricing import Side
from stackweight.repo.remote import Refused, Remote
from stackweight.repo.saving import Saved, Wanted, check_latest, first_branch, price_saved, save
from stackweight.repo.store import Commit, Merging, Refs, Store
from stackweight.repo.sync import bring_load
from stackweight.repo.work import Session, index_path, side_of

__all__ = [
    "branch_cmd",
    "live_cmd",
    "merge_cmd",
    "restore_cmd",
    "switch_cmd",
    "tag_cmd",
    "undo_cmd",
]

type Choice = Literal["ours", "theirs"]

_FORBIDDEN: Final = 403


@contextlib.contextmanager
def _changing(session: Session) -> Iterator[Refs]:
    """Change the refs under the lock, and show the session what they became."""
    with session.store.changing() as refs:
        session.refs = refs
        yield refs


def _server_branch(remote: Remote, name: str) -> str | None:
    """Return the server's id of a branch."""
    return next((b.id for b in remote.branches() if b.name == name), None)


def _sent_line(saved: Saved, refs: Refs, branch: str) -> str:
    """Return where a new version is, in the middle of a sentence."""
    name = f"#{saved.sent.number}" if saved.sent is not None else title(refs, saved.commit.id)
    text = f"{name} on {branch}"
    if saved.waiting in ("offline", "later"):
        text += ", to be sent with the next push"
    return text


# -- branch ------------------------------------------------------------------------------------


def _listing(refs: Refs, store: Store) -> list[dict[str, object]]:
    """Return every branch with its newest scan, the present one first."""
    main = refs.branches.get(first_branch(refs)) or refs.server.get(first_branch(refs))
    base = ancestors(store, main) if main is not None else set()
    out: list[dict[str, object]] = []
    names = dict.fromkeys((refs.head, *sorted(refs.branches), *sorted(refs.server)))
    for name in names:
        tip = refs.branches.get(name) or refs.server.get(name)
        note = refs.notes.get(tip) if tip is not None else None
        mine = ancestors(store, tip) if tip is not None else set()
        out.append(
            {
                "name": name,
                "current": name == refs.head,
                "here": name in refs.branches,
                "at": title(refs, tip) if tip is not None else None,
                "message": store.commit(tip).message if tip is not None else None,
                "total_usd": note.total_usd if note is not None else None,
                "holds_users": note.holds_users if note is not None else None,
                "ahead": len(mine - base),
                "behind": len(base - mine),
                "merged_as": title(refs, refs.merged[name]) if name in refs.merged else None,
            }
        )
    return out


def _state(row: Mapping[str, object], main: str) -> str:
    if row["merged_as"]:
        return f"merged as {row['merged_as']}"
    if row["name"] == main or not row["at"]:
        return "" if row["at"] else "no scan yet"
    parts = []
    if row["ahead"]:
        parts.append(f"{row['ahead']} ahead")
    if row["behind"]:
        parts.append(f"{row['behind']} behind")
    text = " and ".join(parts)
    return f"{text} of {main}" if text else f"same as {main}"


def _list_branches(session: Session, as_json: bool) -> None:
    refs = session.refs
    rows = _listing(refs, session.store)
    if as_json:
        typer.echo(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    main = first_branch(refs)
    shown = []
    for row in rows:
        total, held = row["total_usd"], row["holds_users"]
        shown.append(
            (
                ("* " if row["current"] else "  ") + str(row["name"]),
                str(row["at"] or "-"),
                money(Decimal(str(total))) if total is not None else "-",
                f"{users(float(str(held)))} users" if held is not None else "",
                _state(row, main) + ("" if row["here"] else ", on the server only"),
            )
        )
    for line in table(shown, right=frozenset({2})):
        say(line[2:])


def _new_branch(session: Session, name: str, start: str | None) -> None:
    """Start a branch and move to it."""
    store, refs = session.store, session.refs
    check_name(name)
    if name in refs.branches or name in refs.server:
        msg = f"there is a branch {name} already"
        raise RepoError(msg, hint=f"Move to it with stackweight switch {name}.")
    if name in refs.tags:
        raise RepoError(f"there is a tag {name} already")
    commit = store.commit(resolve(refs, store, start or "HEAD"))
    with _changing(session) as changed:
        changed.branches[name] = commit.id
        changed.started[name] = commit.id
        changed.head = name
    index = Index.read(index_path(session.repo))
    text = f"On branch {name}, from scan {title(refs, commit.id)}."
    others = len(commit.parts) - len(index.switched)
    if index.switched and others == 1:
        text += " The other deployment comes along unchanged."
    elif index.switched and others:
        text += f" The other {others} deployments come along unchanged."
    say(text)


def _delete_branch(session: Session, name: str, *, force: bool, offline: bool) -> None:
    refs, store = session.refs, session.store
    if name == refs.head:
        msg = f"you are on {name}"
        raise RepoError(msg, hint="Move to another branch first, with stackweight switch.")
    if name == first_branch(refs):
        raise RepoError(f"{name} can't be deleted: every history has a first branch")
    tip = refs.branches.get(name) or refs.server.get(name)
    if name not in refs.branches and name not in refs.server:
        raise RefNotFound(f"there is no branch {name}")
    if tip is not None and not force:
        others = [c for n, c in refs.branches.items() if n != name and c is not None]
        if not any(tip in ancestors(store, other) for other in others):
            msg = f"{name} has scans that no other branch has"
            raise RepoError(msg, hint="Merge it first, or delete it all the same with -D.")
    if name in refs.server and not offline:
        remote = connect(session.project)
        found = _server_branch(remote, name) if remote is not None else None
        if remote is not None and found is not None:
            remote.delete_branch(found, force=force)
    with _changing(session) as changed:
        changed.branches.pop(name, None)
        changed.server.pop(name, None)
        changed.started.pop(name, None)
        changed.merged.pop(name, None)
        changed.sending = [s for s in changed.sending if s.branch != name]
    at = f" It was at {title(refs, tip)}." if tip is not None else ""
    say(f"Deleted the branch {name}.{at}")


def _rename_branch(session: Session, old: str, new: str) -> None:
    refs = session.refs
    check_name(new)
    if old not in refs.branches and old not in refs.server:
        raise RefNotFound(f"there is no branch {old}")
    if new in refs.branches or new in refs.server or new in refs.tags:
        raise RepoError(f"there is a branch or tag {new} already")
    if old in refs.server:
        remote = connect(session.project)
        found = _server_branch(remote, old) if remote is not None else None
        if remote is not None and found is not None:
            remote.rename_branch(found, new)
    with _changing(session) as changed:
        _renamed(changed.branches, old, new)
        for names in (changed.server, changed.started, changed.merged):
            _renamed(names, old, new)
        for sending in changed.sending:
            sending.branch = new if sending.branch == old else sending.branch
            sending.from_branch = new if sending.from_branch == old else sending.from_branch
        changed.head = new if changed.head == old else changed.head
    say(f"{old} is called {new} now.")


def _renamed[T](names: dict[str, T], old: str, new: str) -> None:
    if old in names:
        names[new] = names.pop(old)


def branch_cmd(
    name: Annotated[
        str | None,
        typer.Argument(help="Start this branch and move to it.", show_default=False),
    ] = None,
    start: Annotated[
        str | None,
        typer.Argument(help="The scan it starts from; the newest when left out."),
    ] = None,
    delete: Annotated[
        str | None, typer.Option("-d", "--delete", help="Delete this branch.", metavar="NAME")
    ] = None,
    force: Annotated[
        str | None,
        typer.Option(
            "-D", help="Delete this branch although no other has its scans.", metavar="NAME"
        ),
    ] = None,
    rename: Annotated[
        str | None,
        typer.Option(
            "-m", "--move", help="Rename the present branch, or NAME, to this.", metavar="NEW"
        ),
    ] = None,
    as_json: Json = False,
    folder: Folder = Path(),
) -> None:
    """List the branches, or start one and move to it."""
    with answering():
        session = opened(folder)
        if delete is not None or force is not None:
            _delete_branch(session, str(delete or force), force=force is not None, offline=False)
        elif rename is not None:
            _rename_branch(session, name or session.refs.head, rename)
        elif name is not None:
            _new_branch(session, name, start)
        else:
            _list_branches(session, as_json)


def switch_cmd(
    name: Annotated[str, typer.Argument(help="The branch to move to.")],
    create: Annotated[
        bool, typer.Option("-c", "--create", help="Start it first, from the newest scan here.")
    ] = False,
    start: Annotated[
        str | None,
        typer.Argument(help="With -c, the scan it starts from.", show_default=False),
    ] = None,
    folder: Folder = Path(),
) -> None:
    """Move to another branch. Your code is left as it is."""
    with answering():
        session = opened(folder)
        if create:
            _new_branch(session, name, start)
            return
        refs = session.refs
        if name == refs.head:
            say(f"Already on {name}.")
            return
        if name not in refs.branches and name not in refs.server:
            msg = f"there is no branch {name}"
            hint = f"Start it with stackweight switch -c {name}, or get new ones with "
            raise RefNotFound(msg, hint=f"{hint}stackweight fetch.")
        with _changing(session) as changed:
            if name not in changed.branches:
                changed.branches[name] = changed.server[name]
            changed.head = name
        tip = session.refs.tip
        at = f", at {title(session.refs, tip)}" if tip is not None else ", with no scan yet"
        say(f"On branch {name}{at}. Your code is left as it is.")


# -- merge -------------------------------------------------------------------------------------


def _taken(ours: Commit, theirs: Commit, taken: Mapping[str, str], load: bool) -> str:
    """Return what a merge takes from the other side, in words."""
    names = [n for n, side in taken.items() if side == "theirs" and n != LOAD]
    brought = [n for n in names if theirs.part(n) is not None]
    gone = [n for n in names if theirs.part(n) is None]
    parts = [*brought, *(["the load"] if load else [])]
    text = f"takes {join(parts)}" if parts else ""
    if gone:
        text += f"{' and ' if text else ''}drops {join(gone)}"
    kept = []
    for name in brought:
        old, new = ours.part(name), theirs.part(name)
        if old is not None and new is not None and old.framework != new.framework:
            whose = "Its" if len(brought) == 1 else f"{name}'s"
            kept.append(f"{whose} {framework(old.framework)} history stays.")
    return " ".join([f"{text or 'changes nothing but'} from {{branch}}.", *kept])


def _choices(ours: Sequence[str], theirs: Sequence[str], names: Sequence[str]) -> dict[str, str]:
    """Return the side for each name; ``all`` stands for every one.

    Raises:
        RepoError: A name is on both sides.
    """
    out: dict[str, str] = {}
    for given, side in ((ours, "ours"), (theirs, "theirs")):
        for name in names if "all" in given else given:
            if out.get(name, side) != side:
                msg = f"{name} is given with --ours and with --theirs"
                raise RepoError(msg)
            out[name] = side
    return out


def _merge(session: Session, plan: Merging, remote: Remote | None) -> None:
    """Join a branch into another, or say what stands in the way."""
    store, refs = session.store, session.refs
    into, branch = plan.into, plan.branch
    ours_id = refs.branches.get(into)
    theirs_id = refs.branches.get(branch) or refs.server.get(branch)
    if ours_id is None or theirs_id is None:
        missing = into if ours_id is None else branch
        raise RefNotFound(f"the branch {missing} has no scan yet")
    if theirs_id in ancestors(store, ours_id):
        say(f"{into} has everything {branch} has.")
        return
    base_id = merge_base(store, ours_id, theirs_id)
    ours_side, theirs_side = (side_of(store, store.commit(c)) for c in (ours_id, theirs_id))
    base = side_of(store, store.commit(base_id)) if base_id is not None else None
    chosen: dict[str, Choice] = {
        n: "theirs" if s == "theirs" else "ours" for n, s in plan.choices.items()
    }
    result = merge_systems(
        MergeSide(base.stack, base.load_yaml) if base is not None else None,
        MergeSide(ours_side.stack, ours_side.load_yaml),
        MergeSide(theirs_side.stack, theirs_side.load_yaml),
        chosen,
    )
    if result.stack is None:
        with _changing(session) as changed:
            changed.merging = plan
        lines = [f"  {c.reason}" for c in result.conflicts]
        one = result.conflicts[0].name
        raise Conflicted(
            "both branches changed the same thing, so nothing was saved:\n" + "\n".join(lines),
            hint="Say which side counts for each, then it goes on:\n"
            f"  stackweight merge --continue --ours {one}     keeps {into}'s\n"
            f"  stackweight merge --continue --theirs {one}   takes {branch}'s\n"
            "Or stop with stackweight merge --abort.",
        )
    ours, theirs = store.commit(ours_id), store.commit(theirs_id)
    wanted = Wanted(
        message=plan.message,
        branch=into,
        kind="merge",
        of=theirs_id,
        from_branch=branch,
        choices=plan.choices,
        second_parent=theirs_id,
    )
    before = session.tip
    saved = save(session, Side(result.stack, result.load_yaml), wanted, remote)
    with _changing(session) as changed:
        changed.merging = None
        changed.merged[branch] = saved.commit.id
    price_saved(session, saved.commit, snapshots_of(session), remote)
    load = result.taken.get(LOAD) == "theirs"
    say(f"{into} " + _taken(ours, theirs, result.taken, load).format(branch=branch))
    if saved.waiting in ("offline", "later"):
        say(f"That is {_sent_line(saved, session.refs, into)}.")
    _load_note(bring_load(session.repo, before, saved.commit))


def _load_note(what: str | None) -> None:
    if what == "updated":
        say("The load file is updated too.")
    elif what == "kept":
        say("You changed the load file here, so it is left as it is.")


def merge_cmd(
    branch: Annotated[
        str | None,
        typer.Argument(help="The branch to merge into the present one.", show_default=False),
    ] = None,
    message: Annotated[
        str | None, typer.Option("-m", "--message", help="What to call it.", show_default=False)
    ] = None,
    ours: Annotated[
        list[str] | None,
        typer.Option(
            "--ours",
            help="Where both sides changed this deployment (or 'load', or 'all'), keep ours. "
            "Repeat for more.",
            metavar="NAME",
        ),
    ] = None,
    theirs: Annotated[
        list[str] | None,
        typer.Option("--theirs", help="The same, taking the other branch's.", metavar="NAME"),
    ] = None,
    go_on: Annotated[
        bool, typer.Option("--continue", help="Go on with the merge that had conflicts.")
    ] = False,
    abort: Annotated[
        bool, typer.Option("--abort", help="Forget the merge that had conflicts.")
    ] = False,
    offline: Annotated[
        bool, typer.Option("--offline", help="Record it here; send it with the next push.")
    ] = False,
    folder: Folder = Path(),
) -> None:
    """Join a branch into the present one, deployment by deployment.

    What only one side changed is taken. When both changed the same deployment or the load,
    nothing is saved until --ours or --theirs says which one counts. On the branch itself, it
    is merged into the one it started from.
    """
    with answering():
        session = opened(folder)
        refs = session.refs
        if abort:
            if refs.merging is None:
                raise RepoError("there is no merge to stop")
            with _changing(session) as changed:
                changed.merging = None
            say("The merge is forgotten. Nothing was changed.")
            return
        plan = _plan(session, branch, message, go_on)
        names = _all_names(session, plan)
        plan.choices.update(_choices(ours or (), theirs or (), names))
        unknown = [n for n in plan.choices if n not in names]
        if unknown:
            known = join(names)
            raise RepoError(f"there is no deployment {join(unknown)} on either branch ({known})")
        remote = None if offline else connect(session.project, needed=False)
        if remote is not None:
            here = session.refs.head
            session.refs.head = plan.into
            check_latest(session, remote)
            session.refs.head = here
        _merge(session, plan, remote)


def _plan(session: Session, branch: str | None, message: str | None, go_on: bool) -> Merging:
    refs = session.refs
    if go_on:
        if refs.merging is None:
            raise RepoError("there is no merge to go on with")
        return refs.merging
    if branch is None:
        raise fail("name the branch to merge", code=EXIT_USAGE)
    if refs.merging is not None:
        msg = f"merging {refs.merging.branch} isn't finished"
        hint = "Go on with stackweight merge --continue, or stop with --abort."
        raise RepoError(msg, hint=hint)
    if branch not in refs.branches and branch not in refs.server:
        raise RefNotFound(f"there is no branch {branch}")
    into = refs.head if branch != refs.head else first_branch(refs)
    if into == branch:
        raise RepoError(f"{branch} can't be merged into itself")
    if into not in refs.branches and into in refs.server:
        refs.branches[into] = refs.server[into]
    return Merging(branch, into, message or f"Merge {branch}")


def _all_names(session: Session, plan: Merging) -> list[str]:
    store, refs = session.store, session.refs
    names: list[str] = []
    for name in (plan.into, plan.branch):
        tip = refs.branches.get(name) or refs.server.get(name)
        names += [p.name for p in store.commit(tip).parts] if tip is not None else []
    return [*dict.fromkeys(names), LOAD]


# -- undo and restore --------------------------------------------------------------------------


def _bring_back(folder: Path, which: str, message: str | None, offline: bool) -> None:
    session = opened(folder)
    store, refs = session.store, session.refs
    tip = session.tip
    if tip is None:
        raise RefNotFound(f"{refs.head} has no scan yet")
    commit = store.commit(resolve(refs, store, which))
    if (commit.stack, commit.load) == (tip.stack, tip.load):
        say(f"{refs.head} is what {title(refs, commit.id)} is already.")
        return
    remote = None if offline else connect(session.project, needed=False)
    if remote is not None:
        check_latest(session, remote)
    name = title(refs, commit.id)
    said = commit.message.splitlines()[0]
    wanted = Wanted(
        message=message or f"Go back to {name}: {said}",
        branch=refs.head,
        kind="restore",
        of=commit.id,
    )
    saved = save(session, side_of(store, commit), wanted, remote)
    price_saved(session, saved.commit, snapshots_of(session), remote)
    where = _sent_line(saved, session.refs, refs.head)
    say(f"Back to {name}, {said}. It is {where}.")
    say("No scan is deleted, and neither your code nor what is running was touched.")
    _load_note(bring_load(session.repo, tip, saved.commit))


_Offline = Annotated[
    bool, typer.Option("--offline", help="Record it here; send it with the next push.")
]
_Message = Annotated[
    str | None, typer.Option("-m", "--message", help="What to call it.", show_default=False)
]


def undo_cmd(
    which: Annotated[
        str, typer.Argument(help="The scan to go back to; the one before the newest by default.")
    ] = "HEAD~1",
    message: _Message = None,
    offline: _Offline = False,
    folder: Folder = Path(),
) -> None:
    """Go back to an earlier scan: its content becomes the newest one. Nothing is deleted."""
    with answering():
        _bring_back(folder, which, message, offline)


def restore_cmd(
    which: Annotated[str, typer.Argument(help="The scan, branch or tag to bring back.")],
    message: _Message = None,
    offline: _Offline = False,
    folder: Folder = Path(),
) -> None:
    """Bring a scan back as the newest one on this branch. Nothing is deleted."""
    with answering():
        _bring_back(folder, which, message, offline)


# -- tags --------------------------------------------------------------------------------------


def _scan_there(session: Session, commit: str) -> str:
    note = session.refs.notes.get(commit)
    if note is None or note.scan_id is None:
        msg = f"{title(session.refs, commit)} isn't on the server yet"
        raise RepoError(msg, hint="Send it first with stackweight push.")
    return note.scan_id


def _set_tag(session: Session, name: str, which: str) -> str:
    """Give a version a name, here and on the server."""
    commit = resolve(session.refs, session.store, which)
    if session.project.server is not None and session.project.project_id is not None:
        remote = connect(session.project)
        if remote is not None:
            remote.tag(name, _scan_there(session, commit))
    with _changing(session) as refs:
        refs.tags[name] = commit
    return title(session.refs, commit)


def _drop_tag(session: Session, name: str) -> None:
    if name not in session.refs.tags:
        raise RefNotFound(f"there is no tag {name}")
    if session.project.server is not None and session.project.project_id is not None:
        remote = connect(session.project)
        if remote is not None:
            remote.untag(name)
    with _changing(session) as refs:
        refs.tags.pop(name, None)


def tag_cmd(
    name: Annotated[
        str | None, typer.Argument(help="The name to give.", show_default=False)
    ] = None,
    which: Annotated[str, typer.Argument(help="The scan it names.")] = "HEAD",
    delete: Annotated[
        str | None, typer.Option("-d", "--delete", help="Remove this tag.", metavar="NAME")
    ] = None,
    as_json: Json = False,
    folder: Folder = Path(),
) -> None:
    """List the tags, give a scan a name, or remove one."""
    with answering():
        session = opened(folder)
        refs = session.refs
        if delete is not None:
            _drop_tag(session, delete)
            say(f"Removed the tag {delete}. The scan stays.")
        elif name is not None:
            check_name(name)
            if name in refs.branches or name in refs.server:
                raise RepoError(f"there is a branch {name} already")
            say(f"{name} is {_set_tag(session, name, which)} now.")
        elif as_json:
            typer.echo(json.dumps({n: title(refs, c) for n, c in sorted(refs.tags.items())}))
        else:
            rows = [
                (n, title(refs, c), session.store.commit(c).message)
                for n, c in sorted(refs.tags.items())
            ]
            for line in table(rows) or ["No tags yet. Give one with stackweight tag NAME."]:
                say(line)


def _live[T](change: Callable[[], T]) -> T:
    """Set or take off the live mark, and say who may when this terminal may not."""
    try:
        return change()
    except Refused as exc:
        if exc.status != _FORBIDDEN:
            raise
        msg = "this terminal may not mark what is live"
        maintainer = "A maintainer does it in the web app: Mark as live, in the scan's menu."
        hint = how_to_change(exc, maintainer)
        raise Refused(msg, status=exc.status, problem=exc.problem, hint=hint) from None


def live_cmd(
    which: Annotated[
        str | None,
        typer.Argument(help="The scan that is running for real.", show_default=False),
    ] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Take the mark off.")] = False,
    folder: Folder = Path(),
) -> None:
    """Show or mark which scan is running for real."""
    with answering():
        session = opened(folder)
        refs = session.refs
        if clear:
            _live(lambda: _drop_tag(session, "live"))
            say("No scan is marked as live now.")
        elif which is not None:
            marked = _live(lambda: _set_tag(session, "live", which))
            say(f"{marked} is live now.")
        elif "live" in refs.tags:
            commit = session.store.commit(refs.tags["live"])
            say(f"{title(refs, commit.id)} is live: {commit.message}")
        else:
            newest = title(refs, refs.tip).lstrip("#") if refs.tip is not None else "SCAN"
            say(f"No scan is marked as live. Mark one with stackweight live {newest}.")
