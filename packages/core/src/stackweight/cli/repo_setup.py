"""``init``, ``clone``, ``fetch``, ``pull``, ``remote`` and ``config``: a project and its server."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Final, Literal

import typer

from stackweight.cli.progress_line import Quiet
from stackweight.cli.repo_basics import Folder, Json, answering, fail, say, table
from stackweight.cli.repo_common import connect, opened, short_step, started, with_environment
from stackweight.cli.signin import credentials_for, default_server
from stackweight.errors import StackweightError
from stackweight.history.plain import count_word, join
from stackweight.repo.errors import EXIT_USAGE, BadProject, RefNotFound, RepoError
from stackweight.repo.files_index import code_files
from stackweight.repo.graph import title
from stackweight.repo.project import FOLDER, Project, Repository, slug
from stackweight.repo.reading import Flags, read_system
from stackweight.repo.remote import Remote, RemoteProject
from stackweight.repo.saving import everything
from stackweight.repo.sync import DEPTH, Fetched, Pulled, fetch, pull, take_settings
from stackweight.repo.work import Session

__all__ = ["clone_cmd", "config_cmd", "fetch_cmd", "init_cmd", "pull_cmd", "remote_cmd"]

AllowHttp = Annotated[
    bool,
    typer.Option("--allow-http", help="Allow http:// for a server on this machine."),
]
CaBundle = Annotated[
    Path | None,
    typer.Option(
        "--ca-bundle",
        help="PEM file of certificate authorities to trust, for a private CA.",
        exists=True,
        dir_okay=False,
    ),
]


def _progress(tell: Callable[[str], None]) -> Callable[[int, int], None]:
    def show(done: int, total: int) -> None:
        tell(f"Getting scan {done + 1} of {total}")

    return show


# -- which project -----------------------------------------------------------------------------


def _match(projects: list[RemoteProject], text: str) -> RemoteProject | None:
    """Return the project an id, a short name, ``org/name`` or its page's address means."""
    wanted = text.rstrip("/").lower()
    parts = wanted.partition("://")[2].split("/")
    if "p" in parts[1:-1]:  # https://host/ORG/p/PROJECT/...
        at = parts.index("p", 1)
        wanted = f"{parts[at - 1]}/{parts[at + 1]}"
    found = [
        p
        for p in projects
        if wanted in (p.id, p.slug.lower(), p.name.lower(), f"{p.org.slug}/{p.slug}".lower())
    ]
    if len(found) > 1:
        names = join(f"{p.org.slug}/{p.slug}" for p in found)
        raise RepoError(f"{text} could be {names}", hint="Give the organisation too.")
    return found[0] if found else None


def _signed_in(project: Project) -> Remote:
    """Return the client for a server, before the project on it is known."""
    if project.server is None:
        msg = "say which server"
        raise BadProject(msg, hint="Give it with --server, or sign in first: stackweight login URL")
    found = credentials_for(project.server)
    if found is None:
        msg = f"you are not signed in to {project.server}"
        raise RepoError(msg, hint=f"Sign in with stackweight login {project.server}")
    if found.known is not None:  # how it was reached then; not kept in the project's file
        project = replace(
            project,
            ca_bundle=project.ca_bundle or found.known.ca_bundle,
            allow_http=project.allow_http or found.known.allow_http,
        )
    return Remote.of(project, found.key)


def _choose(remote: Remote, text: str | None, name: str, *, create: bool) -> RemoteProject:
    """Return the project on the server a folder is to be connected to."""
    who = remote.who()
    projects = remote.projects()
    if text is None and who.project_id is not None:
        only = _match(projects, who.project_id)
        if only is not None:
            return only
    wanted = text or slug(name)
    found = _match(projects, wanted)
    if found is not None:
        return found
    if create and who.user is not None:
        made = remote.new_project(name if text is None else text, slug(wanted))
        say(f"Made the project {made.org.slug}/{made.slug} on the server.")
        return made
    listed = ", ".join(f"{p.org.slug}/{p.slug}" for p in projects[:10]) or "none"
    msg = f"there is no project {wanted} you can use (there are: {listed})"
    raise RefNotFound(msg)


# -- init and clone ----------------------------------------------------------------------------


