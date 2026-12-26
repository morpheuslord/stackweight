"""``stackweight login``, ``logout`` and ``whoami``: the servers this machine is signed in to."""

from __future__ import annotations

import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Annotated, Final
from urllib.parse import urlsplit

import typer

from stackweight.cli.agent_client import AgentError
from stackweight.cli.agent_config import (
    ENV_CA_BUNDLE,
    ENV_URL,
    AgentConfig,
    AgentConfigError,
    check_key_format,
)
from stackweight.cli.repo_basics import Folder, answering, fail
from stackweight.cli.signin import (
    CHANGES,
    SignedIn,
    as_json,
    config_for,
    credentials_for,
    default_server,
    forget,
    has_keyring,
    own_key_file,
    plain_url,
    remember_key,
    servers,
)
from stackweight.cli.signin_flow import KeyOwner, SignInServer, machine_name
from stackweight.repo.errors import EXIT_SERVER, EXIT_USAGE
from stackweight.repo.project import Repository

__all__ = ["login_cmd", "logout_cmd", "whoami_cmd"]

_CODE: Final = re.compile(r"[A-Z0-9]{2,12}(?:-[A-Z0-9]{2,12}){0,3}")
_MAY: Final = {
    "scan.submit": "push scans",
    "results.read": "read results",
    "scans.manage": "rename and delete scans",
    "history.write": "change branches and tags",
    CHANGES: "change projects",
}

Server = Annotated[
    str | None,
    typer.Argument(
        help="The server's address, such as https://sw.example.com. Without it, the project's "
        "server, or the one signed in to last.",
        show_default=False,
        metavar="[URL]",
    ),
]


def interactive() -> bool:
    """Whether somebody can answer."""
    return sys.stdin.isatty() and not os.environ.get("CI")


def _which(url: str | None, folder: Path) -> str:
    """Return the server a command is about.

    Raises:
        AgentConfigError: Nothing says which.
    """
    if url is None:
        repo = Repository.look(folder)
        own = repo.project().server if repo is not None else None
        url = os.environ.get(ENV_URL) or own or default_server()
    if url is None:
        msg = "which server? Give its address: stackweight login https://sw.example.com"
        raise AgentConfigError(msg)
    return plain_url(url)


