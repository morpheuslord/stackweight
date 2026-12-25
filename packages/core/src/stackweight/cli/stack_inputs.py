"""Inputs and output shared by ``stackweight estimate`` and ``stackweight evaluate``.

Both commands take a stack (a directory or zip archive, which is parsed first, or a
ParsedStack JSON file), a catalog, input files, and write text to standard output or a file.
A problem with any of them ends the command with :data:`EXIT_ERROR`.
"""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, NamedTuple

import typer
from pydantic import ValidationError

from stackweight.catalog.loader import Catalog
from stackweight.cli.parse_cmd import parse_path
from stackweight.errors import StackweightError
from stackweight.estimate.model import UsageMap
from stackweight.graph.build import StackGraph
from stackweight.history.system import (
    Part,
    SystemSettings,
    arrange,
    assemble,
    suggest_copies,
)
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.providers import PRICED_PROVIDERS

__all__ = [
    "EXIT_ERROR",
    "Also",
    "CopyNames",
    "InputFailure",
    "OutputFormat",
    "SystemFlags",
    "load_catalog",
    "load_stack",
    "load_system",
    "read_text",
    "warn_about_gaps",
    "write_output",
]

EXIT_ERROR: Final = 1
"""Exit code when an input cannot be used or the output cannot be written."""
_KUBERNETES_WARNINGS: Final = ("kubernetes", "kustomize", "helm")
_LISTED_AS_NOT_PRICED: Final = "kubernetes_custom_resource"
_SHOWN_WARNINGS: Final = 5


class OutputFormat(StrEnum):
    """Output formats of the commands that report on a stack."""

    TABLE = "table"
    JSON = "json"


class InputFailure(Exception):
    """Ends the command with exit code 1 after the message is printed."""


def load_stack(path: Path, options: ParseOptions, parse_flags_given: bool) -> ParsedStack:
    """Parse a stack directory or zip archive, or read a ParsedStack JSON file.

    Args:
        path: The stack.
        options: Parse options, used only when the stack is parsed here.
        parse_flags_given: Whether the user gave parse options; a warning says they are
            ignored for a file that is already parsed.

    Raises:
        InputFailure: When the stack cannot be read or parsed.
    """
    if path.is_dir() or zipfile.is_zipfile(path):
        try:
            stack = parse_path(path, options)
        except (StackweightError, NotADirectoryError) as exc:
            raise InputFailure(str(exc)) from None
        _show_left_out(stack)
        return stack
    if parse_flags_given:
        typer.echo(
            "warning: --var-file, --var, --workspace, --extra-var and --cluster apply only when "
            "parsing; "
            f"{path.name} is already parsed",
            err=True,
        )
    try:
        return ParsedStack.model_validate_json(path.read_bytes())
    except ValidationError:
        msg = f"{path} is not a stack directory, a zip archive or a ParsedStack JSON file"
        raise InputFailure(msg) from None
    except OSError as exc:
        raise InputFailure(f"cannot read {path}: {exc.strerror}") from None


Also = Annotated[
    list[str] | None,
    typer.Option(
        "--with",
        help=(
            "Another deployment of the same system, kept somewhere else: a directory, .zip "
            "archive or ParsedStack JSON file, with a name in front if you like (photos=PATH). "
            "Repeat for more. Deployments inside one directory are found by themselves."
        ),
        metavar="[NAME=]PATH",
    ),
]
CopyNames = Annotated[
    list[str] | None,
    typer.Option(
        "--copy",
        help=(
            "Deployment that is a test or staging copy. It is left out of the total and gets "
            "its own. Repeat for more."
        ),
        metavar="NAME",
    ),
]


class SystemFlags(NamedTuple):
    """What the options say about the deployments of a system."""

    also: Sequence[str] = ()
    copies: Sequence[str] = ()


def _also(text: str) -> tuple[str | None, Path]:
    """Split ``name=path``; a path that exists as written has no name."""
    name, mark, rest = text.partition("=")
    if mark and name and not Path(text).exists():
        return name, Path(rest)
    return None, Path(text)


