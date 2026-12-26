"""``stackweight define``: ask only what the scan cannot tell and write it to the load file.

The load file says what users do. This command compares it with the code, asks about what is
new, one question at a time, and adds the answers without touching anything else in the file.
In a script, ``--set`` gives answers and ``--yes`` takes the suggestion for the rest.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.define_ask import LOAD_FILE, Asking, define, show_result
from stackweight.cli.define_project import Decisions, define_in_project
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_clusters,
    parse_options,
)
from stackweight.cli.repo_basics import Folder, answering
from stackweight.cli.repo_scan import project_options
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    Also,
    InputFailure,
    SystemFlags,
    load_system,
    read_text,
)
from stackweight.errors import StackweightError
from stackweight.history.system import SystemSettings, arrange
from stackweight.repo.files import write_atomic

__all__ = ["define_cmd"]


def _assignments(texts: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for text in texts or []:
        key, mark, value = text.partition("=")
        if not mark or not key.strip():
            msg = f"--set takes key=value, not {text!r}"
            raise typer.BadParameter(msg)
        out[key.strip()] = value.strip()
    return out


def define_cmd(
    path: Annotated[
        Path | None,
        typer.Argument(
            help="Directory, .zip archive or ParsedStack JSON file to ask about. The current "
            "directory when not given.",
            exists=True,
            show_default=False,
        ),
    ] = None,
    load: Annotated[
        Path | None,
        typer.Option(
            "--load",
            help="The load file to read and write. load.yaml when not given.",
            metavar="FILE",
            dir_okay=False,
            show_default=False,
        ),
    ] = None,
    answers: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            help="An answer as key=value, such as users=5000. Repeat for more. --list shows the "
            "keys.",
            metavar="KEY=VALUE",
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Take the suggestion for everything not given.")
    ] = False,
    edit: Annotated[
        bool, typer.Option("--edit", help="Ask for the numbers in the load file again as well.")
    ] = False,
    show: Annotated[
        bool, typer.Option("--list", help="Print the questions with their keys as JSON, and stop.")
    ] = False,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
    also: Also = None,
    copy: Annotated[
        list[str] | None,
        typer.Option(
            "--copy",
            help="This deployment is a test or staging copy, with a total of its own. Repeat for "
            "more.",
            metavar="NAME",
        ),
    ] = None,
    live: Annotated[
        list[str] | None,
        typer.Option(
            "--live",
            help="This deployment is part of the live system, whatever its name looks like. "
            "Repeat for more.",
            metavar="NAME",
        ),
    ] = None,
    owner: Annotated[
        list[str] | None,
        typer.Option(
            "--owner",
            help="Which deployment counts a thing that two of them declare, or both when they are "
            "two things after all. Repeat for more.",
            metavar="ADDRESS=DEPLOYMENT",
        ),
    ] = None,
    folder: Folder = Path(),
) -> None:
    """Ask what the scan cannot tell, such as how many users there are, and write the load file.

    In a project (a folder with .stackweight in it, here or above) the answers are kept with it.
    With a PATH, or with --load, it works on any stack and writes a load file for the other
    commands. Type ? at a question to see why it is asked.
    """
    how = Asking(_assignments(answers), yes=yes, edit=edit, show=show)
    if path is None and load is None:
        with answering():
            decided = Decisions(copy or (), live or (), owner or ())
            define_in_project(
                folder,
                lambda session: project_options(
                    session,
                    var_file,
                    var,
                    workspace if workspace != "default" else None,
                    extra_var,
                    cluster,
                    [env] if env else None,
                ),
                how,
                decided,
            )
        return
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    file = folder / (load if load is not None else LOAD_FILE)
    stack_at = folder / (path if path is not None else Path())
    flags = SystemFlags(also or (), copy or ())
    try:
        if owner:
            msg = "--owner is kept with a project; leave out PATH and --load to use it"
            raise InputFailure(msg)
        roles = dict.fromkeys(copy or (), "copy") | dict.fromkeys(live or (), "live")
        settings = SystemSettings.model_validate({"roles": roles})
        stack = load_system(stack_at, options, given, flags, tell_copies=False)
        text = read_text(file) if file.exists() else None
        done = define(stack, settings, text, how._replace(file=str(file)))
        if done is None:
            return
        if done.written.changed:
            write_atomic(file, done.written.text.encode("utf-8"))
        if done.written.clusters:
            # The nodes are known now, so what runs on them has a size.
            clusters = {**options.clusters, **parse_clusters(done.cluster_flags)}
            read = load_system(
                stack_at,
                options.model_copy(update={"clusters": clusters}),
                given,
                flags,
                tell_copies=False,
            )
            done = done._replace(stack=arrange(read, done.settings))
        said = [
            *(f"--copy {name}" for name in done.new_copies),
            *(f"--cluster {text}" for text in cluster or ()),
            *(f"--cluster {text}" for text in done.cluster_flags),
        ]
        words = " ".join([str(stack_at), *said])
        show_result(done, f"stackweight evaluate {words} --definitions {file} --prices FILE")
    except (InputFailure, StackweightError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
