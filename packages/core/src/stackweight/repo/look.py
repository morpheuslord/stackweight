"""One look at the working folder: what is there, what changed, what it costs and holds."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from stackweight.define import gaps
from stackweight.graph.build import build_graph
from stackweight.history.figures import Figures
from stackweight.history.matching import local_address, match_stacks
from stackweight.history.system import aliases, live_stack, short_names
from stackweight.load.relations import validate_against_graph
from stackweight.load.rename import rename_targets
from stackweight.models.parsed_stack import ParsedStack
from stackweight.repo.errors import RepoError
from stackweight.repo.files_index import Index, look
from stackweight.repo.graph import title
from stackweight.repo.pricing import LocalPricer, Side, catalog, compiled
from stackweight.repo.reading import Flags, Reading, read_system
from stackweight.repo.remote import Offline, Refused, Remote
from stackweight.repo.store import Commit
from stackweight.repo.work import Delta, Session, counts, deltas, index_path

__all__ = ["Look", "as_json", "examine", "lost_names", "missing", "nothing_here"]

_NOT_THERE: Final = " matches no resource in this scan"


def nothing_here(root: Path) -> RepoError:
    """Return what to say about a folder without any infrastructure code."""
    return RepoError(
        f"no infrastructure code found in {root}",
        hint="Stackweight reads Terraform, Ansible, CloudFormation, CDK, Azure ARM, Bicep "
        "and Kubernetes. Code in another folder is added with --with NAME=PATH.",
    )


@dataclass(slots=True)
class Look:
    """The working folder against the version recorded last.

    Attributes:
        session: The project.
        reading: What was read.
        load_yaml: The load definition now.
        deltas: What changed in each deployment.
        before: What the version before costs and holds; ``None`` without one, or when unknown.
        after: What the folder's system costs and holds; ``None`` when there is nothing to price.
        priced: Whether there is money in ``before`` and ``after``.
        same: Whether nothing differs from the version before.
        since: What people call the version before; ``None`` without one.
        note: Why there is no price, in plain words.
        index: What the files look like.
        files: The hash of every file.
        gaps: What :func:`missing` found, once it has looked.
    """

    session: Session
    reading: Reading
    load_yaml: str | None
    deltas: dict[str, Delta] = field(default_factory=dict)
    before: Figures | None = None
    after: Figures | None = None
    priced: bool = False
    same: bool = False
    since: str | None = None
    note: str | None = None
    index: Index = field(default_factory=Index)
    files: dict[str, str] = field(default_factory=dict)
    gaps: list[str] | None = None

    @property
    def stack(self) -> ParsedStack:
        """The system that was read.

        Raises:
            RepoError: There is none.
        """
        if self.reading.stack is None:
            raise nothing_here(self.session.repo.root)
        return self.reading.stack

    @property
    def side(self) -> Side:
        """The folder's system with its load."""
        return Side(self.stack, self.load_yaml)

    @property
    def resources(self) -> int:
        """How many resources were read."""
        return sum(counts(r) for r in self.stack.resources)


def _decided(stack: ParsedStack) -> object:
    """Return what people decided about a system, for telling whether they changed it."""
    owner = {r.address: r.deployment for r in stack.resources}
    return (
        {d.name: (d.role, d.copy_of, d.platform) for d in stack.deployments},
        sorted(f"{owner.get(o.address)} {local_address(o.address)}" for o in stack.overlaps),
    )


def _figures(
    out: Look, tip: Commit | None, snapshots: Sequence[Path], remote: Remote | None
) -> None:
    """Fill in what both sides cost and hold, from price files, the server, or neither."""
    session = out.session
    if not snapshots and remote is not None:
        note = session.refs.notes.get(tip.id) if tip is not None else None
        try:
            found = remote.preview(
                out.side, session.refs.head, note.scan_id if note is not None else None
            )
            out.after, out.priced = found.after, True
            out.before = found.before if note is not None and note.scan_id is not None else None
            return
        except Offline:
            out.note = "The server can't be reached, so there is no price."
        except Refused as exc:
            if exc.status not in (403, 404, 405):
                raise
            out.note = (
                "This key can't read results, so there is no price."
                if exc.status == 403
                else "The server is too old to say what this costs before a push."
            )
    pricer = LocalPricer(snapshots)
    out.after, out.priced = pricer.figures(out.side), bool(snapshots)
    if tip is not None:
        out.before = pricer.figures(session.side(tip))
    if not out.priced and out.note is None:
        out.note = (
            "There is no price: give price files with --prices, or connect a server."
            if session.project.server is None
            else f"There is no price, because {session.project.server} was not asked."
        )