def load_system(
    path: Path,
    options: ParseOptions,
    parse_flags_given: bool,
    flags: SystemFlags,
    *,
    missing_ok: bool = False,
    tell_copies: bool = True,
) -> ParsedStack:
    """Read every deployment of a system and put them together.

    Args:
        path: The first deployment, or a directory with several.
        options: Parse options, for each of them.
        parse_flags_given: Whether the user gave parse options.
        flags: The other deployments, and which ones are copies.
        missing_ok: A copy that is not there is no error: another version may have it.
        tell_copies: Say which deployments look like copies.

    Raises:
        InputFailure: When one cannot be read, or a copy names no deployment.
    """
    stack = load_stack(path, options, parse_flags_given)
    settings = SystemSettings(roles=dict.fromkeys(flags.copies, "copy"))
    if flags.also:
        at = stack.created_at
        parts = [Part(None, ".", stack)]
        for text in flags.also:
            name, where = _also(text)
            if not where.exists():
                raise InputFailure(f"--with {text}: there is no {where}")
            read = load_stack(where, options, parse_flags_given)
            parts.append(Part(name, where.resolve().name, read))
        stack = assemble(parts, settings, lambda: at)
    elif flags.copies:
        stack = arrange(stack, settings)
    names = [d.name for d in stack.deployments]
    for name in flags.copies:
        if name not in names and not missing_ok:
            known = ", ".join(names) or "none"
            raise InputFailure(f"--copy {name}: no deployment has that name (there are: {known})")
    if names and all(d.role == "copy" for d in stack.deployments):
        raise InputFailure("every deployment is a copy, so there is no live system to price")
    for found in suggest_copies(stack, settings) if tell_copies else ():
        typer.echo(
            f"note: {found.name} counts as part of the live system. {found.reason}. If it is a "
            f"test copy, add --copy {found.name}",
            err=True,
        )
    return stack


def _show_left_out(stack: ParsedStack) -> None:
    """Name what Kubernetes files leave out of the figures: a base, a chart, a broken file."""
    found = [
        w
        for w in stack.warnings
        if w.code.startswith(_KUBERNETES_WARNINGS) and w.code != _LISTED_AS_NOT_PRICED
    ]
    for warning in found[:_SHOWN_WARNINGS]:
        origin = warning.origin
        where = ""
        if origin is not None:
            where = f"{origin.file}:{origin.line}: " if origin.line else f"{origin.file}: "
        typer.echo(f"warning: {where}{warning.message}", err=True)
    if len(found) > _SHOWN_WARNINGS:
        more = len(found) - _SHOWN_WARNINGS
        typer.echo(f"warning: and {more} more; stackweight parse lists them all", err=True)


def read_text(path: Path) -> str:
    """Return a UTF-8 file's text.

    Raises:
        InputFailure: When the file cannot be read or is not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputFailure(f"cannot read {path}: {exc}") from None


def load_catalog(directory: Path | None) -> Catalog:
    """Return the shipped catalog, or the one in ``directory`` after checking it.

    Raises:
        InputFailure: When the directory's catalog has problems.
    """
    if directory is None:
        return Catalog.load_builtin()
    catalog = Catalog.load_dir(directory)
    issues = catalog.validate()
    if issues:
        listed = "; ".join(f"{i.path}: {i.message}" for i in issues[:5])
        more = f" (and {len(issues) - 5} more)" if len(issues) > 5 else ""
        raise InputFailure(f"catalog {directory} has problems: {listed}{more}")
    return catalog


def warn_about_gaps(
    graphs: Sequence[StackGraph], prices: SnapshotPriceSource, usage: UsageMap
) -> None:
    """Warn about providers without a price snapshot and usage that matches no resource."""
    providers = {r.provider for g in graphs for r in g.resources.values() if r.mode != "data"}
    # A platform that publishes no prices has no snapshot to give.
    for provider in sorted((providers & set(PRICED_PROVIDERS)) - set(prices.providers)):
        typer.echo(
            f"warning: no price snapshot for {provider}; its resources are not priced",
            err=True,
        )
    for address in sorted(set(usage).difference(*(g.resources for g in graphs))):
        typer.echo(f"warning: usage for {address} matches no resource", err=True)


def write_output(text: str, out: Path | None, summary: str) -> None:
    """Print ``text``, or write it to ``out`` and print ``wrote <out>: <summary>``.

    Raises:
        typer.Exit: With :data:`EXIT_ERROR` when the file cannot be written.
    """
    if out is None:
        typer.echo(text, nl=False)
        return
    try:
        out.write_text(text, encoding="utf-8")
    except OSError as exc:
        typer.echo(f"error: cannot write {out}: {exc.strerror}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    typer.echo(f"wrote {out}: {summary}")
