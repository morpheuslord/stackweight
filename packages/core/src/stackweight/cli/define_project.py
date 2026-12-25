"""``stackweight define`` in a project: the answers go into its ``.stackweight`` folder."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

import typer

from stackweight.cli import define_ask
from stackweight.cli.define_ask import Asking, Defined, define, show_result
from stackweight.cli.project_cmd import tell_server
from stackweight.cli.repo_common import started
from stackweight.define.model import AnswerError
from stackweight.history.system import BOTH, SystemSettings, suggest_copies
from stackweight.history.words import join
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.repo.errors import RepoError
from stackweight.repo.look import nothing_here
from stackweight.repo.project import DeploymentEntry, Project
from stackweight.repo.reading import Flags, Reading, read_system, settings_for
from stackweight.repo.work import Session

__all__ = ["Decisions", "define_in_project"]


class Decisions(NamedTuple):
    """What the options settle about deployments.

    Attributes:
        copies: Deployments that are test copies.
        live: Deployments that are not.
        owners: ``ADDRESS=DEPLOYMENT`` for things two deployments declare.
    """

    copies: Sequence[str] = ()
    live: Sequence[str] = ()
    owners: Sequence[str] = ()

    def __bool__(self) -> bool:
        """Whether there is any."""
        return bool(self.copies or self.live or self.owners)


def _read(session: Session, options: ParseOptions) -> ParsedStack:
    """Read every deployment of the working folder.

    Raises:
        RepoError: There is no code, or a part of it cannot be read.
    """
    before = session.stack(session.tip) if session.tip is not None else None
    flags = Flags(options, session.project.paths)
    reading: Reading = read_system(session.repo, session.project, flags, before=before)
    if reading.failures:
        first = reading.failures[0]
        msg = f"{first.where}: {first.message}"
        raise RepoError(msg, hint="Fix it first; stackweight scan lists everything like it.")
    if reading.stack is None:
        raise nothing_here(session.repo.root)
    return reading.stack


def _entry(project: Project, stack: ParsedStack, name: str) -> DeploymentEntry:
    """Return what the project keeps about a deployment, starting to keep it if needed.

    Raises:
        AnswerError: No deployment has that name.
    """
    found = project.entry(name)
    if found is not None:
        return found
    there = next((d for d in stack.deployments if d.name == name), None)
    if there is None:
        known = join(d.name for d in stack.deployments)
        msg = f"no deployment is called {name}; there are {known}"
        raise AnswerError(msg)
    # The order of the list is the order of the deployments, so all of them are listed.
    for d in stack.deployments:
        if project.entry(d.name) is None:
            project.deployments.append(DeploymentEntry(d.name, d.root, d.framework))
    return next(e for e in project.deployments if e.name == name)


def _decide(session: Session, stack: ParsedStack, decided: Decisions) -> list[str]:
    """Keep what the options settle, and return a line for each."""
    project, lines = session.project, []
    guesses = {s.name: s.copy_of for s in suggest_copies(stack)}
    for name in decided.copies:
        entry = _entry(project, stack, name)
        entry.role, entry.copy_of = "copy", entry.copy_of or guesses.get(name)
        lines.append(f"{name} is a copy: it gets a total of its own.")
    for name in decided.live:
        entry = _entry(project, stack, name)
        entry.role, entry.copy_of = "live", None
        lines.append(f"{name} is part of the live system.")
    live = [d.name for d in stack.deployments if d.name not in _copies(project)]
    if not live:
        msg = "every deployment would be a copy, so there would be no live system"
        raise AnswerError(msg)
    if decided.owners:
        owners = session.repo.owners()
        for text in decided.owners:
            address, name = _owner(stack, text)
            owners[address] = name
            both = f"{address} counts in each of its deployments."
            lines.append(both if name == BOTH else f"{address} counts in {name}.")
        session.repo.save_owners(owners)
    return lines


def _copies(project: Project) -> set[str]:
    return {e.name for e in project.deployments if e.role == "copy"}


def _owner(stack: ParsedStack, text: str) -> tuple[str, str]:
    address, _, name = text.rpartition("=")
    overlap = next((o for o in stack.overlaps if address in (o.address, *o.others)), None)
    if overlap is None:
        known = join(o.address for o in stack.overlaps[:5]) or "nothing"
        msg = f"--owner {text}: write ADDRESS=DEPLOYMENT; declared more than once: {known}"
        raise AnswerError(msg)
    by_address = {r.address: r.deployment for r in stack.resources}
    choices = [by_address.get(a) for a in (overlap.address, *overlap.others)]
    if name != BOTH and name not in choices:
        said = join(str(c) for c in choices)
        msg = f"--owner {text}: {address} is declared by {said}; give one of them, or {BOTH}"
        raise AnswerError(msg)
    return address, name


def _keep(session: Session, stack: ParsedStack, done: Defined, before: SystemSettings) -> bool:
    """Write what was answered into ``.stackweight``; return whether nodes were described."""
    project = session.project
    for name, role in done.settings.roles.items():
        if before.roles.get(name) != role:
            entry = _entry(project, stack, name)
            entry.role, entry.copy_of = role, done.settings.copy_of.get(name)
    _keep_clusters(project, stack, done.written.clusters)
    session.repo.save_project(project)
    if done.written.changed:
        session.repo.save_load(done.written.text, project)
    return bool(done.written.clusters)


def _keep_clusters(
    project: Project, stack: ParsedStack, clusters: Mapping[str, Mapping[str, str]]
) -> None:
    for d in stack.deployments:
        settings = clusters.get(d.root) if d.framework == "kubernetes" else None
        if settings is not None:
            entry = _entry(project, stack, d.name)
            entry.runs_on = ",".join(f"{k}={v}" for k, v in settings.items())


def define_in_project(
    folder: Path,
    options: Callable[[Session], ParseOptions],
    how: Asking,
    decided: Decisions,
) -> None:
    """Ask what is left about the project in ``folder`` and keep the answers.

    Args:
        folder: Where the command was started.
        options: Gives the parse options for the project.
        how: How to ask.
        decided: What the options settle.

    Raises:
        StackweightError: A setting or an answer cannot be used.
    """
    session, new = started(folder)
    if new:
        typer.echo(f"New project {session.project.name}, kept in {session.repo.folder}", err=True)
    given = options(session)
    stack = _read(session, given)
    if decided:
        for line in _decide(session, stack, decided):
            typer.echo(line)
        session.repo.save_project(session.project)
        tell_server(session)
        stack = _read(session, given)
        if not (define_ask.interactive() or how.yes or how.given or how.show):
            return  # a script that only wanted to settle this
    settings = settings_for(session.project, session.repo.owners())
    text = session.repo.load_yaml(session.project)
    shown = session.repo.shown(session.repo.load_path(session.project))
    done = define(stack, settings, text, how._replace(file=shown))
    if done is None:
        return
    described = _keep(session, stack, done, settings)
    if done.settings != settings:
        tell_server(session)
    if described:
        # The nodes are known now, so what runs on them has a size.
        done = done._replace(stack=_read(session, given))
    show_result(done, "stackweight push")