def _can_open() -> bool:
    """Whether opening a browser here shows a person a window."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("CI"):
        return False
    if sys.platform in ("darwin", "win32"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _open(verify_url: str, server: str) -> bool:
    """Open the page the server names, if it is the same server; return whether it did."""
    page, home = urlsplit(verify_url), urlsplit(server)
    if (page.scheme, page.hostname) != (home.scheme, home.hostname) or not _can_open():
        return False
    try:
        return webbrowser.open(verify_url)
    except webbrowser.Error:
        return False


def _where_to_keep(url: str, given: Path | None) -> str | None:
    """Return the file to keep the key in, or ``None`` for the keyring.

    Raises:
        AgentConfigError: There is no keyring and nobody said that a file is fine.
    """
    if given is not None:
        return str(given.expanduser().absolute())
    if has_keyring():
        return None
    path = own_key_file(url)
    if interactive() and typer.confirm(
        f"This machine has no keyring. Keep the key in a file that only you can read ({path})?",
        err=True,
    ):
        return str(path)
    msg = (
        "this machine has no keyring to keep the key in. To keep it in a file that only you can "
        f"read, add --key-file {path}. In CI, set STACKWEIGHT_AGENT_KEY instead"
    )
    raise AgentConfigError(msg)


def _with_code(
    server: SignInServer, url: str, name: str, *, browser: bool, changes: bool
) -> tuple[str, KeyOwner]:
    """Sign in through the web app and return the key and whose it is."""
    codes = server.start(name, changes=changes)
    if not _CODE.fullmatch(codes.user_code) or not codes.verify_url.isprintable():
        msg = "the server's answer was not understood"
        raise AgentError(msg)
    opened = browser and _open(codes.verify_url, url)
    where = f"The page {codes.verify_url} is open." if opened else f"Open {codes.verify_url}"
    typer.echo(f"{where}\nType this code there:   {codes.user_code}", err=True)
    issued = server.wait(codes)
    return issued.key, KeyOwner(
        user=issued.user,
        key_id=issued.key_id,
        key_name=name,
        expires_at=issued.expires_at,
        scopes=issued.scopes,
    )


def _with_key(server: SignInServer) -> tuple[str, KeyOwner]:
    """Take a key that was made in the web app: typed without showing it, or from a pipe."""
    if sys.stdin.isatty():
        key = str(typer.prompt("Key", hide_input=True, err=True)).strip()
    else:
        key = sys.stdin.readline(4096).strip()
    check_key_format(key)
    return key, server.owner(key)


def login_cmd(
    url: Server = None,
    code: Annotated[
        bool,
        typer.Option(
            "--code",
            help="Don't open a browser here. Type the code on your phone or another computer.",
        ),
    ] = False,
    key: Annotated[
        bool,
        typer.Option(
            "--key",
            help="Sign in with a key made in the web app. It is asked for without showing it, or "
            "read from standard input.",
        ),
    ] = False,
    allow_changes: Annotated[
        bool,
        typer.Option(
            "--allow-changes",
            help="Also ask to change projects from here: their name, settings and deployments, and "
            "which scan is live. The page has a box for it, and your role has to allow it.",
        ),
    ] = False,
    key_file: Annotated[
        Path | None,
        typer.Option(
            "--key-file",
            help="Keep the key in this file, readable by you only, instead of the keyring.",
            metavar="FILE",
            dir_okay=False,
            show_default=False,
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(
            "--name",
            help="What the web app calls this machine. Its host name when not given.",
            show_default=False,
        ),
    ] = None,
    ca_bundle: Annotated[
        Path | None,
        typer.Option(
            "--ca-bundle",
            help="PEM file of certificate authorities to trust, for a private CA.",
            exists=True,
            dir_okay=False,
            show_default=False,
        ),
    ] = None,
    allow_http: Annotated[
        bool,
        typer.Option("--allow-http", help="Allow http:// for a server on this machine."),
    ] = False,
    folder: Folder = Path(),
) -> None:
    """Sign in to a server, in the browser or with a short code.

    The page it opens asks for the code shown here, so nobody can be sent a link that lets a
    stranger's terminal in. The key it gets is kept in the system's keyring and is never shown.
    """
    with answering():
        if key and allow_changes:
            msg = "a key made in the web app can't change projects; leave out --key"
            raise AgentConfigError(msg)
        chosen = _which(url, folder)
        bundle = str(ca_bundle.absolute()) if ca_bundle else os.environ.get(ENV_CA_BUNDLE)
        config = config_for(chosen, ca_bundle=bundle, allow_http=allow_http)
        kept_in = _where_to_keep(chosen, key_file)
        before = _known_key(chosen)
        try:
            with SignInServer(config) as server:
                called = " ".join((name or machine_name()).split())[:100] or "a terminal"
                found, owner = (
                    _with_key(server)
                    if key
                    else _with_code(server, chosen, called, browser=not code, changes=allow_changes)
                )
                known = SignedIn(
                    kind="person" if owner.user is not None else "project",
                    user=owner.user,
                    project_name=owner.project_name,
                    key_id=owner.key_id,
                    key_name=owner.key_name,
                    expires_at=owner.expires_at,
                    ca_bundle=bundle,
                    allow_http=allow_http,
                    key_file=kept_in,
                )
                _keep(server, chosen, found, known)
                _end_old(server, before, found)
        except AgentError as exc:
            raise fail(str(exc), code=EXIT_SERVER) from None
        except KeyboardInterrupt:
            typer.echo("\nstopped, nobody was signed in", err=True)
            raise typer.Exit(code=130) from None
    typer.echo(f"Signed in as {known.called}." if known.user else _for_project(known))
    if allow_changes:
        _tell_changes(allowed=CHANGES in owner.scopes)


def _tell_changes(*, allowed: bool) -> None:
    if allowed:
        typer.echo("This terminal may change projects, where you may.")
        return
    typer.echo(
        "note: it may not change projects. The box for that was left empty in the browser, or "
        "your role doesn't allow it.",
        err=True,
    )


def _for_project(known: SignedIn) -> str:
    return f"Signed in with a key for the project {known.called}."


def _keep(server: SignInServer, url: str, key: str, known: SignedIn) -> None:
    """Keep the key; one that cannot be kept is ended, so that none is left without an owner."""
    try:
        remember_key(url, key, known)
    except AgentConfigError as exc:
        _end_old(server, (key, known), None)
        hint = f"{exc}. Keep it in a file instead: --key-file {own_key_file(url)}"
        raise AgentConfigError(hint) from None


def _known_key(url: str) -> tuple[str, SignedIn] | None:
    """Return the key that signing in again replaces, when it is one this program got."""
    known = servers().servers.get(url)
    if known is None:
        return None
    try:
        found = credentials_for(url)
    except AgentConfigError:
        return None
    return (found.key, known) if found is not None and found.known is not None else None


def _end_old(server: SignInServer, old: tuple[str, SignedIn] | None, new: str | None) -> None:
    """End a person's earlier key from this machine; a project's key may be used elsewhere."""
    if old is None or old[0] == new or old[1].kind != "person" or old[1].key_id is None:
        return
    try:
        server.end(old[0], old[1].key_id)
    except AgentError:
        return  # it ends by itself, and the account page lists it


def _config(url: str, known: SignedIn | None) -> AgentConfig:
    """Return how to reach a server that was signed in to, with what was said then."""
    bundle = os.environ.get(ENV_CA_BUNDLE) or (known.ca_bundle if known is not None else None)
    return config_for(url, ca_bundle=bundle, allow_http=known is not None and known.allow_http)


def logout_cmd(
    url: Server = None,
    everywhere: Annotated[
        bool, typer.Option("--all", help="Sign out of every server.", show_default=False)
    ] = False,
    folder: Folder = Path(),
) -> None:
    """Sign out: the key is removed from this machine and stops working on the server.

    A project's key is only removed from this machine, since a CI job may use the same one.
    """
    with answering():
        chosen = list(servers().servers) if everywhere else [_which(url, folder)]
        if not chosen:
            typer.echo("You aren't signed in anywhere.")
        for one in chosen:
            _sign_out(one)


def _sign_out(url: str) -> None:
    known = servers().servers.get(url)
    key: str | None = None
    try:
        found = credentials_for(url)
        # A key of the environment is not this machine's to end.
        key = found.key if found is not None and not found.source.startswith("env") else None
    except AgentConfigError:
        key = None
    if known is None and key is None:
        typer.echo(f"You aren't signed in to {url}.")
        return
    problem = None
    if key is not None and known is not None and known.kind == "person" and known.key_id:
        try:
            with SignInServer(_config(url, known)) as server:
                server.end(key, known.key_id)
        except (AgentError, AgentConfigError) as exc:
            problem = str(exc)
    forget(url)
    typer.echo(f"Signed out of {url}.")
    if problem is not None and known is not None:
        until = f" until {known.expires_at:%Y-%m-%d}" if known.expires_at else ""
        typer.echo(
            f"note: {problem}. The key {known.key_name or ''} is gone from this machine and still "
            f"works{until}; take it back on your account page in the web app.",
            err=True,
        )


def whoami_cmd(
    url: Server = None,
    everywhere: Annotated[
        bool, typer.Option("--all", help="List every server you are signed in to.")
    ] = False,
    as_json_: Annotated[bool, typer.Option("--json", help="Print the answer as JSON.")] = False,
    folder: Folder = Path(),
) -> None:
    """Show who you are signed in as, and ask the server whether the key still works."""
    with answering():
        if everywhere:
            _list()
            return
        chosen = _which(url, folder)
        found = credentials_for(chosen)
        if found is None:
            raise fail(
                f"you are not signed in to {chosen}",
                hint=f"Sign in with stackweight login {chosen}",
                code=EXIT_USAGE,
            )
        remembered = servers().servers.get(chosen)
        try:
            with SignInServer(_config(chosen, remembered)) as server:
                owner = server.owner(found.key)
        except AgentError as exc:
            hint = f"Sign in again with stackweight login {chosen}" if exc.status == 401 else None
            raise fail(str(exc), hint=hint, code=EXIT_SERVER) from None
        now = SignedIn(
            kind="person" if owner.user is not None else "project",
            **owner.model_dump(exclude={"scopes", "project_id"}),
        )
        if as_json_:
            typer.echo(as_json(chosen, now, found.source))
            return
        typer.echo(now.called if now.user else f"The project {now.called}")
        typer.echo(f"  Server   {chosen}")
        typer.echo(f"  Key      {owner.key_name}, until {owner.expires_at:%Y-%m-%d}")
        typer.echo(f"  Kept in  {found.source}")
        typer.echo(f"  May      {', '.join(_MAY.get(s, s) for s in owner.scopes)}")


def _list() -> None:
    found = servers()
    if not found.servers:
        typer.echo("You aren't signed in anywhere.")
    for url, known in found.servers.items():
        ends = f", until {known.expires_at:%Y-%m-%d}" if known.expires_at else ""
        over = " (ended)" if known.over else ""
        typer.echo(f"{url}   {known.called}{ends}{over}")
