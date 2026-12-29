"""Root Typer application for the ``stackweight`` command.

Each command is imported when it is asked for: the parsers, the catalog and the engines take
most of a second to import, and ``--help`` needs none of them. The list of commands and their
first lines stand here; a test compares the lines with the commands' own.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Final, cast

import typer
from typer.core import TyperCommand, TyperGroup

from stackweight.collector import collect_rarely
from stackweight.version import __version__

ISSUES: Final = "https://github.com/morpheuslord/stackweight/issues"
_LONGEST: Final = 200
_FORESEEN: Final[tuple[type[BaseException], ...]] = (
    typer.Exit,
    typer.Abort,
    BrokenPipeError,
    *(c for c in typer.BadParameter.__mro__ if c.__name__ == "ClickException"),
)
"""How a command ends by itself. Typer may bring its own click, whose errors have a message."""

type Target = Callable[..., None] | typer.Typer


def _parse() -> Target:
    from stackweight.cli.parse_stack import parse_cmd

    return parse_cmd


def _estimate() -> Target:
    from stackweight.cli.estimate_cmd import estimate_cmd

    return estimate_cmd


def _evaluate() -> Target:
    from stackweight.cli.evaluate_cmd import evaluate_cmd

    return evaluate_cmd


def _load() -> Target:
    from stackweight.cli.load_cmd import load_cmd

    return load_cmd


def _compare() -> Target:
    from stackweight.cli.compare_cmd import compare_cmd

    return compare_cmd


def _access() -> Target:
    from stackweight.cli.access_cmd import access_cmd

    return access_cmd


def _security() -> Target:
    from stackweight.cli.security_cmd import security_cmd

    return security_cmd


def _define() -> Target:
    from stackweight.cli.define_cmd import define_cmd

    return define_cmd


def _login() -> Target:
    from stackweight.cli.signin_cmd import login_cmd

    return login_cmd


def _logout() -> Target:
    from stackweight.cli.signin_cmd import logout_cmd

    return logout_cmd


def _whoami() -> Target:
    from stackweight.cli.signin_cmd import whoami_cmd

    return whoami_cmd


def _project() -> Target:
    from stackweight.cli.project_cmd import project_app

    return project_app


def _schema() -> Target:
    from stackweight.cli.catalog_cmd import schema_app

    return schema_app


def _catalog() -> Target:
    from stackweight.cli.catalog_cmd import catalog_app

    return catalog_app


def _benchmarks() -> Target:
    from stackweight.cli.benchmarks_cmd import benchmarks_app

    return benchmarks_app


def _prices() -> Target:
    from stackweight.cli.prices_cmd import prices_app

    return prices_app


def _report() -> Target:
    from stackweight.cli.report_cmd import report_app

    return report_app


def _agent() -> Target:
    from stackweight.cli.agent_cmd import agent_app

    return agent_app


def _scan() -> Target:
    from stackweight.cli.repo_scan import scan_cmd

    return scan_cmd


def _push() -> Target:
    from stackweight.cli.repo_scan import push_cmd

    return push_cmd


def _ci() -> Target:
    from stackweight.cli.build_cmd import ci_cmd

    return ci_cmd


def _init() -> Target:
    from stackweight.cli.repo_setup import init_cmd

    return init_cmd


def _clone() -> Target:
    from stackweight.cli.repo_setup import clone_cmd

    return clone_cmd


def _status() -> Target:
    from stackweight.cli.repo_log import status_cmd

    return status_cmd


def _log() -> Target:
    from stackweight.cli.repo_log import log_cmd

    return log_cmd


def _diff() -> Target:
    from stackweight.cli.repo_diff import diff_cmd

    return diff_cmd


def _show() -> Target:
    from stackweight.cli.repo_diff import show_cmd

    return show_cmd


def _blame() -> Target:
    from stackweight.cli.repo_diff import blame_cmd

    return blame_cmd


def _branch() -> Target:
    from stackweight.cli.repo_branches import branch_cmd

    return branch_cmd


def _switch() -> Target:
    from stackweight.cli.repo_branches import switch_cmd

    return switch_cmd


def _merge() -> Target:
    from stackweight.cli.repo_branches import merge_cmd

    return merge_cmd


def _undo() -> Target:
    from stackweight.cli.repo_branches import undo_cmd

    return undo_cmd


def _restore() -> Target:
    from stackweight.cli.repo_branches import restore_cmd

    return restore_cmd


def _live() -> Target:
    from stackweight.cli.repo_branches import live_cmd

    return live_cmd


def _tag() -> Target:
    from stackweight.cli.repo_branches import tag_cmd

    return tag_cmd


def _pull() -> Target:
    from stackweight.cli.repo_setup import pull_cmd

    return pull_cmd


def _fetch() -> Target:
    from stackweight.cli.repo_setup import fetch_cmd

    return fetch_cmd


def _remote() -> Target:
    from stackweight.cli.repo_setup import remote_cmd

    return remote_cmd


def _config() -> Target:
    from stackweight.cli.repo_setup import config_cmd

    return config_cmd


def _completion() -> Target:
    from stackweight.cli.completion_cmd import completion_for

    return completion_for(COMMANDS, load_command)


COMMANDS: Final[dict[str, tuple[Callable[[], Target], str]]] = {
    "scan": (
        _scan,
        "Read the base and every other deployment together, and show what changed.",
    ),
    "push": (
        _push,
        "Check every deployment and record them as one scan, here and on the server.",
    ),
    "ci": (
        _ci,
        "In a build on GitHub or GitLab: check a pull request, or record the scan after a merge.",
    ),
    "define": (
        _define,
        "Ask what the scan cannot tell, such as how many users there are, and write the load file.",
    ),
    "init": (_init, "Start a project in this folder: a .stackweight folder beside the code."),
    "clone": (_clone, "Connect this folder to a project on a server and get its scans."),
    "status": (
        _status,
        "Show the branch, what changed in the files, and what isn't pushed or pulled yet.",
    ),
    "log": (_log, "List the scans, the newest first, each with its price and what it holds."),
    "diff": (
        _diff,
        "Show what differs between two scans, branches or load versions, and why the price moved.",
    ),
    "show": (_show, "Show one scan: who made it and when, its deployments, and what it changed."),
    "blame": (
        _blame,
        "Show who last changed each setting of a resource, in which scan, and what it cost.",
    ),
    "branch": (_branch, "List the branches, or start one and move to it."),
    "switch": (_switch, "Move to another branch. Your code is left as it is."),
    "merge": (_merge, "Join a branch into the present one, deployment by deployment."),
    "undo": (
        _undo,
        "Go back to an earlier scan: its content becomes the newest one. Nothing is deleted.",
    ),
    "restore": (
        _restore,
        "Bring a scan back as the newest one on this branch. Nothing is deleted.",
    ),
    "live": (_live, "Show or mark which scan is running for real."),
    "tag": (_tag, "List the tags, give a scan a name, or remove one."),
    "pull": (_pull, "Get what others pushed and bring this branch up to date."),
    "fetch": (_fetch, "Get what others pushed, without changing the branch you are on."),
    "remote": (_remote, "Show the server this project is on, connect it to one, or disconnect it."),
    "config": (
        _config,
        "Show or change this project's settings. They are in .stackweight/project.",
    ),
    "login": (_login, "Sign in to a server, in the browser or with a short code."),
    "logout": (
        _logout,
        "Sign out: the key is removed from this machine and stops working on the server.",
    ),
    "whoami": (
        _whoami,
        "Show who you are signed in as, and ask the server whether the key still works.",
    ),
    "project": (
        _project,
        "Change what the project is called, its deployments and its load versions.",
    ),
    "parse": (_parse, "Parse a stack into a ParsedStack JSON file."),
    "estimate": (_estimate, "Estimate the monthly cost of a stack from price snapshot files."),
    "evaluate": (
        _evaluate,
        "Evaluate cost, load and bottlenecks of a stack under one scenario.",
    ),
    "load": (
        _load,
        "Show response times, limits and what a load over time does to a stack.",
    ),
    "compare": (
        _compare,
        "Show what changed between two versions of a system, and why its cost and load moved.",
    ),
    "access": (
        _access,
        "Show who can reach each resource and what each role may do, from the stack's own rules.",
    ),
    "security": (
        _security,
        "Show what runs in the cloud over the code: what is open, and what differs.",
    ),
    "schema": (_schema, "Work with the published ParsedStack and definition file schemas."),
    "catalog": (_catalog, "Check and report on the cost catalog."),
    "benchmarks": (_benchmarks, "Check benchmarks and import your own."),
    "prices": (_prices, "Fetch, import and check price snapshot files."),
    "report": (
        _report,
        "Write a report of a wrong price without private details, and check reports and fixes.",
    ),
    "agent": (
        _agent,
        "Parse stacks here and send only the parsed result to a Stackweight server.",
    ),
    "completion": (
        _completion,
        "Print the script that completes commands, branches and scans at the press of Tab.",
    ),
}
"""Name, what imports it and its line in ``stackweight --help``, in the order shown there."""


def load_command(name: str) -> TyperCommand | TyperGroup:
    """Import one command and return it as it would be without the list above."""
    target = COMMANDS[name][0]()
    alone = typer.Typer(add_completion=False)
    alone.callback()(lambda: None)
    if isinstance(target, typer.Typer):
        alone.add_typer(target, name=name)
    else:
        alone.command(name)(target)
    group = typer.main.get_group(alone)
    return cast(TyperCommand | TyperGroup, group.commands[name])


class _Commands(TyperGroup):
    """Lists the commands without importing them, and imports the one that is run."""

    def list_commands(self, _ctx: Any) -> list[str]:  # noqa: ANN401
        """Return the names in the order help shows them."""
        return list(COMMANDS)

    def get_command(self, _ctx: Any, cmd_name: str) -> TyperCommand | None:  # noqa: ANN401
        """Return a stand-in with the command's name and line, for lists and for matching."""
        if cmd_name not in COMMANDS:
            return None
        return TyperCommand(cmd_name, help=COMMANDS[cmd_name][1])

    def resolve_command(self, ctx: Any, args: list[str]) -> Any:  # noqa: ANN401
        """Return the command to run, imported."""
        name, command, rest = super().resolve_command(ctx, args)
        return (name, load_command(name), rest) if name in COMMANDS else (name, command, rest)

    def invoke(self, ctx: Any) -> Any:  # noqa: ANN401
        """Run the command. An error that no command foresaw ends in one line, not in a page."""
        try:
            return super().invoke(ctx)
        except _FORESEEN:
            raise
        except Exception as exc:
            if ctx.params.get("traceback"):
                raise
            typer.echo(unforeseen(exc), err=True)
            raise typer.Exit(code=1) from None


