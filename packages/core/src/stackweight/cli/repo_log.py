"""``stackweight status`` and ``log``: where the folder stands, and every scan before it.

Both read only the history and the files' sizes and times, so they answer at once.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

import typer

from stackweight.cli.repo_basics import (
    Folder,
    Json,
    answering,
    fail,
    moved,
    page,
    say,
    table,
    users,
    when,
)
from stackweight.history.plain import count_word, money
from stackweight.repo.files_index import Index, look
from stackweight.repo.graph import ancestors, line, resolve, title, walk
from stackweight.repo.project import Project, Repository
from stackweight.repo.store import Commit, Refs, Store

__all__ = ["log_cmd", "status_cmd"]


def _names(refs: Refs) -> dict[str, list[str]]:
    """Return the branches and tags on each version, the present branch first."""
    out: dict[str, list[str]] = {}
    for name, commit in sorted(refs.branches.items(), key=lambda b: (b[0] != refs.head, b[0])):
        if commit is not None:
            shown = f"HEAD -> {name}" if name == refs.head else name
            out.setdefault(commit, []).append(shown)
    for name, commit in sorted(refs.server.items()):
        if refs.branches.get(name) != commit:
            out.setdefault(commit, []).append(f"server/{name}")
    for name, commit in sorted(refs.tags.items()):
        out.setdefault(commit, []).append(name if name == "live" else f"tag: {name}")
    return out


# -- status ------------------------------------------------------------------------------------


def _owner(file: str, commit: Commit) -> str:
    """Return the deployment a file belongs to, or ``-``."""
    if file.startswith(".stackweight/"):
        return "load"
    above = PurePosixPath(file).parents
    found = [
        (len(p.root), p.name)
        for p in commit.parts
        if p.root in ("", ".", file) or PurePosixPath(p.root) in above
    ]
    return max(found)[1] if found else "-"


def _standing(refs: Refs, store: Store) -> tuple[int, int]:
    """Return how many scans are only here, and how many only on the server."""
    here, there = refs.tip, refs.server.get(refs.head)
    if here is None or there is None or here == there:
        return sum(s.branch == refs.head for s in refs.sending), 0
    mine, theirs = ancestors(store, here), ancestors(store, there)
    return len(mine - theirs), len(theirs - mine)


def _status(repo: Repository, project: Project, refs: Refs) -> dict[str, Any]:
    path = repo.store.folder / "index"
    index = Index.read(path)
    files = look(repo, project, index)
    tip = refs.tip
    changed = index.changed(tip, files) if tip is not None else None
    ahead, behind = _standing(refs, repo.store)
    return {
        "project": project.name,
        "server": project.server,
        "branch": refs.head,
        "at": title(refs, tip) if tip is not None else None,
        "message": repo.store.commit(tip).message if tip is not None else None,
        "to_push": ahead,
        "to_pull": behind,
        "known": changed is not None,
        "files": [
            {"file": f, "change": c, "deployment": _owner(f, repo.store.commit(tip))}
            for f, c in (changed or {}).items()
            if tip is not None
        ],
        "merging": refs.merging.branch if refs.merging is not None else None,
    }


def status_cmd(as_json: Json = False, folder: Folder = Path()) -> None:
    """Show the branch, what changed in the files, and what isn't pushed or pulled yet."""
    with answering():
        repo = Repository.find(folder)
        found = _status(repo, repo.project(), repo.store.refs())
    if as_json:
        typer.echo(json.dumps(found, indent=2, ensure_ascii=False))
        return
    at = f", at {found['at']} {found['message']}" if found["at"] else ", with no scan yet"
    say(f"{found['project']}, on {found['branch']}{at}")
    if found["merging"]:
        say(
            f"Merging {found['merging']} isn't finished. Go on with stackweight merge --continue, "
            "or stop with stackweight merge --abort."
        )
    if found["to_push"]:
        say(f"{count_word(found['to_push'], 'scan')} to push.")
    if found["to_pull"]:
        say(f"{count_word(found['to_pull'], 'scan')} to pull.")
    if found["at"] is None:
        say("Next: stackweight scan")
    elif not found["known"]:
        say("This machine doesn't know yet what the files were then. Next: stackweight scan")
    elif found["files"]:
        rows = [(f["change"], f["deployment"], f["file"]) for f in found["files"]]
        say(f"\nChanged since {found['at']}:")
        for text in table(rows[:_MOST_FILES]):
            say(text)
        if len(rows) > _MOST_FILES:
            say(f"  and {len(rows) - _MOST_FILES} more")
        say("\nNext: stackweight scan")
    else:
        say(f"No file changed since {found['at']}.")


_MOST_FILES = 30


# -- log ---------------------------------------------------------------------------------------


