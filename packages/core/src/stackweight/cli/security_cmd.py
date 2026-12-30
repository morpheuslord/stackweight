"""``stackweight security``: what runs in the cloud, laid over the code.

An optional step after a deployment. Every other command works from the code alone, without access
to an account; this one shows what cloudg read from it.

Exit codes: 0 on success, 1 when something cannot be read, sent or written, or when
``--fail-on`` finds something, 2 for a usage error, 3 when the server refuses or is not there.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final

import typer
from pydantic import ValidationError

from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.repo_basics import answering
from stackweight.cli.repo_common import connect, opened
from stackweight.cli.security_table import render_security, summary_line
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    InputFailure,
    OutputFormat,
    load_catalog,
    load_stack,
    write_output,
)
from stackweight.errors import StackweightError
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.repo.remote import Remote
from stackweight.security import (
    LiveCloud,
    SecurityMap,
    count_logs,
    read_cloudg,
    read_state,
    security_map,
    with_logs,
    with_state,
)
from stackweight.security.accepted import (
    ACCEPTED_FILE,
    accept,
    read_accepted,
    write_accepted,
)
from stackweight.security.model import ACTIONS
from stackweight.security.running import CLOUDG_INSTALL, run_cloudg, scope_of

__all__ = ["security_cmd"]

EXIT_USAGE: Final = 2
_HOW: Final = (
    "give what cloudg wrote with --cloud FOLDER, or have it read the account now with --run.\n"
    "This step is optional, and the only one that needs access to an account. cloudg is a program "
    f"of its own:\n  {CLOUDG_INSTALL}\n"
    "It signs in with your usual cloud credentials and only reads."
)


class FailOn(StrEnum):
    """The least pressing problem that makes the command fail."""

    NOW = "now"
    SOON = "soon"
    LOOK = "look"
    NEVER = "never"


def security_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
            exists=True,
        ),
    ] = Path(),
    cloud: Annotated[
        Path | None,
        typer.Option(
            "--cloud",
            help="The folder that cloudg wrote its reports to, or a file made with --save.",
            metavar="FOLDER",
        ),
    ] = None,
    run: Annotated[
        bool,
        typer.Option(
            "--run",
            help="Have cloudg read the account now, in the clouds and regions of the code. "
            "With --cloud, what it writes is kept there.",
        ),
    ] = False,
    regions: Annotated[
        str | None,
        typer.Option("--regions", help="With --run: read these regions, or all.", metavar="LIST"),
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="With --run: the AWS profile to sign in with.")
    ] = None,
    subscription: Annotated[
        str | None,
        typer.Option("--subscription", help="With --run: the Azure subscription to read."),
    ] = None,
    project_id: Annotated[
        str | None,
        typer.Option("--project-id", help="With --run: the Google Cloud project to read."),
    ] = None,
    state: Annotated[
        Path | None,
        typer.Option(
            "--state",
            help="Terraform state, as terraform state pull prints it. It says which running "
            "resource is which, and who changed what. Only identifiers, the settings that are "
            "compared, firewall rules and policy names are read from it.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    logs: Annotated[
        str | None,
        typer.Option(
            "--logs",
            help="Also have GVA read flow logs, load balancer logs and CloudTrail of AWS: who "
            "really got in, and who changed what. Only counts and the names of those who changed "
            "something are kept.",
            metavar="FOLDER|s3://...",
        ),
    ] = None,
    logs_days: Annotated[
        int,
        typer.Option("--logs-days", help="With --logs: read this many days back.", min=1, max=30),
    ] = 7,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Output format.")
    ] = OutputFormat.TABLE,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write the output to this file instead of standard output."),
    ] = None,
    save: Annotated[
        Path | None,
        typer.Option(
            "--save",
            help="Also write what the map needs of the running cloud to this file. It holds no "
            "secrets and is what --push sends.",
            dir_okay=False,
        ),
    ] = None,
    push: Annotated[
        bool,
        typer.Option(
            "--push",
            help="Also send it to the project on the server, which keeps it in place of the one "
            "before; with --env, of that environment. The security map has to be on for the "
            "project.",
        ),
    ] = False,
    accepted: Annotated[
        Path | None,
        typer.Option(
            "--accepted",
            help="The list of problems that may stay as they are. Without it: "
            f"{ACCEPTED_FILE} next to the code, when that is there.",
            dir_okay=False,
        ),
    ] = None,
    accept_: Annotated[
        str | None,
        typer.Option(
            "--accept",
            help="Put the problem with this resource on that list, with --reason. It is a problem "
            "again when it changes, or after --until.",
            metavar="RESOURCE",
        ),
    ] = None,
    reason: Annotated[
        str | None, typer.Option("--reason", help="With --accept: why it may stay as it is.")
    ] = None,
    until: Annotated[
        datetime | None,
        typer.Option(
            "--until", help="With --accept: the last day on which it may.", formats=["%Y-%m-%d"]
        ),
    ] = None,
    fail_on: Annotated[
        FailOn,
        typer.Option(
            "--fail-on",
            help="Exit with 1 when there is a problem to fix now, to fix soon, or to look at.",
        ),
    ] = FailOn.NEVER,
    everything: Annotated[
        bool,
        typer.Option(
            "--all", help="Also list every difference, way and finding that the problems sum up."
        ),
    ] = False,
    catalog: Annotated[
        Path | None,
        typer.Option(
            "--catalog",
            help="Catalog directory to use instead of the one shipped with the package.",
            file_okay=False,
        ),
    ] = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
) -> None:
    """Show what runs in the cloud over the code: what is open, and what differs.

    cloudg, an open-source tool, reads the account; Stackweight shows what it found on the
    resources of your code.
    """
    if cloud is None and not run:
        typer.echo(f"error: {_HOW}", err=True)
        raise typer.Exit(code=EXIT_USAGE)
    account = [
        part
        for name, value in (
            ("--profile", profile),
            ("--subscription-id", subscription),
            ("--project-id", project_id),
        )
        if value is not None
        for part in (name, value)
    ]
    if not run and ((account and logs is None) or regions is not None):
        typer.echo("error: --regions and the accounts are for --run", err=True)
        raise typer.Exit(code=EXIT_USAGE)
    if (accept_ is None) != (reason is None) or (accept_ is None and until is not None):
        typer.echo("error: --accept needs --reason, and --until belongs to them", err=True)
        raise typer.Exit(code=EXIT_USAGE)
    remote = _server(path) if push else None  # before the long part, in case there is none
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    flags_given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    try:
        stack = load_stack(path, options, flags_given)
        graph = build_graph(stack, load_catalog(catalog))
        live = _live(stack, cloud, run=run, regions=regions, account=account)
        if state is not None:
            live = with_state(live, read_state(state))
        if logs is not None:
            signed_in = {"profile": profile} if profile is not None else {}
            live = with_logs(live, count_logs(logs, logs_days, signed_in))
        listed = accepted or (path if path.is_dir() else path.parent) / ACCEPTED_FILE
        held = read_accepted(listed)
        found = security_map(graph, live, held)
        if accept_ is not None:
            held = accept(found, accept_, reason or "", until.date() if until else None, held)
            write_accepted(listed, held)
            found = security_map(graph, live, held)
        if remote is not None:
            sent = live.model_copy(update={"accepted": held})
            with answering():
                shared = remote.set_live_cloud(sent, env or _environment(stack))
            found = security_map(graph, sent, shared)
        if save is not None:
            save.write_text(live.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except (StackweightError, InputFailure, OSError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    is_json = output_format is OutputFormat.JSON
    text = (
        found.model_dump_json(indent=2) + "\n"
        if is_json
        else render_security(found, everything=everything)
    )
    write_output(text, out, summary_line(found))
    if remote is not None:
        typer.echo(f"Sent to {remote.config.base_url}.", err=True)
    if fail_on is not FailOn.NEVER and _worst(found, fail_on):
        raise typer.Exit(code=EXIT_ERROR)


def _live(
    stack: ParsedStack,
    cloud: Path | None,
    *,
    run: bool,
    regions: str | None,
    account: Sequence[str],
) -> LiveCloud:
    """Return the running cloud from a file made with ``--save``, or from what cloudg wrote."""
    if run:
        with _folder(cloud) as folder:
            run_cloudg(scope_of(stack, regions, account), folder)
            return read_cloudg(folder)
    if cloud is None or not cloud.exists():
        msg = f"there is no {cloud}"
        raise InputFailure(msg)
    if cloud.is_file():
        saved = _saved(cloud)
        if saved is not None:
            return saved
    return read_cloudg(cloud)


@contextmanager
def _folder(given: Path | None) -> Iterator[Path]:
    """Yield the folder for cloudg's files: the one given, or one that is deleted afterwards."""
    if given is not None:
        yield given
        return
    with tempfile.TemporaryDirectory(prefix="stackweight-cloudg-") as name:
        yield Path(name)


def _saved(path: Path) -> LiveCloud | None:
    """Return what ``--save`` wrote, or ``None`` when the file is not of that format."""
    try:
        text = path.read_text(encoding="utf-8")
        return LiveCloud.model_validate_json(text) if '"read_at"' in text else None
    except (OSError, UnicodeDecodeError):
        return None
    except ValidationError as exc:
        where = ".".join(str(p) for p in exc.errors(include_url=False)[0]["loc"])
        msg = f"{path} is not what --save writes: {where} is wrong"
        raise InputFailure(msg) from None


def _server(path: Path) -> Remote | None:
    """Return the server of the project that the code belongs to, or say what is missing."""
    with answering():
        return connect(opened(path if path.is_dir() else path.parent).project)


def _environment(stack: ParsedStack) -> str | None:
    """Return the environment that all of the code was read for, as the server names a scan's."""
    picked = {d.environment for d in stack.deployments if d.environment is not None}
    return picked.pop() if len(picked) == 1 else None


def _worst(found: SecurityMap, limit: FailOn) -> bool:
    """Whether a problem is at least as pressing as the limit."""
    bad = ACTIONS[: ACTIONS.index(limit.value) + 1]
    return any(p.action in bad for p in found.problems)
