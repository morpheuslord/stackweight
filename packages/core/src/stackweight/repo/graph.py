"""Walking a history: what follows what, and which version a name means."""

from __future__ import annotations

import heapq
import re
from collections.abc import Iterator
from typing import Final

from stackweight.repo.errors import RefNotFound, RepoError
from stackweight.repo.store import Commit, Refs, Store

__all__ = [
    "SERVER",
    "ancestors",
    "check_name",
    "line",
    "merge_base",
    "resolve",
    "steps_back",
    "title",
    "walk",
]

SERVER: Final = "server/"
"""In front of a branch, its newest version on the server: ``server/main``."""

_NAME: Final = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._/-]*[A-Za-z0-9])?$")
_NUMBER: Final = re.compile(r"^#?([0-9]{1,9})$")
_HEX: Final = re.compile(r"^[0-9a-f]{4,64}$")
_BACK: Final = re.compile(r"(~[0-9]*|\^[0-9]*)")
_MOST_BACK: Final = 100_000


def check_name(value: str) -> str:
    """Return ``value`` when a branch or tag may be called that, here and on a server.

    Raises:
        RepoError: It may not.
    """
    why = None
    if not _NAME.match(value) or ".." in value or "//" in value or "/." in value:
        why = (
            "use letters, digits, '.', '_', '-' and '/', starting and ending with a letter or digit"
        )
    elif len(value) > 100:
        why = "use at most 100 characters"
    elif _NUMBER.match(value):
        why = "a name can't be a number: numbers mean scans"
    elif len(value) >= 7 and _HEX.match(value) and any(c.isdigit() for c in value):
        why = "this looks like a scan's short id"
    elif value in ("HEAD", "server") or value.startswith(SERVER):
        why = f"{value.partition('/')[0]} has a meaning of its own"
    if why is not None:
        msg = f"{value!r} can't be a name: {why}"
        raise RepoError(msg)
    return value


def walk(store: Store, start: str) -> Iterator[Commit]:
    """Yield a version and everything before it, the newest first."""
    seen = {start}
    first = store.commit(start)
    # Later first; between equals, the one found first, so children come before parents.
    order = 0
    waiting = [(_newest(first.at), order, first)]
    while waiting:
        _, _, commit = heapq.heappop(waiting)
        yield commit
        for parent in commit.parents:
            if parent not in seen:
                seen.add(parent)
                order += 1
                found = store.commit(parent)
                heapq.heappush(waiting, (_newest(found.at), order, found))


def _newest(at: str) -> tuple[int, ...]:
    """Return a key that puts later times first."""
    return tuple(-ord(c) for c in at)


def line(store: Store, start: str) -> Iterator[Commit]:
    """Yield a version and those before it on its own branch: the first parent of each."""
    now: str | None = start
    while now is not None:
        commit = store.commit(now)
        yield commit
        now = commit.parents[0] if commit.parents else None


def ancestors(store: Store, start: str) -> set[str]:
    """Return the ids of a version and everything before it."""
    seen = {start}
    waiting = [start]
    while waiting:
        for parent in store.commit(waiting.pop()).parents:
            if parent not in seen:
                seen.add(parent)
                waiting.append(parent)
    return seen


def merge_base(store: Store, ours: str, theirs: str) -> str | None:
    """Return the newest version both sides come from, or ``None``."""
    mine = ancestors(store, ours)
    if theirs in mine:
        return theirs
    waiting = [theirs]
    seen = {theirs}
    while waiting:  # breadth first: the nearest one shared
        following: list[str] = []
        for name in waiting:
            for parent in store.commit(name).parents:
                if parent in mine:
                    return parent
                if parent not in seen:
                    seen.add(parent)
                    following.append(parent)
        waiting = following
    return None


def steps_back(store: Store, start: str, steps: str) -> str:
    """Follow git's ``~2`` and ``^2`` from a version.

    Raises:
        RefNotFound: The history does not go back that far.
    """
    now = start
    for step in _BACK.findall(steps):
        count = int(step[1:] or 1)
        if step[0] == "~":
            for _ in range(min(count, _MOST_BACK)):
                parents = store.commit(now).parents
                if not parents:
                    msg = f"the history doesn't go back that far ({steps})"
                    raise RefNotFound(msg)
                now = parents[0]
        elif count:
            parents = store.commit(now).parents
            if count > len(parents):
                msg = f"that scan has no parent {count}" if parents else "that scan has no parent"
                raise RefNotFound(msg)
            now = parents[count - 1]
    return now


def _by_id(refs: Refs, store: Store, text: str) -> str | None:
    short = {
        c for c, note in refs.notes.items() if note.short_id and note.short_id.startswith(text)
    }
    if not short:
        folder = store.folder / "objects" / text[:2]
        named = [text[:2] + p.name for p in folder.glob(f"{text[2:]}*") if len(p.name) == 62]
        known = _known(refs, store)
        short = {n for n in named if n in known}
    if len(short) > 1:
        msg = f"several scans start with {text}; use more of it"
        raise RefNotFound(msg)
    return next(iter(short), None)


def _known(refs: Refs, store: Store) -> set[str]:
    """Return every version a branch, tag or the server's side leads to."""
    out: set[str] = set()
    starts = [*refs.branches.values(), *refs.server.values(), *refs.tags.values()]
    for start in starts:
        if start is not None and start not in out:
            out |= ancestors(store, start)
    return out


def _plain(refs: Refs, store: Store, text: str) -> str | None:
    if text in ("HEAD", "@", ""):
        if refs.tip is None:
            msg = f"{refs.head} has no scan yet"
            raise RefNotFound(msg, hint="Record the first one with stackweight push.")
        return refs.tip
    number = _NUMBER.match(text)
    if number is not None:
        wanted = int(number[1])
        return next((c for c, n in refs.notes.items() if n.number == wanted), None)
    if text in refs.tags:
        return refs.tags[text]
    if text in refs.branches:
        found = refs.branches[text]
        if found is None:
            msg = f"the branch {text} has no scan yet"
            raise RefNotFound(msg)
        return found
    if text.startswith(SERVER):
        return refs.server.get(text.removeprefix(SERVER))
    if text in refs.server:
        return refs.server[text]
    return _by_id(refs, store, text.lower()) if _HEX.match(text.lower()) else None


def resolve(refs: Refs, store: Store, text: str) -> str:
    """Return the version a name means.

    ``HEAD`` or ``@``, a number (``14`` or ``#14``), a branch, a tag (``live``), a short id, or
    ``server/main``, each with ``~2`` or ``^2`` behind it as in git.

    Raises:
        RefNotFound: Nothing has this name.
    """
    text = text.strip()
    match = _BACK.search(text)
    plain, steps = (text[: match.start()], text[match.start() :]) if match else (text, "")
    if steps and _BACK.sub("", steps):
        msg = f"{text!r} isn't a scan, a branch or a tag"
        raise RefNotFound(msg)
    found = _plain(refs, store, plain)
    if found is None:
        what = f"scan {plain}" if _NUMBER.match(plain) else f"scan, branch or tag {plain}"
        hint = "stackweight log --all lists the scans, stackweight branch the branches."
        if refs.server:
            hint += " stackweight fetch gets what your team pushed."
        raise RefNotFound(f"there is no {what}", hint=hint)
    return steps_back(store, found, steps)


def title(refs: Refs, commit: str) -> str:
    """Return what people call a version: ``#21``, or its short id before it has a number."""
    note = refs.notes.get(commit)
    return f"#{note.number}" if note is not None and note.number is not None else commit[:7]
