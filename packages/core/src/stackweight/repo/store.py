"""The history on disk: objects named by their content, and one file that says which count.

``history/objects`` holds everything ever recorded, each file named by the SHA-256 of what is in
it, so nothing can change without its name no longer matching. ``history/refs`` is the only file
that is written again: the branches, the tags, where the server is, and what still has to be
sent. A command writes its objects first and then replaces ``refs`` in one step. A crash in
between leaves objects nobody names and the history as it was.

Only plain JSON is read here, so ``status`` and ``log`` need none of the parsers.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import zlib
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from stackweight.repo.errors import Damaged
from stackweight.repo.files import locked, read_bytes, write_atomic

__all__ = [
    "FORMAT",
    "MAIN",
    "MAX_OBJECT",
    "Commit",
    "Merging",
    "Note",
    "Part",
    "Refs",
    "Sending",
    "Store",
    "canonical",
]

FORMAT: Final = 1
"""The layout of ``history``. A newer one is refused instead of guessed at."""
MAIN: Final = "main"
MAX_OBJECT: Final = 512 * 1024 * 1024
"""Most bytes one object may unpack to."""

_REPAIR: Final = (
    "If a server has this history, move the folder .stackweight/history away and run "
    "stackweight pull."
)

type Kind = Literal["push", "merge", "restore"]


def canonical(value: object) -> bytes:
    """Return a value as the JSON its name is worked out from."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8", "surrogatepass")


@dataclass(frozen=True, slots=True)
class Part:
    """One deployment of a version, as far as lists need it."""

    name: str
    framework: str
    root: str
    resources: int
    providers: tuple[str, ...] = ()
    role: str = "live"
    kept_from: str | None = None


@dataclass(frozen=True, slots=True)
class Commit:
    """One recorded version of the whole system.

    Attributes:
        id: SHA-256 of everything else here.
        parents: What it follows: nothing, one version, or two for a merge.
        message: What changed, in the words of who recorded it.
        author: Who recorded it.
        at: When, ISO 8601 in UTC.
        stack: The object with the system.
        load: The object with the load definition, if there is one.
        parts: Its deployments, for lists.
    """

    id: str
    parents: tuple[str, ...]
    message: str
    author: str
    at: str
    stack: str
    load: str | None
    parts: tuple[Part, ...]

    @property
    def resources(self) -> int:
        """How many resources it has."""
        return sum(p.resources for p in self.parts)

    def part(self, name: str) -> Part | None:
        """Return the deployment with this name."""
        return next((p for p in self.parts if p.name == name), None)


@dataclass(slots=True)
class Note:
    """What is known about a version beside its content. It may change and is not part of the id.

    Attributes:
        number: The number people see: the server's, or one counted here without a server.
        scan_id: The scan it is on the server.
        short_id: The scan's short id there.
        total_usd: The monthly total, as decimal text.
        holds_users: Users it holds before the first limit.
        unpriced: Labels of what has no price.
        web_url: Its page.
    """

    number: int | None = None
    scan_id: str | None = None
    short_id: str | None = None
    total_usd: str | None = None
    holds_users: float | None = None
    unpriced: list[str] = field(default_factory=list)
    web_url: str | None = None


@dataclass(slots=True)
class Sending:
    """A version the server does not have yet.

    Attributes:
        id: The version.
        branch: Where it goes.
        kind: How it was made, since the server makes merges and restores itself.
        of: The version it was made from: the other branch's newest one, or what was restored.
        from_branch: The branch that was merged.
        choices: Which side was taken where both changed something.
        new_history: It starts a history of its own.
        files: The object with the code that goes along, when that was asked for.
    """

    id: str
    branch: str
    kind: Kind = "push"
    of: str | None = None
    from_branch: str | None = None
    choices: dict[str, str] = field(default_factory=dict)
    new_history: bool = False
    files: str | None = None


@dataclass(slots=True)
class Merging:
    """A merge that waits for somebody to say which side counts."""

    branch: str
    into: str
    message: str
    choices: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Refs:
    """Everything about a history that changes.

    Attributes:
        head: The branch the folder is on.
        branches: The newest version of each branch; ``None`` before its first.
        started: The version each branch started from.
        server: The newest version of each branch the server is known to have.
        tags: Versions with a name; ``live`` is the one running for real.
        sending: What the server does not have yet, in order.
        notes: Numbers, totals and links by version.
        merged: The version that merged each finished branch.
        merging: The merge that is not finished, if there is one.
    """

    head: str = MAIN
    branches: dict[str, str | None] = field(default_factory=lambda: {MAIN: None})
    started: dict[str, str] = field(default_factory=dict)
    server: dict[str, str] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    sending: list[Sending] = field(default_factory=list)
    notes: dict[str, Note] = field(default_factory=dict)
    merged: dict[str, str] = field(default_factory=dict)
    merging: Merging | None = None

    @property
    def tip(self) -> str | None:
        """The newest version of the branch the folder is on."""
        return self.branches.get(self.head)

    def note(self, commit: str) -> Note:
        """Return what is known about a version, to read or to fill in."""
        return self.notes.setdefault(commit, Note())

    def next_number(self) -> int:
        """Return the next number, for a history without a server."""
        return 1 + max((n.number or 0 for n in self.notes.values()), default=0)