def unforeseen(exc: Exception) -> str:
    """Return what is said of an error that no command foresaw: where it was, and what to do."""
    first = " ".join(str(exc).split())[:_LONGEST]
    said = f"{type(exc).__name__}: {first}" if first else type(exc).__name__
    where = "; ".join(getattr(exc, "__notes__", ())) or "running this command"
    return (
        f"error: stopped while {where} ({said}). This is a bug in Stackweight: to report it, run "
        f"the command again as stackweight --traceback ... and send what it prints to {ISSUES}"
    )


app = typer.Typer(
    name="stackweight",
    cls=_Commands,
    help="Estimate cost, load and bottlenecks from infrastructure code.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"stackweight {__version__}")
        raise typer.Exit


@app.callback()
def root(  # pylint: disable=unused-argument  # both are handled elsewhere
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Print the version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
    traceback: Annotated[
        bool,
        typer.Option(
            "--traceback",
            help="Show the whole traceback of an unexpected error, for a bug report.",
            envvar="STACKWEIGHT_TRACEBACK",
        ),
    ] = False,
) -> None:
    """Estimate cost, load and bottlenecks from infrastructure code.

    Reads Terraform, Ansible, CloudFormation, SAM, CDK, Azure ARM, Bicep and Kubernetes
    (manifests, Kustomize and Helm), one format or several in one stack.
    """


def main() -> None:
    """Run the ``stackweight`` command."""
    collect_rarely()
    app()