def _chosen(
    refs: Refs, store: Store, which: str | None, every: bool, whole: bool
) -> Iterator[Commit]:
    """Yield the versions a log is about, the newest first."""
    if every:
        starts = {c for c in (*refs.branches.values(), *refs.server.values()) if c is not None}
        found = {c.id: c for s in starts for c in walk(store, s)}
        yield from sorted(found.values(), key=lambda c: c.at, reverse=True)
        return
    if which is not None and ".." in which:
        left, _, right = which.partition("..")
        out = ancestors(store, resolve(refs, store, left or "HEAD"))
        yield from (
            c for c in walk(store, resolve(refs, store, right or "HEAD")) if c.id not in out
        )
        return
    if which is None and refs.tip is None:
        return
    start = resolve(refs, store, which or "HEAD")
    yield from walk(store, start) if whole else line(store, start)


def _lanes(commits: Sequence[Commit]) -> list[str]:
    """Return git's picture of which version follows which, a piece for each line."""
    lanes: list[str] = []
    out = []
    for commit in commits:
        if commit.id not in lanes:
            lanes.append(commit.id)
        at = lanes.index(commit.id)
        out.append(" ".join("*" if i == at else "|" for i in range(len(lanes))))
        rest = [lane for i, lane in enumerate(lanes) if i != at and lane != commit.id]
        fresh = [p for p in commit.parents if p not in rest]
        lanes = [*rest[:at], *fresh, *rest[at:]]
    wide = max((len(o) for o in out), default=0)
    return [o.ljust(wide) for o in out]


def _rows(refs: Refs, commits: Sequence[Commit], graph: bool) -> list[str]:
    names = _names(refs)
    waiting = {s.id for s in refs.sending}
    lanes = _lanes(commits) if graph else [""] * len(commits)
    rows = []
    for lane, commit in zip(lanes, commits, strict=True):
        note = refs.notes.get(commit.id)
        total = Decimal(note.total_usd) if note is not None and note.total_usd else None
        parent = refs.notes.get(commit.parents[0]) if commit.parents else None
        old = Decimal(parent.total_usd) if parent is not None and parent.total_usd else None
        labels = [*names.get(commit.id, []), *(["not pushed"] if commit.id in waiting else [])]
        said = commit.message.splitlines()[0]
        rows.append(
            (
                *((lane,) if graph else ()),
                title(refs, commit.id),
                (said if len(said) <= _MESSAGE else f"{said[: _MESSAGE - 1]}…")
                + (typer.style(f" ({', '.join(labels)})", bold=True) if labels else ""),
                commit.author,
                when(commit.at),
                money(total) if total is not None else "-",
                moved(old, total) if old is not None and total is not None else "",
                f"{users(note.holds_users)} users" if note is not None and note.holds_users else "",
            )
        )
    shift = 1 if graph else 0
    return table(rows, right=frozenset({4 + shift, 5 + shift}))


_MESSAGE = 60


def log_cmd(
    which: Annotated[
        str | None,
        typer.Argument(
            help="A branch, scan or tag to start from, or two with '..' between them for what the "
            "second has and the first hasn't.",
            show_default=False,
        ),
    ] = None,
    graph: Annotated[
        bool, typer.Option("--graph", help="Draw which scan follows which, merges included.")
    ] = False,
    every: Annotated[bool, typer.Option("--all", help="Every branch, not only this one.")] = False,
    count: Annotated[
        int | None, typer.Option("-n", "--max-count", help="At most this many.", min=1)
    ] = None,
    as_json: Json = False,
    folder: Folder = Path(),
) -> None:
    """List the scans, the newest first, each with its price and what it holds."""
    with answering():
        repo = Repository.find(folder)
        store, refs = repo.store, repo.store.refs()
        commits = list(_chosen(refs, store, which, every, graph))[:count]
        if as_json:
            typer.echo(
                json.dumps([_as_json(refs, c) for c in commits], indent=2, ensure_ascii=False)
            )
            return
        if not commits:
            if which is None:
                raise fail(
                    f"{refs.head} has no scan yet",
                    hint="The first one is made by stackweight push.",
                )
            say("Nothing.")
            return
        page(_rows(refs, commits, graph))


def _as_json(refs: Refs, commit: Commit) -> dict[str, Any]:
    note = refs.notes.get(commit.id)
    return {
        "id": commit.id,
        "number": note.number if note is not None else None,
        "message": commit.message,
        "author": commit.author,
        "at": commit.at,
        "parents": list(commit.parents),
        "resources": commit.resources,
        "deployments": [p.name for p in commit.parts],
        "total_usd": note.total_usd if note is not None else None,
        "holds_users": note.holds_users if note is not None else None,
        "web_url": note.web_url if note is not None else None,
        "names": _names(refs).get(commit.id, []),
        "pushed": commit.id not in {s.id for s in refs.sending},
    }