def examine(
    session: Session,
    flags: Flags,
    *,
    snapshots: Sequence[Path] = (),
    remote: Remote | None = None,
    tell: Callable[[str], None] = lambda _: None,
) -> Look:
    """Read the working folder and compare it with the version recorded last.

    Raises:
        RepoError: A setting is not valid, or the server refused.
    """
    repo, project = session.repo, session.project
    tip = session.tip
    before = session.stack(tip) if tip is not None else None
    tell("Reading every deployment")
    reading = read_system(
        repo,
        project,
        flags,
        before=before,
        before_name=title(session.refs, tip.id) if tip is not None else "",
    )
    out = Look(session, reading, repo.load_yaml(project))
    out.index = Index.read(index_path(repo))
    out.files = look(repo, project, out.index)
    out.index.switched = [s.name for s in reading.switches]
    out.since = title(session.refs, tip.id) if tip is not None else None
    if reading.stack is None:
        return out
    tell("Comparing with the last scan")
    out.deltas = deltas(before, reading.stack)
    if tip is not None and before is not None:
        load = session.store.get(tip.load).decode("utf-8") if tip.load is not None else None
        out.same = (
            load == out.load_yaml
            and not reading.gone
            and not any(out.deltas.values())
            and _decided(before) == _decided(reading.stack)
        )
    if not reading.failures:
        tell("Working out what it costs and holds")
        _figures(out, tip, snapshots, remote)
    return out


def missing(out: Look) -> list[str]:
    """Return what the code can't tell and a person has to, in a few words each."""
    if out.gaps is None:
        out.gaps = gaps(out.stack, out.load_yaml)
    return out.gaps


def lost_names(out: Look) -> dict[str, str | None]:
    """Return the resources the load names and the code doesn't have, with their new names.

    A resource that was renamed, or written in another framework, leaves its load behind. The
    price then drops without anything being cheaper, so a person has to hear of it.
    """
    definitions = compiled(out.load_yaml)
    if definitions is None:
        return {}
    stack = out.stack
    if len(stack.deployments) > 1:
        definitions = rename_targets(definitions, short_names(stack) | aliases(stack))
    graph = build_graph(live_stack(stack), catalog())
    found = (d.message for d in validate_against_graph(definitions, graph) if d.level == "warning")
    names = [m.removesuffix(_NOT_THERE) for m in found if m.endswith(_NOT_THERE)]
    tip = out.session.tip
    if not names or tip is None:
        return dict.fromkeys(names)
    old = out.session.stack(tip)
    pairs = match_stacks(old, stack).pairs
    now = {short: pairs.get(full) for short, full in short_names(old).items()} | pairs
    return {name: now.get(name) for name in names}


def as_json(out: Look) -> dict[str, Any]:
    """Return a look as plain values, for scripts and CI."""
    session, stack = out.session, out.reading.stack
    return {
        "project": session.project.name,
        "branch": session.refs.head,
        "since": out.since,
        "changed": not out.same,
        "deployments": [
            {
                "name": d.name,
                "framework": d.framework,
                "root": d.root,
                "providers": d.providers,
                "platform": d.platform,
                "role": d.role,
                "kept_from": d.kept_from,
                "environment": d.environment,
                "new": out.deltas[d.name].new,
                "added": out.deltas[d.name].added,
                "changed": out.deltas[d.name].changed,
                "removed": out.deltas[d.name].removed,
                "moved": out.deltas[d.name].moved,
            }
            for d in (stack.deployments if stack is not None else ())
        ],
        "environments": [e.model_dump(mode="json") for e in stack.environments] if stack else [],
        "resources": out.resources if stack is not None else 0,
        "gone": out.reading.gone,
        "switched": [
            {"name": s.name, "before": s.before, "after": s.after} for s in out.reading.switches
        ],
        "not_read": [
            {"name": f.name, "file": f.file, "line": f.line, "message": f.message}
            for f in out.reading.failures
        ],
        "overlaps": [o.model_dump(mode="json") for o in stack.overlaps] if stack else [],
        "to_fill_in": missing(out) if stack is not None else [],
        "load_names_missing": lost_names(out) if stack is not None else [],
        "priced": out.priced,
        "note": out.note,
        "before": out.before.model_dump(mode="json") if out.before is not None else None,
        "after": out.after.model_dump(mode="json") if out.after is not None else None,
    }
