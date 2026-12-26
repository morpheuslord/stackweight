"""``stackweight project``: what the project is called, its deployments and its load versions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.cli.repo_basics import Folder, Json, answering, framework, table
from stackweight.cli.repo_common import how_to_change, opened
from stackweight.cli.repo_text import holds_words, place
from stackweight.cli.signin import credentials_for
from stackweight.history.words import join, money, number
from stackweight.repo.errors import EXIT_USAGE, RefNotFound, RepoError
from stackweight.repo.project import DeploymentEntry, Project
from stackweight.repo.remote import Refused
from stackweight.repo.settings_remote import LoadVersion, SettingsRemote, send_settings
from stackweight.repo.work import Session

__all__ = ["connect_settings", "project_app", "tell_server"]

_FORBIDDEN: Final = 403

project_app = typer.Typer(
    help="Change what the project is called, its deployments and its load versions.",
    no_args_is_help=True,
)


def connect_settings(project: Project, *, needed: bool = False) -> SettingsRemote | None:
    """Return the project's server, or ``None`` when there is none or no key for it.

    Raises:
        RepoError: ``needed``, and there is no server or no key.
    """
    if project.server is None or project.project_id is None:
        if needed:
            msg = "this project is not on a server"
            raise RepoError(msg)
        return None
    found = credentials_for(project.server)
    if found is None:
        if needed:
            msg = f"you are not signed in to {project.server}"
            raise RepoError(msg, hint=f"Sign in with stackweight login {project.server}")
        return None
    if found.known is not None:
        project.ca_bundle = project.ca_bundle or found.known.ca_bundle
        project.allow_http = project.allow_http or found.known.allow_http
    return SettingsRemote.of(project, found.key)


def tell_server(session: Session) -> None:
    """Tell the server what was decided about the deployments, as far as it lets this key.

    What is decided here is kept in the project's files either way, so nothing is lost when the
    server cannot be told.
    """
    remote = connect_settings(session.project)
    if remote is None:
        return
    try:
        with remote:
            if send_settings(session.repo, remote):
                typer.echo("The server knows it too.")
    except RepoError as exc:
        why = str(exc).rstrip(".")
        typer.echo(f"note: the server was not told: {why}. It is kept here.", err=True)
        if getattr(exc, "status", None) == 403:
            maintainer = "A maintainer can make the same change in the web app, under Deployments."
            typer.echo(how_to_change(exc, maintainer), err=True)


# -- showing it --------------------------------------------------------------------------------


@project_app.command("show")
def show_cmd(as_json_: Json = False, folder: Folder = Path()) -> None:
    """Show the project's name, its server and its deployments, as kept in .stackweight."""
    with answering():
        session = opened(folder)
        project = session.project
        if as_json_:
            data = {
                "name": project.name,
                "server": project.server,
                "project_id": project.project_id,
                "branch": session.refs.head,
                "deployments": [
                    {
                        "name": d.name,
                        "root": d.root,
                        "framework": d.framework,
                        "role": d.role or "live",
                        "copy_of": d.copy_of,
                        "cluster": d.cluster,
                        "runs_on": d.runs_on,
                    }
                    for d in project.deployments
                ],
                "owners": session.repo.owners(),
            }
            typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
            return
        typer.echo(project.name)
        typer.echo(f"  Server   {project.server or 'none, it works on this machine alone'}")
        typer.echo(f"  Branch   {session.refs.head}")
        rows = [_row(d) for d in project.deployments]
        if rows:
            typer.echo("  Deployments, the base first")
            for line in table(rows):
                typer.echo(f"  {line}")
        for address, owner in session.repo.owners().items():
            typer.echo(f"  {address} counts in {owner}")


def _row(entry: DeploymentEntry) -> tuple[str, ...]:
    role = "live"
    if entry.role == "copy":
        role = f"a copy of {entry.copy_of}" if entry.copy_of else "a copy"
    kind = framework(entry.framework) if entry.framework else ""
    return entry.name, kind, place(entry.root), role, entry.cluster or entry.runs_on or ""


# -- changing it -------------------------------------------------------------------------------


@project_app.command("rename")
def rename_cmd(
    name: Annotated[str, typer.Argument(help="The new name.")], folder: Folder = Path()
) -> None:
    """Give the project another name, here and on its server. Its address stays the same."""
    with answering():
        new = " ".join(name.split())
        if not new or len(new) > 200 or not new.isprintable():
            msg = "the name has to be text of 1 to 200 characters"
            raise RepoError(msg)
        session = opened(folder)
        remote = connect_settings(session.project)
        if remote is not None:
            with remote:
                try:
                    remote.rename_project(new)
                except Refused as exc:
                    if exc.status != _FORBIDDEN:
                        raise
                    maintainer = "A maintainer can rename it in the web app, under Settings."
                    hint = how_to_change(exc, maintainer)
                    raise Refused(
                        str(exc), status=exc.status, problem=exc.problem, hint=hint
                    ) from None
        project = session.repo.project()
        old, project.name = project.name, new
        session.repo.save_project(project)
        typer.echo(f"{old} is called {new} now.")


def _found(project: Project, name: str) -> DeploymentEntry:
    entry = project.entry(name)
    if entry is None:
        known = join(d.name for d in project.deployments) or "none yet; run stackweight scan first"
        msg = f"no deployment is called {name} (there are: {known})"
        raise RefNotFound(msg)
    return entry


