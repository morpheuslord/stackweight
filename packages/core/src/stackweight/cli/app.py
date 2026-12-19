"""Root Typer application for the ``stackweight`` command."""

from __future__ import annotations

from typing import Annotated

import typer

from stackweight.cli.catalog_cmd import catalog_app, schema_app
from stackweight.version import __version__

app = typer.Typer(
    name="stackweight",
    help="Estimate cost, load and bottlenecks for Terraform and Ansible stacks.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(schema_app, name="schema")
app.add_typer(catalog_app, name="catalog")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"stackweight {__version__}")
        raise typer.Exit


@app.callback()
def root(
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
    """Estimate cost, load and bottlenecks for Terraform and Ansible stacks."""


@app.command("parse")
def parse_cmd() -> None:
    """Parse a Terraform or Ansible stack into a ParsedStack JSON file."""
    typer.echo("parse is not available in this version", err=True)
    raise typer.Exit(code=2)


def main() -> None:
    """Run the ``stackweight`` command."""
    app()
