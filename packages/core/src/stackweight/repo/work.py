"""Versions of a system in a project's history: reading them, recording one, undoing it.

What is recorded holds the whole system, so any version can be compared, priced or brought back
without the code it was read from.
"""

from __future__ import annotations

import getpass
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from stackweight.history.edits import Both
from stackweight.history.matching import own_address
from stackweight.kubernetes.states import CHOICE_TYPE
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.repo.errors import Damaged
from stackweight.repo.pricing import Pricer, Side, catalog
from stackweight.repo.project import Project, Repository
from stackweight.repo.store import Commit, Part, Refs, Store, canonical

__all__ = [
    "Delta",
    "Session",
    "author_name",
    "counts",
    "deltas",
    "index_path",
    "load_of",
    "now",
    "parts_of",
    "record",
    "side_of",
    "stack_of",
]


def now() -> str:
    """Return the present time as versions keep it."""
    return datetime.now(UTC).isoformat(timespec="microseconds")


def author_name(project: Project) -> str:
    """Return who a version recorded on this machine is by."""
    given = project.author or os.environ.get("GIT_AUTHOR_NAME")
    if given:
        return given
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):  # no such user in a container
        return "somebody"


def stack_of(store: Store, commit: Commit) -> ParsedStack:
    """Return the system a version holds.

    Raises:
        Damaged: It cannot be read.
    """
    try:
        return ParsedStack.model_validate_json(store.get(commit.stack))
    except ValidationError:
        msg = f"the system in {commit.id[:7]} can't be read"
        raise Damaged(msg, hint="It may be from a newer Stackweight. Update this one.") from None


def load_of(store: Store, commit: Commit) -> str | None:
    """Return the load definition a version was recorded with."""
    return store.get(commit.load).decode("utf-8") if commit.load is not None else None


def side_of(store: Store, commit: Commit) -> Side:
    """Return a version ready to be priced."""
    return Side(stack_of(store, commit), load_of(store, commit))


def counts(resource: Resource) -> bool:
    """Whether a resource is one of the system's own: not looked up, and not a cluster assumed."""
    return resource.mode == "managed" and resource.type != CHOICE_TYPE


def parts_of(stack: ParsedStack) -> list[Part]:
    """Return a system's deployments as lists show them."""
    several = len(stack.deployments) > 1
    sizes = Counter(r.deployment for r in stack.resources if counts(r))
    return [
        Part(
            name=d.name,
            framework=d.framework,
            root=d.root,
            resources=sizes[d.name] if several else sum(sizes.values()),
            providers=tuple(d.providers),
            role=d.role,
            kept_from=d.kept_from,
        )
        for d in stack.deployments
    ]


def record(
    store: Store,
    side: Side,
    *,
    parents: Sequence[str],
    message: str,
    author: str,
    at: str | None = None,
) -> Commit:
    """Store a version. No branch leads to it until the caller says so in the refs."""
    stack = store.put(canonical(side.stack.model_dump(mode="json", by_alias=True)))
    load = store.put(side.load_yaml.encode("utf-8")) if side.load_yaml is not None else None
    return store.record(
        parents=parents,
        message=message,
        author=author,
        at=at or now(),
        stack=stack,
        load=load,
        parts=parts_of(side.stack),
    )


# -- what differs ------------------------------------------------------------------------------


@dataclass(slots=True)
class Delta:
    """What the working folder changed in one deployment since the version before."""

    added: int = 0
    changed: int = 0
    removed: int = 0
    moved: int = 0
    """Resources that only have another address: renamed, or in another module."""
    new: bool = False

    def __bool__(self) -> bool:
        """Whether anything differs."""
        return bool(self.new or self.added or self.changed or self.removed or self.moved)

    @property
    def text(self) -> str:
        """The change in a few words."""
        if self.new:
            return "new"
        parts = (
            (self.added, "added"),
            (self.changed, "changed"),
            (self.removed, "removed"),
            (self.moved, "moved"),
        )
        return ", ".join(f"{n} {word}" for n, word in parts if n) or "no change"


def deltas(before: ParsedStack | None, after: ParsedStack) -> dict[str, Delta]:
    """Return what changed in each deployment. A comment or a moved line is no change."""
    only = after.deployments[0].name if len(after.deployments) == 1 else ""
    out = {d.name: Delta() for d in after.deployments}
    then = {d.name: d for d in before.deployments} if before is not None else {}
    for name, delta in out.items():
        delta.new = name not in then
    if before is None:
        return out
    known = catalog()
    both = Both.of(before, after)
    old = both.before.resources
    new = both.after.resources
    for address in both.addresses:
        if address not in new:
            gone = old[address].deployment or only
            if old[address].mode == "managed" and gone in out:
                out[gone].removed += 1
            continue
        found = out.get(new[address].deployment or only)
        if found is None or new[address].mode != "managed":
            continue
        if address not in old:
            found.added += 1
        elif both.changes(address, known):
            found.changed += 1
        elif address not in both.crossed:
            earlier = own_address(both.old[address].address)
            found.moved += earlier != own_address(address)
    for d in after.deployments:
        if (was := then.get(d.name)) is not None and not out[d.name]:
            # What it is for, or the framework, is a change of its own.
            out[d.name].changed += (was.role, was.framework) != (d.role, d.framework)
    return out


@dataclass(slots=True)
class Session:
    """One command's view of a project.

    Attributes:
        repo: The project's folder.
        project: Its settings.
        refs: Its history as it was when the command started.
        pricer: Works out costs, when anything can.
    """

    repo: Repository
    project: Project
    refs: Refs
    pricer: Pricer | None = None
    _stacks: dict[str, ParsedStack] = field(default_factory=dict)

    @classmethod
    def open(cls, start: Path) -> Session:
        """Open the project ``start`` is in."""
        repo = Repository.find(start)
        return cls(repo, repo.project(), repo.store.refs())

    @property
    def store(self) -> Store:
        """The history on disk."""
        return self.repo.store

    @property
    def tip(self) -> Commit | None:
        """The newest version of the branch the folder is on."""
        return self.store.commit(self.refs.tip) if self.refs.tip is not None else None

    def stack(self, commit: Commit) -> ParsedStack:
        """Return the system a version holds, read once."""
        found = self._stacks.get(commit.id)
        if found is None:
            found = self._stacks[commit.id] = stack_of(self.store, commit)
        return found

    def side(self, commit: Commit) -> Side:
        """Return a version ready to be priced."""
        return Side(self.stack(commit), load_of(self.store, commit))


def index_path(repo: Repository) -> Path:
    """Return the file that remembers what the code looked like at each push from here."""
    return repo.store.folder / "index"
