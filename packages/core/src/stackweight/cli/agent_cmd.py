"""``stackweight agent``: parse a stack locally and send only the parsed result to a server."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.agent_client import (
    AgentClient,
    AgentError,
    ScanProgress,
    ScanRow,
    SubmitResult,
    encode_payload,
)
from stackweight.cli.agent_config import (
    AgentConfig,
    AgentConfigError,
    config_path,
    find_key,
    load_config_file,
    resolve_config,
    save_config,
    store_key,
)
from stackweight.cli.parse_cmd import (
    EXIT_STACK_ERROR,
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
    parse_path,
)
from stackweight.cli.progress_line import ProgressLine, Quiet
from stackweight.cli.scanner_cmd import scanner_cmd
from stackweight.errors import StackweightError
from stackweight.history.plain import count_word
from stackweight.models.parsed_stack import ParsedStack
from stackweight.progress import format_eta

EXIT_CONFIG_ERROR = 2
"""Exit code when the URL, project or key is missing or not valid."""
EXIT_SERVER_ERROR = 3
"""Exit code when the server cannot be reached or refuses the request."""
EXIT_SCAN_FAILED = 4
"""Exit code when ``--wait`` saw the scan fail on the server."""
EXPIRY_WARNING = timedelta(days=14)
"""``agent status`` warns when the key expires within this time."""

agent_app = typer.Typer(
    help="Parse stacks here and send only the parsed result to a Stackweight server.",
    no_args_is_help=True,
)

Url = Annotated[
    str | None,
    typer.Option("--url", help="Server URL, such as https://sw.example.com.", show_default=False),
]
Project = Annotated[
    str | None, typer.Option("--project", help="Project id (a UUID).", show_default=False)
]
CaBundle = Annotated[
    Path | None,
    typer.Option(
        "--ca-bundle",
        help="PEM file of certificate authorities to trust, for a private CA.",
        exists=True,
        dir_okay=False,
        show_default=False,
    ),
]
AllowHttp = Annotated[
    bool | None,
    typer.Option(
        "--allow-http/--no-allow-http",
        help="Allow plain http:// for a server on localhost. Every other server needs https.",
        show_default=False,
    ),
]


def _interactive() -> bool:
    """Prompt only on a terminal and never in CI."""
    return sys.stdin.isatty() and not os.environ.get("CI")


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=code)


@agent_app.command("login")
def login_cmd(
    url: Url = None,
    project: Project = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
    store: Annotated[
        bool,
        typer.Option(
            "--store-key",
            help="Ask for the agent key (hidden) and store it in the operating system keyring.",
        ),
    ] = False,
) -> None:
    """Save the server URL and project. The key is never written to the file."""
    path = config_path()
    try:
        config = resolve_config(
            url=url, project_id=project, ca_bundle=ca_bundle, allow_http=allow_http, path=path
        )
        save_config(config, path)
        typer.echo(f"saved {path}")
        if store:
            key = str(typer.prompt("Agent key", hide_input=True)).strip()
            store_key(config, key)
            typer.echo(f"stored the key in the keyring for {config.base_url}")
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    typer.echo("check the connection with: stackweight agent status")


def _client(config: AgentConfig) -> AgentClient:
    key, _ = find_key(config, interactive=_interactive())
    return AgentClient(config, key)


@agent_app.command("scan")
def scan_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory or .zip archive.", exists=True, file_okay=True, dir_okay=True
        ),
    ],
    project: Project = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Parse only. Nothing is sent and no key is needed."),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out", help="Also write the ParsedStack JSON that is (or would be) sent to a file."
        ),
    ] = None,
    url: Url = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
    wait: Annotated[
        bool,
        typer.Option(
            "--wait",
            help=(
                "Wait until the server has estimated the scan, showing its progress. "
                "The key needs the results.read scope."
            ),
        ),
    ] = False,
    quiet: Quiet = False,
) -> None:
    """Parse a stack here and submit the parsed result as a new scan.

    Only the ParsedStack is sent: resources, edges, unknowns and file and line references.
    File contents never leave this machine.
    """
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    config: AgentConfig | None = None
    if not dry_run:
        try:
            config = resolve_config(
                url=url, project_id=project, ca_bundle=ca_bundle, allow_http=allow_http
            )
        except AgentConfigError as exc:
            raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    try:
        stack = parse_path(path, options)
    except (StackweightError, NotADirectoryError) as exc:
        raise _fail(str(exc), EXIT_STACK_ERROR) from None
    summary = (
        f"{count_word(len(stack.resources), 'resource')}, "
        f"{count_word(len(stack.unknowns), 'unknown')}, "
        f"{count_word(len(stack.warnings), 'warning')}"
    )
    if out is not None:
        _write_stack(stack, out)
    if config is None:
        size = len(encode_payload(stack))
        typer.echo(f"dry run: parsed {summary}; {size} bytes compressed; nothing was sent")
        return
    try:
        with _client(config) as client:
            result = client.submit(stack)
            typer.echo(f"sent {summary}")
            where = result.web_url or "open it from the project's Scans page"
            typer.echo(f"scan {result.scan_id} {result.status}: {where}")
            if wait:
                _wait(client, result, quiet=quiet)
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    except AgentError as exc:
        raise _fail(str(exc), EXIT_SERVER_ERROR) from None


def event_text(event: ScanProgress) -> str:
    """Return one progress line for a scan event, with the percentage and time left."""
    parts = [event.message]
    if event.progress is not None and not event.terminal:
        parts.append(f"{round(event.progress * 100)}%")
    eta = format_eta(event.eta_seconds)
    if eta is not None:
        parts.append(eta)
    return ", ".join(parts)


def _events(client: AgentClient, scan_id: str) -> Iterator[ScanProgress]:
    """Yield the scan's events; a key that cannot read results yields none, with a warning."""
    try:
        yield from client.follow(scan_id)
    except AgentError as exc:
        if exc.status not in (403, 404):
            raise
        typer.echo(
            "warning: the key cannot read results, so the scan's progress is not shown; "
            "give the key the results.read scope to use --wait",
            err=True,
        )