def init_cmd(
    directory: Annotated[Path, typer.Argument(help="The folder your code is in.")] = Path(),
    name: Annotated[
        str | None, typer.Option("--name", help="What to call the project.", show_default=False)
    ] = None,
) -> None:
    """Start a project in this folder: a .stackweight folder beside the code.

    It needs no server and no account. Running it again changes nothing.
    """
    with answering():
        if not directory.is_dir():
            raise fail(f"there is no folder {directory}", code=EXIT_USAGE)
        root = directory.resolve()
        repo = Repository(root)
        if repo.project_path.is_file():
            say(f"{repo.project().name} is here already, in {repo.folder}")
            return
        project = Project(name=name or root.name or "system")
        repo = Repository.create(root, project)
    say(f"New project {project.name}, kept in {repo.folder}")
    say("Next: stackweight scan")


def clone_cmd(
    project: Annotated[
        str, typer.Argument(help="The project: its short name, ORG/NAME, id or page address.")
    ],
    directory: Annotated[
        Path, typer.Argument(help="The folder your code is in.", file_okay=False)
    ] = Path(),
    server: Annotated[
        str | None,
        typer.Option("--server", help="The server, when you use several.", show_default=False),
    ] = None,
    depth: Annotated[
        int,
        typer.Option("--depth", help="Most scans to get the first time, the newest ones.", min=1),
    ] = DEPTH,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = False,
    quiet: Quiet = False,
) -> None:
    """Connect this folder to a project on a server and get its scans.

    Your code is not touched and none is downloaded: the server has only what scans found in it.
    """
    with answering():
        directory.mkdir(parents=True, exist_ok=True)
        repo = Repository(directory.resolve())
        settings = repo.project() if repo.project_path.is_file() else Project()
        with_environment(settings)
        settings.server = server or settings.server or default_server()
        settings.ca_bundle = str(ca_bundle.resolve()) if ca_bundle else settings.ca_bundle
        settings.allow_http = allow_http or settings.allow_http
        if repo.store.exists() and repo.store.refs().tip is not None:
            msg = f"{repo.root} has scans of its own"
            raise RepoError(msg, hint="Connect it with stackweight remote URL instead.")
        with _signed_in(settings) as remote:
            found = _choose(remote, project, project, create=False)
        settings.name, settings.slug, settings.project_id = found.name, found.slug, found.id
        repo = Repository.create(repo.root, settings)
        session = Session(repo, settings, repo.store.refs())
        got = _get(session, {}, quiet=quiet, depth=depth)
        _elsewhere(session)
    refs = session.refs
    at = f"at {title(refs, refs.tip)}" if refs.tip is not None else "with no scan yet"
    say(f"This folder is {found.slug} now, on {refs.head} {at}.")
    if got.fetched.left:
        say(f"{got.fetched.left} older ones stay on the server. Get more with --depth.")
    others = session.repo.project().elsewhere
    if others:
        them = "it" if len(others) == 1 else "them"
        say(f"{join(others)}: the code isn't in this folder. A push from here leaves {them} as is.")
    say("Next: stackweight scan")


def _elsewhere(session: Session) -> None:
    """Note which deployments have their code in another folder, so a push keeps them."""
    tip = session.refs.tip
    project = session.repo.project()
    files = [f for f in code_files(session.repo, project) if not f.startswith(FOLDER)]
    if tip is None or not files:
        return  # the code is still to come, so nothing can be said about it
    root = session.repo.root
    parts = session.store.commit(tip).parts
    project.elsewhere = [p.name for p in parts if not (root / p.root).exists()]
    if project.elsewhere:
        # Code that was uploaded was in a folder of its own, and can be right here.
        with contextlib.suppress(StackweightError):
            read_system(
                session.repo, project, Flags(), before=session.stack(session.store.commit(tip))
            )
    session.repo.save_project(project)


# -- fetch and pull ----------------------------------------------------------------------------


def _get(
    session: Session,
    choices: dict[str, Literal["ours", "theirs"]],
    *,
    quiet: bool,
    depth: int = DEPTH,
) -> Pulled:
    """Fetch, and bring the present branch up to date."""
    remote = connect(session.project)
    if remote is None:  # pragma: no cover - connect says what is missing
        raise RepoError("this project is not on a server")
    tell = short_step(quiet)
    try:
        with remote, session.store.changing() as refs:
            session.refs = refs
            got = fetch(session.store, refs, remote, depth=depth, progress=_progress(tell))
            session.store.save(refs)
            empty = refs.head not in refs.server and refs.tip is None
            out = Pulled(got, None, None) if empty else pull(session.repo, refs, got, choices)
            take_settings(session.repo, remote)
    finally:
        tell("")
    return out