def _refs_of(data: dict[str, Any]) -> Refs:
    return Refs(
        head=str(data["head"]),
        branches=dict(data["branches"]),
        started=dict(data.get("started", {})),
        server=dict(data.get("server", {})),
        tags=dict(data.get("tags", {})),
        sending=[Sending(**s) for s in data.get("sending", [])],
        notes={k: Note(**v) for k, v in data.get("notes", {}).items()},
        merged=dict(data.get("merged", {})),
        merging=Merging(**data["merging"]) if data.get("merging") else None,
    )


class Store:
    """The ``history`` folder of one project."""

    def __init__(self, folder: Path) -> None:
        """Use ``folder``; nothing is read or made yet."""
        self.folder = folder
        self._refs = folder / "refs"
        self._commits: dict[str, Commit] = {}

    # -- objects -------------------------------------------------------------------------------

    def _path(self, name: str) -> Path:
        return self.folder / "objects" / name[:2] / name[2:]

    def has(self, name: str) -> bool:
        """Whether an object is there."""
        return self._path(name).is_file()

    def put(self, data: bytes) -> str:
        """Store bytes and return their name. What is there already is left alone."""
        name = hashlib.sha256(data).hexdigest()
        path = self._path(name)
        if not path.is_file():
            write_atomic(path, gzip.compress(data, compresslevel=6, mtime=0))
        return name

    def get(self, name: str) -> bytes:
        """Return an object's bytes after checking them against its name.

        Raises:
            Damaged: It is missing or its content does not fit its name.
        """
        packed = read_bytes(self._path(name))
        if packed is None:
            msg = f"the history is missing the object {name[:12]}"
            raise Damaged(msg, hint=_REPAIR)
        try:
            unpacker = zlib.decompressobj(wbits=31)
            data = unpacker.decompress(packed, MAX_OBJECT)
        except zlib.error:
            data = b""
        if hashlib.sha256(data).hexdigest() != name:
            msg = f"the object {name[:12]} of the history is damaged"
            raise Damaged(msg, hint=_REPAIR)
        return data

    def forget(self, name: str) -> None:
        """Remove a damaged object, so it can be fetched again."""
        with contextlib.suppress(OSError):
            self._path(name).unlink(missing_ok=True)

    # -- versions ------------------------------------------------------------------------------

    def record(
        self,
        *,
        parents: Sequence[str],
        message: str,
        author: str,
        at: str,
        stack: str,
        load: str | None,
        parts: Sequence[Part],
    ) -> Commit:
        """Store a version whose objects are stored already. No branch names it yet."""
        body = {
            "parents": list(parents),
            "message": message,
            "author": author,
            "at": at,
            "stack": stack,
            "load": load,
            "parts": [asdict(p) | {"providers": list(p.providers)} for p in parts],
        }
        name = self.put(canonical(body))
        return Commit(name, tuple(parents), message, author, at, stack, load, tuple(parts))

    def commit(self, name: str) -> Commit:
        """Return a version.

        Raises:
            Damaged: It is not there, or not a version.
        """
        found = self._commits.get(name)
        if found is None:
            try:
                data = json.loads(self.get(name))
                found = Commit(
                    id=name,
                    parents=tuple(data["parents"]),
                    message=data["message"],
                    author=data["author"],
                    at=data["at"],
                    stack=data["stack"],
                    load=data["load"],
                    parts=tuple(
                        Part(**{**p, "providers": tuple(p["providers"])}) for p in data["parts"]
                    ),
                )
            except (ValueError, KeyError, TypeError):
                msg = f"the object {name[:12]} of the history is not a version"
                raise Damaged(msg, hint=_REPAIR) from None
            self._commits[name] = found
        return found

    # -- refs ----------------------------------------------------------------------------------

    def exists(self) -> bool:
        """Whether there is a history here."""
        return self._refs.is_file()

    def refs(self) -> Refs:
        """Return the branches, tags and what is still to be sent.

        Raises:
            Damaged: The file is broken or of a newer layout.
        """
        raw = read_bytes(self._refs)
        if raw is None:
            return Refs()
        try:
            wrapped = json.loads(raw)
            version, body = wrapped["format"], wrapped["refs"]
            if isinstance(version, int) and version > FORMAT:
                msg = "this history was written by a newer Stackweight"
                raise Damaged(msg, hint="Update Stackweight on this machine to use it.")
            if hashlib.sha256(canonical(body)).hexdigest() != wrapped["sha256"]:
                raise ValueError
            return _refs_of(body)
        except (ValueError, KeyError, TypeError):
            msg = f"{self._refs} is damaged"
            raise Damaged(msg, hint=_REPAIR) from None

    def save(self, refs: Refs) -> None:
        """Make ``refs`` what counts, in one step."""
        body = asdict(refs)
        wrapped = {
            "format": FORMAT,
            "sha256": hashlib.sha256(canonical(body)).hexdigest(),
            "refs": body,
        }
        text = json.dumps(wrapped, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
        write_atomic(self._refs, text.encode("utf-8"))

    @contextlib.contextmanager
    def changing(self) -> Iterator[Refs]:
        """Hold the lock, give the refs to change and save them when nothing went wrong."""
        with locked(self.folder / "lock"):
            refs = self.refs()
            yield refs
            self.save(refs)
