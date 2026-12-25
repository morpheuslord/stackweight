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

type Target = Callable[..., None] | typer.Typer


def _parse() -> Target:
    from stackweight.cli.parse_cmd import parse_cmd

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


def _agent() -> Target:
    from stackweight.cli.agent_cmd import agent_app

    return agent_app


def _scan() -> Target:
    from stackweight.cli.repo_scan import scan_cmd

    return scan_cmd


def _push() -> Target:
    from stackweight.cli.repo_scan import push_cmd

    return push_cmd


COMMANDS: Final[dict[str, tuple[Callable[[], Target], str]]] = {
    "scan": (
        _scan,
        "Read the base and every other deployment together, and show what changed.",
    ),
    "push": (
        _push,
        "Check every deployment and record them as one scan, here and on the server.",
    ),
    "define": (
        _define,
        "Ask what the scan cannot tell, such as how many users there are, and write the load file.",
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
    "schema": (_schema, "Work with the published ParsedStack and definition file schemas."),
    "catalog": (_catalog, "Check and report on the cost catalog."),
    "benchmarks": (_benchmarks, "Check the benchmark library."),
    "prices": (_prices, "Fetch, import and check price snapshot files."),
    "agent": (
        _agent,
        "Parse stacks here and send only the parsed result to a Stackweight server.",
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


app = typer.Typer(
    name="stackweight",
    cls=_Commands,
    help="Estimate cost, load and bottlenecks from infrastructure code.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"stackweight {__version__}")
        raise typer.Exit


@app.callback()
def root(  # pylint: disable=unused-argument  # --version is handled by its callback
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Print the version and exit.",
            callback=_version_callback,
            is_eager=True,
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