def _fetched_lines(session: Session, got: Fetched) -> list[str]:
    refs = session.refs
    rows = []
    for name in got.branches:
        tip = refs.server[name]
        commit = session.store.commit(tip)
        rows.append((name, title(refs, tip), commit.message.splitlines()[0], commit.author))
    lines = table(rows)
    lines += [f"  {name} was deleted on the server" for name in got.deleted]
    return lines


def fetch_cmd(
    depth: Annotated[
        int,
        typer.Option("--depth", help="Most scans to get the first time, the newest ones.", min=1),
    ] = DEPTH,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Get what others pushed, without changing the branch you are on."""
    with answering():
        session = opened(folder)
        remote = connect(session.project)
        tell = short_step(quiet)
        try:
            if remote is None:  # pragma: no cover - connect says what is missing
                return
            with remote, session.store.changing() as refs:
                session.refs = refs
                got = fetch(session.store, refs, remote, depth=depth, progress=_progress(tell))
        finally:
            tell("")
        for text in _fetched_lines(session, got) or ["Nothing new."]:
            say(text)


def pull_cmd(
    ours: Annotated[
        bool, typer.Option("--ours", help="Where both changed the same deployment, keep yours.")
    ] = False,
    theirs: Annotated[
        bool, typer.Option("--theirs", help="Where both changed the same, take the server's.")
    ] = False,
    depth: Annotated[
        int,
        typer.Option("--depth", help="Most scans to get the first time, the newest ones.", min=1),
    ] = DEPTH,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Get what others pushed and bring this branch up to date.

    Scans you made and didn't push yet go on top of theirs. Your code is not touched: use git
    for that.
    """
    with answering():
        if ours and theirs:
            raise fail("give --ours or --theirs, not both", code=EXIT_USAGE)
        session = opened(folder)
        choices: dict[str, Literal["ours", "theirs"]] = {}
        if ours or theirs:
            choices = _Everything("ours" if ours else "theirs")
        got = _get(session, choices, quiet=quiet, depth=depth)
        refs = session.refs
        if got.before == got.after:
            say(f"{refs.head} is up to date.")
        elif got.after is not None:
            commit = session.store.commit(refs.server[refs.head])
            said = commit.message.splitlines()[0]
            say(f"{refs.head} is at {title(refs, commit.id)} now: {said}, by {commit.author}")
            say("Your code is left as it is. Get the newest code with git before you push.")
        if got.moved:
            count = count_word(len(got.moved), "scan")
            say(f"{count} of yours on top of it. Send with stackweight push.")
        if got.load == "updated":
            say("The load file is updated too.")
        elif got.load == "kept":
            say(
                "The load changed on the server and in your file. Yours is left as it is; "
                "see both with stackweight diff."
            )
        others = [n for n in got.fetched.branches if n != refs.head]
        if others:
            say(f"Also new on the server: {join(others)}.")


class _Everything(dict[str, Literal["ours", "theirs"]]):
    """The same side for whatever is asked."""

    def __init__(self, side: Literal["ours", "theirs"]) -> None:
        super().__init__()
        self.side = side

    def get(self, _key: str, _default: object = None) -> Literal["ours", "theirs"]:
        """Return the side."""
        return self.side


# -- remote and config -------------------------------------------------------------------------


def remote_cmd(
    url: Annotated[
        str | None, typer.Argument(help="Connect the project to this server.", show_default=False)
    ] = None,
    project: Annotated[
        str | None,
        typer.Option(
            "--project",
            help="The project there; it is made when there is none and you may.",
            show_default=False,
        ),
    ] = None,
    remove: Annotated[
        bool, typer.Option("--remove", help="Disconnect it. The scans here stay.")
    ] = False,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = False,
    as_json: Json = False,
    folder: Folder = Path(),
) -> None:
    """Show the server this project is on, connect it to one, or disconnect it.

    Connecting a folder that is no project yet makes it one.
    """
    with answering():
        session, new = started(folder) if url is not None else (opened(folder), False)
        if new:
            typer.echo(
                f"New project {session.project.name}, kept in {session.repo.folder}", err=True
            )
        disk = session.repo.project()
        if remove:
            disk.server = disk.project_id = disk.slug = None
            session.repo.save_project(disk)
            with session.store.changing() as refs:
                refs.sending, refs.server = [], {}
            say("Not connected to a server any more. The scans here stay.")
            return
        if url is None and project is None:
            _show_remote(session, as_json)
            return
        disk.server = url or disk.server
        disk.ca_bundle = str(ca_bundle.resolve()) if ca_bundle else disk.ca_bundle
        disk.allow_http = allow_http or disk.allow_http
        with _signed_in(disk) as remote:
            found = _choose(remote, project, disk.name, create=True)
        disk.slug, disk.project_id = found.slug, found.id
        _connect(session, disk, found)


def _show_remote(session: Session, as_json: bool) -> None:
    project = session.project
    if as_json:
        body = {"server": project.server, "project": project.slug, "project_id": project.project_id}
        typer.echo(json.dumps(body, indent=2))
    elif project.server is None:
        say("Not connected to a server. Connect it with stackweight remote URL.")
    else:
        say(f"{project.server}  {project.slug or project.project_id or 'no project chosen'}")


def _connect(session: Session, project: Project, found: RemoteProject) -> None:
    """Join the history here with a project on a server; one of the two has to be empty."""
    session.project = project
    here = session.refs.tip is not None
    if here and found.head is not None:
        msg = f"{found.name} has scans on the server, and this folder has others"
        raise RepoError(
            msg,
            hint="Use an empty project with --project NEW-NAME, or start over here with the "
            "server's: move .stackweight/history away and run stackweight pull.",
        )
    session.repo.save_project(project)
    if here:
        with session.store.changing() as refs:
            refs.server, refs.sending = {}, everything(session.store, refs)
            for note in refs.notes.values():
                note.number = note.scan_id = note.short_id = None
        count = count_word(len(refs.sending), "scan")
        say(f"Connected to {found.org.name}/{found.name}. Send your {count} with stackweight push.")
        return
    say(f"Connected to {found.org.name}/{found.name}.")
    if found.head is not None:
        got = _get(session, {}, quiet=True)
        say(f"{count_word(len(got.fetched.scans), 'scan')} here. Next: stackweight scan")


_SETTINGS: Final = {
    "name": "What the project is called",
    "author": "Who scans made here are by",
    "load": "Where the load definition is, instead of .stackweight/load",
    "workspace": "The Terraform workspace",
    "environment": "The environment the code is read for, such as prod",
    "prices": "Price snapshot files, separated by commas",
    "var_files": "Files with values, separated by commas",
    "ignore": "Folders that are no part of the system, separated by commas",
    "paths": "The only folders to read, separated by commas",
    "elsewhere": "Deployments whose code is in another folder, separated by commas",
}


def config_cmd(
    setting: Annotated[
        str | None, typer.Argument(help="The setting to show or change.", show_default=False)
    ] = None,
    value: Annotated[str | None, typer.Argument(help="Its new value.", show_default=False)] = None,
    unset: Annotated[
        bool, typer.Option("--unset", help="Set it back to what it is without one.")
    ] = False,
    as_json: Json = False,
    folder: Folder = Path(),
) -> None:
    """Show or change this project's settings. They are in .stackweight/project."""
    with answering():
        repo = Repository.find(folder)
        project = repo.project()
        if setting is None:
            found = {name: getattr(project, name) for name in _SETTINGS}
            if as_json:
                typer.echo(json.dumps(found, indent=2, ensure_ascii=False))
                return
            rows = [(n, _shown(v), _SETTINGS[n]) for n, v in found.items()]
            for text in table(rows):
                say(text)
            return
        name = setting.replace("-", "_")
        if name not in _SETTINGS:
            raise fail(
                f"there is no setting {setting} (there are: {', '.join(_SETTINGS)})",
                code=EXIT_USAGE,
            )
        if value is None and not unset:
            say(_shown(getattr(project, name)))
            return
        blank = Project()
        given = (value or "").strip()
        if unset:
            new = getattr(blank, name)
        elif isinstance(getattr(blank, name), list):
            new = [part.strip() for part in given.split(",") if part.strip()]
        else:
            new = given
        setattr(project, name, new)
        repo.save_project(project)
        say(f"{name} is {_shown(new)} now.")


def _shown(value: object) -> str:
    if isinstance(value, list):
        return ", ".join(value) or "-"
    return str(value) if value else "-"
