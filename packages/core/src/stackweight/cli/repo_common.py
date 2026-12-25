"""What the history commands share: opening the project, reaching the server, ending well."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from stackweight.cli.agent_config import (
    ENV_CA_BUNDLE,
    ENV_PROJECT,
    ENV_URL,
)
from stackweight.cli.signin import credentials_for
from stackweight.repo.errors import NoRepository, RepoError
from stackweight.repo.project import Project, Repository
from stackweight.repo.remote import Refused, Remote
from stackweight.repo.store import Refs
from stackweight.repo.work import Session

__all__ = ["connect", "opened", "short_step", "snapshots_of", "started", "with_environment"]


def how_to_change(exc: RepoError, otherwise: str) -> str:
    """Return how to get past a refused change: sign in for it, or have somebody else do it."""
    if isinstance(exc, Refused) and exc.code == "agent_key_scope_missing":
        return "Sign in for it with stackweight login --allow-changes, and run this again."
    return otherwise


def with_environment(project: Project) -> Project:
    """Return a project's settings with those a CI job gives in the environment on top."""
    url, project_id = os.environ.get(ENV_URL), os.environ.get(ENV_PROJECT)
    if url:
        project.server = url
    if project_id:
        project.project_id = project_id
    if bundle := os.environ.get(ENV_CA_BUNDLE):
        project.ca_bundle = bundle
    return project


def opened(folder: Path) -> Session:
    """Open the project a command was started in.

    Raises:
        NoRepository: There is none.
    """
    session = Session.open(folder)
    with_environment(session.project)
    return session


def started(folder: Path) -> tuple[Session, bool]:
    """Open the project a command was started in, or start one; say which."""
    repo = Repository.look(folder)
    if repo is not None:
        return opened(folder), False
    root = folder.resolve()
    if root == Path(root.anchor) or root == Path.home():
        msg = f"{root} is no place for a project"
        raise NoRepository(msg, hint="Go to the folder your infrastructure code is in.")
    repo = Repository.create(root, Project(name=root.name or "system"))
    return Session(repo, with_environment(repo.project()), Refs()), True


def connect(project: Project, *, needed: bool = True) -> Remote | None:
    """Return the project's server, or ``None`` when it has none, or this machine has no key.

    Args:
        project: The project.
        needed: Say what is missing instead of returning ``None``.

    Raises:
        RepoError: ``needed``, and there is no server or no key for it.
    """
    if project.server is None or project.project_id is None:
        if needed:
            msg = "this project is not on a server"
            hint = "Connect it with stackweight remote URL, then stackweight push."
            raise RepoError(msg, hint=hint)
        return None
    found = credentials_for(project.server)
    if found is None:
        if needed:
            msg = f"you are not signed in to {project.server}"
            raise RepoError(msg, hint=f"Sign in with stackweight login {project.server}")
        return None
    if found.known is not None:  # how the server was reached when signing in to it
        project.ca_bundle = project.ca_bundle or found.known.ca_bundle
        project.allow_http = project.allow_http or found.known.allow_http
    return Remote.of(project, found.key)


def snapshots_of(session: Session, given: Sequence[Path] = ()) -> list[Path]:
    """Return the price files to use: the ones given, or those the project has.

    Raises:
        RepoError: One of the project's is not there.
    """
    paths = list(given) or [session.repo.root / p for p in session.project.prices]
    for path in paths:
        if not path.is_file():
            msg = f"there is no price file {path}"
            raise RepoError(msg, hint="Name the ones there are with --prices.")
    return paths


def short_step(quiet: bool) -> Callable[[str], None]:
    """Return what tells a person what is going on while they wait, on standard error."""

    def tell(text: str) -> None:
        if not quiet and sys.stderr.isatty() and os.environ.get("TERM") != "dumb":
            sys.stderr.write(f"\r\x1b[2K{text}")
            sys.stderr.flush()

    return tell
