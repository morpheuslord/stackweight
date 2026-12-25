"""Root Typer application for the ``stackweight`` command."""

from __future__ import annotations

from typing import Annotated

import typer

from stackweight.cli.access_cmd import access_cmd
from stackweight.cli.agent_cmd import agent_app
from stackweight.cli.benchmarks_cmd import benchmarks_app
from stackweight.cli.catalog_cmd import catalog_app, schema_app
from stackweight.cli.estimate_cmd import estimate_cmd
from stackweight.cli.evaluate_cmd import evaluate_cmd
from stackweight.cli.load_cmd import load_cmd
from stackweight.cli.parse_cmd import parse_cmd
from stackweight.cli.prices_cmd import prices_app
from stackweight.version import __version__

app = typer.Typer(
    name="stackweight",
    help="Estimate cost, load and bottlenecks from infrastructure code.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(schema_app, name="schema")
app.add_typer(catalog_app, name="catalog")
app.add_typer(benchmarks_app, name="benchmarks")
app.command("parse")(parse_cmd)
app.add_typer(prices_app, name="prices")
app.command("estimate")(estimate_cmd)
app.command("evaluate")(evaluate_cmd)
app.command("load")(load_cmd)
app.command("access")(access_cmd)
app.add_typer(agent_app, name="agent")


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
    app()
