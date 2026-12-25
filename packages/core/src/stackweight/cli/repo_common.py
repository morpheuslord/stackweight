"""What the history commands share: opening the project, reaching the server, ending well."""

from __future__ import annotations

import contextlib
import os
import pydoc
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.agent_config import (
    ENV_CA_BUNDLE,
    ENV_PROJECT,
    ENV_URL,
    AgentConfigError,
)
from stackweight.cli.signin import credentials_for
from stackweight.errors import StackweightError
from stackweight.repo.errors import EXIT_FAILED, EXIT_USAGE, NoRepository, RepoError
from stackweight.repo.project import Project, Repository
from stackweight.repo.remote import Remote
from stackweight.repo.store import Refs
from stackweight.repo.work import Session

__all__ = [
    "Folder",
    "Json",
    "answering",
    "connect",
    "fail",
    "interactive",
    "opened",
    "page",
    "short_step",
]

Folder = Annotated[
    Path,
    typer.Option(
        "-C",
        help="Work as if started in this folder.",
        metavar="DIR",
        exists=True,
        file_okay=False,
        show_default=False,
    ),
]
Json = Annotated[bool, typer.Option("--json", help="Print the answer as JSON.")]


def interactive() -> bool:
    """Whether somebody is there to answer a question."""
    return sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("CI")


def fail(message: str, *, hint: str | None = None, code: int = EXIT_FAILED) -> typer.Exit:
    """Print what went wrong and what helps, and return how the command ends."""
    typer.echo(f"error: {message}", err=True)
    if hint is not None:
        typer.echo(hint, err=True)
    return typer.Exit(code=code)


@contextlib.contextmanager
def answering() -> Iterator[None]:
    """End the command with a plain message when something it needs is wrong."""
    try:
        yield
    except RepoError as exc:
        raise fail(str(exc), hint=exc.hint, code=exc.exit_code) from None
    except AgentConfigError as exc:
        raise fail(str(exc), code=EXIT_USAGE) from None
    except StackweightError as exc:
        raise fail(str(exc)) from None
    except KeyboardInterrupt:
        typer.echo("\nstopped, nothing was changed", err=True)
        raise typer.Exit(code=130) from None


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
            hint = "Connect it with stackweight remote set URL, then stackweight push."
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


def page(text: str) -> None:
    """Print a long answer, through the pager on a terminal as git does."""
    lines = text.count("\n") + 1
    height = 0
    with contextlib.suppress(OSError):
        height = os.get_terminal_size().lines
    if interactive() and height and lines > height:
        os.environ.setdefault("LESS", "FRX")
        pydoc.pager(text)
    else:
        typer.echo(text)


def short_step(quiet: bool) -> Callable[[str], None]:
    """Return what tells a person what is going on while they wait, on standard error."""

    def tell(text: str) -> None:
        if not quiet and sys.stderr.isatty() and os.environ.get("TERM") != "dumb":
            sys.stderr.write(f"\r\x1b[2K{text}")
            sys.stderr.flush()

    return tell