def _wait(client: AgentClient, result: SubmitResult, *, quiet: bool) -> None:
    """Follow the scan's progress until it is done; a failed scan ends with an error."""
    last_stage: str | None = None
    with ProgressLine(quiet=quiet) as line:
        for event in _events(client, result.scan_id):
            if event.terminal:
                line.close()
                if event.stage == "failed":
                    raise _fail(f"scan {result.scan_id} failed: {event.message}", EXIT_SCAN_FAILED)
                typer.echo(f"scan {result.scan_id} done: {event.message}")
                return
            if line.enabled:
                line.show(event_text(event))
            elif not quiet and event.stage != last_stage:
                typer.echo(event.message, err=True)
            last_stage = event.stage


def _write_stack(stack: ParsedStack, out: Path) -> None:
    data = stack.model_dump(mode="json", by_alias=True)
    try:
        out.write_text(
            json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise _fail(f"cannot write {out}: {exc.strerror}", EXIT_STACK_ERROR) from None
    typer.echo(f"wrote {out}")


@agent_app.command("status")
def status_cmd(
    project: Project = None,
    url: Url = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
) -> None:
    """Show the configuration and ask the server which project the key belongs to."""
    path = config_path()
    try:
        file_values = load_config_file(path)
        typer.echo(f"config file: {path}{'' if file_values else ' (not found)'}")
        config = resolve_config(
            url=url, project_id=project, ca_bundle=ca_bundle, allow_http=allow_http, path=path
        )
        typer.echo(f"server: {config.base_url}")
        typer.echo(f"project: {config.project_id}")
        key, source = find_key(config, interactive=_interactive())
        typer.echo(f"key from: {source.value}")
        with AgentClient(config, key) as client:
            me = client.whoami()
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    except AgentError as exc:
        raise _fail(str(exc), EXIT_SERVER_ERROR) from None
    typer.echo(f"key: {me.key_name} for project {me.project_name} ({me.project_id})")
    expires = me.expires_at if me.expires_at.tzinfo else me.expires_at.replace(tzinfo=UTC)
    typer.echo(f"expires: {expires.isoformat()}")
    if me.project_id != config.project_id:
        typer.echo(
            f"warning: the key belongs to project {me.project_id}, "
            f"not the configured {config.project_id}",
            err=True,
        )
    if expires - datetime.now(UTC) < EXPIRY_WARNING:
        typer.echo("warning: the key expires soon; create a new one on the project page", err=True)


agent_app.command("whoami", hidden=True)(status_cmd)

scans_app = typer.Typer(
    help="List, rename and delete the project's scans, as the agent key's scopes allow.",
    no_args_is_help=True,
)
agent_app.add_typer(scans_app, name="scans")


def _config(
    project: str | None, url: str | None, ca: Path | None, http: bool | None
) -> AgentConfig:
    try:
        return resolve_config(url=url, project_id=project, ca_bundle=ca, allow_http=http)
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None


def _resolve_scan(client: AgentClient, ref: str) -> ScanRow | str:
    """Return the scan an id or a number (``4`` or ``#4``) names; an id is used as it is."""
    text = ref.strip().removeprefix("#")
    if not text.isdigit():
        return ref.strip()
    number = int(text)
    for row in client.list_scans():
        if row.number == number:
            return row
    raise AgentError(f"the project has no scan #{number}")


def _scan_line(row: ScanRow) -> str:
    resources = row.stats.get("resources")
    parts = [
        f"#{row.number}" if row.number is not None else "-",
        row.label,
        row.status,
        row.source,
        f"{resources} resources" if resources is not None else "",
        row.created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        row.id,
    ]
    return "  ".join(p for p in parts if p)


@scans_app.command("list")
def scans_list_cmd(
    project: Project = None,
    url: Url = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the scans as JSON.")] = False,
) -> None:
    """List the project's scans, newest first. The key needs the results.read scope."""
    config = _config(project, url, ca_bundle, allow_http)
    try:
        with _client(config) as client:
            rows = client.list_scans()
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    except AgentError as exc:
        raise _fail(str(exc), EXIT_SERVER_ERROR) from None
    if as_json:
        typer.echo(json.dumps([r.model_dump(mode="json") for r in rows], indent=2))
        return
    if not rows:
        typer.echo("no scans yet")
        return
    for row in rows:
        typer.echo(_scan_line(row))


ScanRef = Annotated[
    str,
    typer.Argument(help="Scan id, or its number in the project (4 or #4; needs results.read)."),
]


@scans_app.command("rename")
def scans_rename_cmd(
    scan: ScanRef,
    name: Annotated[
        str | None, typer.Argument(help="New display name.", show_default=False)
    ] = None,
    reset: Annotated[
        bool, typer.Option("--reset", help="Remove the name, so it shows as Scan #<number>.")
    ] = False,
    project: Project = None,
    url: Url = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
) -> None:
    """Rename a scan. The key needs the scans.manage scope."""
    if (name is None or not name.strip()) and not reset:
        raise _fail("give a new name, or --reset to remove it", EXIT_CONFIG_ERROR)
    if name is not None and len(name.strip()) > 200:
        raise _fail("the name is longer than 200 characters", EXIT_CONFIG_ERROR)
    config = _config(project, url, ca_bundle, allow_http)
    try:
        with _client(config) as client:
            target = _resolve_scan(client, scan)
            scan_id = target.id if isinstance(target, ScanRow) else target
            row = client.rename_scan(scan_id, None if reset else (name or "").strip())
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    except AgentError as exc:
        raise _fail(str(exc), EXIT_SERVER_ERROR) from None
    typer.echo(f"renamed scan {row.id}: {row.label}")


@scans_app.command("delete")
def scans_delete_cmd(
    scan: ScanRef,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Delete without asking; needed outside a terminal.")
    ] = False,
    project: Project = None,
    url: Url = None,
    ca_bundle: CaBundle = None,
    allow_http: AllowHttp = None,
) -> None:
    """Delete a scan with its scenarios and results. The key needs the scans.manage scope.

    This cannot be undone. Scans edited from it are kept.
    """
    config = _config(project, url, ca_bundle, allow_http)
    try:
        with _client(config) as client:
            target = _resolve_scan(client, scan)
            scan_id = target.id if isinstance(target, ScanRow) else target
            shown = target.label if isinstance(target, ScanRow) else scan_id
            if not yes:
                if not _interactive():
                    raise _fail("pass --yes to delete without a terminal", EXIT_CONFIG_ERROR)
                if not typer.confirm(f"Delete {shown} with its scenarios and results?"):
                    typer.echo("nothing was deleted")
                    return
            client.delete_scan(scan_id)
    except AgentConfigError as exc:
        raise _fail(str(exc), EXIT_CONFIG_ERROR) from None
    except AgentError as exc:
        raise _fail(str(exc), EXIT_SERVER_ERROR) from None
    typer.echo(f"deleted scan {scan_id}")


agent_app.command("scanner")(scanner_cmd)