@project_app.command("deployment")
def deployment_cmd(
    name: Annotated[str, typer.Argument(help="The deployment.")],
    rename: Annotated[
        str | None, typer.Option("--rename", help="Call it this.", show_default=False)
    ] = None,
    copy: Annotated[
        bool, typer.Option("--copy", help="It is a test or staging copy, with its own total.")
    ] = False,
    copy_of: Annotated[
        str | None,
        typer.Option("--copy-of", help="It is a copy of this one deployment.", show_default=False),
    ] = None,
    live: Annotated[bool, typer.Option("--live", help="It is a part of the live system.")] = False,
    cluster: Annotated[
        str | None,
        typer.Option(
            "--cluster",
            help="The cluster it runs on: an address in the system, or eks, aks, gke or "
            "self_managed. Empty takes it back.",
            show_default=False,
        ),
    ] = None,
    first: Annotated[
        bool,
        typer.Option("--first", help="Make it the base: what others declare as well counts here."),
    ] = False,
    folder: Folder = Path(),
) -> None:
    """Change one deployment: its name, whether it is a copy, its cluster, or its place.

    The change is kept in .stackweight and told to the server. It takes effect with the next
    scan; nothing that was recorded changes.
    """
    with answering():
        if live and (copy or copy_of):
            msg = "a deployment is live or a copy, not both"
            raise RepoError(msg)
        session = opened(folder)
        project = session.repo.project()
        entry = _found(project, name)
        if not any((rename, copy, copy_of, live, cluster is not None, first)):
            typer.echo("  ".join(part for part in _row(entry) if part))
            return
        said = _change(project, entry, rename=rename, copy=copy, copy_of=copy_of, live=live)
        if cluster is not None:
            entry.cluster = cluster or None
            said.append(f"runs on {cluster}" if cluster else "has no cluster of its own")
        if first:
            project.deployments.remove(entry)
            project.deployments.insert(0, entry)
            said.append("is the base")
        session.repo.save_project(project)
        session.project.deployments = project.deployments
        typer.echo(f"{name} {join(said)} now.")
        tell_server(session)


def _change(
    project: Project,
    entry: DeploymentEntry,
    *,
    rename: str | None,
    copy: bool,
    copy_of: str | None,
    live: bool,
) -> list[str]:
    """Change a deployment's role and name, and return what to say about it."""
    said = []
    if copy or copy_of:
        if copy_of is not None and _found(project, copy_of) is entry:
            msg = "a deployment can't be a copy of itself"
            raise RepoError(msg)
        others = [d for d in project.deployments if d is not entry and d.role != "copy"]
        if not others:
            msg = f"{entry.name} is the only live deployment; there would be no live system"
            raise RepoError(msg)
        entry.role, entry.copy_of = "copy", copy_of or entry.copy_of
        said.append(f"is a copy of {entry.copy_of}" if entry.copy_of else "is a copy")
    if live:
        entry.role, entry.copy_of = "live", None
        said.append("is part of the live system")
    if rename is not None:
        new = rename.strip()
        if not new or not all(c.isalnum() or c in "-_." for c in new) or len(new) > 60:
            msg = f"{rename!r} is no name for a deployment; use letters, digits, - and _"
            raise RepoError(msg)
        if project.entry(new) is not None:
            msg = f"there is a deployment called {new} already"
            raise RepoError(msg)
        for other in project.deployments:
            if other.copy_of == entry.name:
                other.copy_of = new
        entry.name = new
        said.append(f"is called {new}")
    return said


# -- the load ----------------------------------------------------------------------------------


def _load_row(version: LoadVersion) -> tuple[str, ...]:
    author = version.author.name if version.author is not None else ""
    used = join(f"#{s.number}" for s in version.used_by[-3:])
    more = len(version.used_by) - 3
    price = "" if version.delta_usd is None else _signed(version.delta_usd)
    held = holds_words(None, version.holds_after) if version.holds_after is not None else None
    return (
        f"load@{version.version}",
        (version.message or "").splitlines()[0][:60] if version.message else "",
        price,
        f"holds {held}" if held else "",
        author,
        f"{version.at:%Y-%m-%d}",
        f"used by {used}{f' and {number(more)} more' if more > 0 else ''}" if used else "",
        "in use" if version.in_use else "",
    )


def _signed(text: str) -> str:
    from decimal import Decimal

    return money(Decimal(text), signed=True)


@project_app.command("load")
def load_versions_cmd(
    restore: Annotated[
        int | None,
        typer.Option(
            "--restore",
            help="Bring this version back into your load file. The next push records it as the "
            "newest.",
            metavar="N",
            min=1,
            show_default=False,
        ),
    ] = None,
    as_json_: Json = False,
    folder: Folder = Path(),
) -> None:
    """List the versions of the load, with what each did to the price; or bring one back.

    Compare two of them with stackweight diff load@3 load@4.
    """
    with answering():
        session = opened(folder)
        remote = connect_settings(session.project, needed=True)
        if remote is None:  # pragma: no cover - it says what is missing
            raise typer.Exit(code=EXIT_USAGE)
        with remote:
            versions = remote.load_versions()
            if restore is not None:
                _restore(session, remote, versions, restore)
                return
        if as_json_:
            typer.echo(json.dumps([v.model_dump(mode="json") for v in versions], indent=2))
            return
        if not versions:
            typer.echo("There is no load on the server yet. Make one with stackweight define.")
        for line in table([_load_row(v) for v in versions]):
            typer.echo(line.strip())


def _restore(
    session: Session, remote: SettingsRemote, versions: list[LoadVersion], number_: int
) -> None:
    found = next((v for v in versions if v.version == number_), None)
    if found is None:
        known = f"1 to {versions[0].version}" if versions else "none"
        msg = f"there is no load@{number_} (there are: {known})"
        raise RefNotFound(msg)
    text = remote.load_text(found)
    if session.repo.load_yaml(session.project) == text:
        typer.echo(f"Your load is the same as load@{number_} already.")
        return
    path = session.repo.save_load(text, session.project)
    shown = session.repo.shown(path)
    typer.echo(f"{shown} is load@{number_} again.   Next: stackweight push")
