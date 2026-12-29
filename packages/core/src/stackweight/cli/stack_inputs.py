"""Inputs and output shared by ``stackweight estimate`` and ``stackweight evaluate``.

Both commands take a stack (a directory or zip archive, which is parsed first, or a
ParsedStack JSON file), a catalog, input files, and write text to standard output or a file.
A problem with any of them ends the command with :data:`EXIT_ERROR`.
"""

from __future__ import annotations

import zipfile
from codecs import BOM_UTF8
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, NamedTuple

import typer
from pydantic import ValidationError

from stackweight.catalog.loader import Catalog
from stackweight.cli.parse_cmd import parse_other, parse_path
from stackweight.environments.words import unused_words
from stackweight.errors import StackweightError
from stackweight.estimate.model import Estimate, UsageMap
from stackweight.estimate.usage_keys import unknown_keys
from stackweight.graph.build import StackGraph
from stackweight.history.system import (
    Part,
    SystemSettings,
    arrange,
    assemble,
    suggest_copies,
)
from stackweight.models.left_out import leaves_out
from stackweight.models.parsed_stack import ParsedStack, StackWarning
from stackweight.parsers.base import UNUSED_VALUE, ParseOptions
from stackweight.parsers.regions import apply_default_regions, without_region
from stackweight.parsers.value_files import VALUE_FILE_CODES
from stackweight.pricing.missing import missing_prices
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.providers import PRICED_PROVIDERS

__all__ = [
    "EXIT_ERROR",
    "Also",
    "CopyNames",
    "InputFailure",
    "OutputFormat",
    "Regions",
    "SystemFlags",
    "Unused",
    "load_catalog",
    "load_stack",
    "load_system",
    "read_file",
    "read_text",
    "warn_about_gaps",
    "warn_about_services",
    "warn_about_values",
    "with_others",
    "with_regions",
    "write_output",
]

EXIT_ERROR: Final = 1
"""Exit code when an input cannot be used or the output cannot be written."""
_NO_GAP: Final = frozenset(
    {
        "ansible_inventory_line",
        "ansible_task_skipped",
        "archive_entry_skipped",
        "azure_compiled_used",
        "deployment_looks_like_a_copy",
        "kubernetes_custom_resource",
    }
)
"""Warnings that are told in another way, or about something no figure depends on."""
_SHOWN_WARNINGS: Final = 5


class OutputFormat(StrEnum):
    """Output formats of the commands that report on a stack."""

    TABLE = "table"
    JSON = "json"


class InputFailure(Exception):
    """Ends the command with exit code 1 after the message is printed."""


def load_stack(
    path: Path,
    options: ParseOptions,
    parse_flags_given: bool,
    unused: Unused | None = None,
    *,
    other: bool = False,
) -> ParsedStack:
    """Parse a stack directory or zip archive, or read a ParsedStack JSON file.

    Args:
        path: The stack.
        options: Parse options, used only when the stack is parsed here.
        parse_flags_given: Whether the user gave parse options; a warning says they are
            ignored for a file that is already parsed.
        unused: Collects the options it has no use for; they are told at once without.
        other: It may not have the environment that was picked, and is read without it then.

    Raises:
        InputFailure: When the stack cannot be read or parsed.
    """
    if path.is_dir() or zipfile.is_zipfile(path):
        try:
            stack = (parse_other if other else parse_path)(path, options)
        except (StackweightError, NotADirectoryError) as exc:
            raise InputFailure(str(exc)) from None
        _show_left_out(stack, unused)
        return stack
    if parse_flags_given:
        typer.echo(
            "warning: --env, --var-file, --var, --workspace, --extra-var and --cluster apply only "
            "when parsing; "
            f"{path.name} is already parsed",
            err=True,
        )
    try:
        stack = ParsedStack.model_validate_json(path.read_bytes().removeprefix(BOM_UTF8))
    except ValidationError:
        msg = f"{path} is not a stack directory, a zip archive or a ParsedStack JSON file"
        raise InputFailure(msg) from None
    except OSError as exc:
        raise InputFailure(f"cannot read {path}: {exc.strerror}") from None
    _show_left_out(stack, unused)
    return stack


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


Regions = Annotated[
    list[str] | None,
    typer.Option(
        "--region",
        help=(
            "Region of the resources whose code does not say it, such as those of an empty "
            "provider block: eu-west-1, or with the cloud in front when several need one "
            "(aws=eu-west-1). Repeat for each cloud."
        ),
        metavar="[CLOUD=]REGION",
    ),
]


class Unused:
    """Options that one version of a system has no use for.

    A comparison reads two versions with the same options. One that only the other version needs is
    not worth a word; one that neither needs is.
    """

    def __init__(self) -> None:
        """Start with nothing."""
        self._versions: list[list[str]] = []

    def next_version(self) -> None:
        """Begin with another version."""
        self._versions.append([])

    def add(self, message: str) -> None:
        """Keep what would be said of this version by itself."""
        self._versions[-1].append(message)

    def tell(self) -> None:
        """Print what holds for every version."""
        first, *others = self._versions or [[]]
        for message in dict.fromkeys(first):
            if all(message in other for other in others):
                typer.echo(f"warning: {message}", err=True)


class SystemFlags(NamedTuple):
    """What the options say about the deployments of a system."""

    also: Sequence[str] = ()
    copies: Sequence[str] = ()
    regions: Sequence[str] = ()


def with_regions(
    stack: ParsedStack, given: Sequence[str], unused: Unused | None = None
) -> ParsedStack:
    """Return a stack with the regions of ``--region`` where its code says none.

    A region that nothing needs gives a warning, or goes to ``unused``.

    Raises:
        InputFailure: A region fits no cloud, or it is not clear which one.
    """
    if not given:
        return stack
    needed = without_region(stack)
    regions: dict[str, str] = {}
    for text in given:
        cloud, mark, region = text.rpartition("=")
        if mark and cloud not in PRICED_PROVIDERS:
            raise InputFailure(f"--region {text}: {cloud} is not one of aws, azure and gcp")
        if not mark:
            if len(needed) > 1:
                names = ", ".join(f"{c}=..." for c in needed)
                raise InputFailure(f"--region {text}: say of which cloud: {names}")
            cloud = needed[0] if needed else ""
        if cloud not in needed:
            said = f"--region {text} changes nothing: the code says every region"
            said += f" of {cloud}" if cloud else ""
            if unused is not None:
                unused.add(said)
            else:
                typer.echo(f"warning: {said}", err=True)
            continue
        regions[cloud] = region
    filled = apply_default_regions(stack, regions.items(), "given with --region")
    if without_region(filled):
        return filled
    asked = [u for u in filled.unknowns if u.attribute != "placement.region"]
    return filled.model_copy(update={"unknowns": asked})


def _also(text: str) -> tuple[str | None, Path]:
    """Split ``name=path``; a path that exists as written has no name."""
    name, mark, rest = text.partition("=")
    if mark and name and not Path(text).exists():
        return name, Path(rest)
    return None, Path(text)


def with_others(
    stack: ParsedStack,
    also: Sequence[str],
    settings: SystemSettings,
    read: Callable[[Path], ParsedStack],
) -> ParsedStack:
    """Put the deployments of ``--with`` next to the first one, each read by ``read``.

    Raises:
        InputFailure: One of them is not there.
    """
    if not also:
        return stack
    parts = [Part(None, ".", stack)]
    for text in also:
        name, where = _also(text)
        if not where.exists():
            raise InputFailure(f"--with {text}: there is no {where}")
        parts.append(Part(name, where.resolve().name, read(where)))
    return assemble(parts, settings, lambda: stack.created_at)


def load_system(
    path: Path,
    options: ParseOptions,
    parse_flags_given: bool,
    flags: SystemFlags,
    *,
    unused: Unused | None = None,
    missing_ok: bool = False,
    environment_ok: bool = False,
    tell_copies: bool = True,
) -> ParsedStack:
    """Read every deployment of a system and put them together.

    Args:
        path: The first deployment, or a directory with several.
        options: Parse options, for each of them.
        parse_flags_given: Whether the user gave parse options.
        flags: The other deployments, and which ones are copies.
        unused: Collects the options it has no use for; they are told at once without.
        missing_ok: A copy that is not there is no error: another version may have it.
        environment_ok: The same for an environment it was asked for.
        tell_copies: Say which deployments look like copies.

    Raises:
        InputFailure: When one cannot be read, or a copy names no deployment.
    """
    if unused is not None:
        unused.next_version()
    stack = load_stack(path, options, parse_flags_given, unused, other=environment_ok)
    settings = SystemSettings(roles=dict.fromkeys(flags.copies, "copy"))
    if flags.also:
        stack = with_others(
            stack,
            flags.also,
            settings,
            lambda p: load_stack(p, options, parse_flags_given, unused, other=True),
        )
    elif flags.copies:
        stack = arrange(stack, settings)
    names = [d.name for d in stack.deployments]
    for name in flags.copies:
        if name not in names and not missing_ok:
            known = ", ".join(names) or "none"
            raise InputFailure(f"--copy {name}: no deployment has that name (there are: {known})")
    stack = with_regions(stack, flags.regions, unused)
    if names and all(d.role == "copy" for d in stack.deployments):
        raise InputFailure("every deployment is a copy, so there is no live system to price")
    if unused is None:
        for line in unused_words(stack):
            typer.echo(f"note: {line}", err=True)
    for found in suggest_copies(stack, settings) if tell_copies else ():
        typer.echo(
            f"note: {found.name} counts as part of the live system. {found.reason}. If it is a "
            f"test copy, add --copy {found.name}",
            err=True,
        )
    return stack


def _said(warning: StackWarning) -> str:
    origin = warning.origin
    if origin is None:
        return warning.message
    where = f"{origin.file}:{origin.line}" if origin.line else origin.file
    # Some parsers name the file themselves.
    return f"{where}: {warning.message.removeprefix(f'{origin.file}: ')}"


def _show_left_out(stack: ParsedStack, unused: Unused | None = None) -> None:
    """Name what the code leaves out of the figures: a broken file, a stack never built.

    Raises:
        InputFailure: When nothing was found and a warning says why, since a total of nothing
            would read as a system that is free.
    """
    found = [w for w in stack.warnings if w.code not in _NO_GAP]
    found.sort(key=lambda w: not leaves_out(w))
    if found and not any(r.mode == "managed" for r in stack.resources):
        more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
        raise InputFailure(f"no resources found. {_said(found[0])}{more}")
    if unused is not None:
        for warning in (w for w in found if w.code == UNUSED_VALUE):
            unused.add(_said(warning))
        found = [w for w in found if w.code != UNUSED_VALUE]
    for warning in found[:_SHOWN_WARNINGS]:
        typer.echo(f"warning: {_said(warning)}", err=True)
    if len(found) > _SHOWN_WARNINGS:
        more = str(len(found) - _SHOWN_WARNINGS)
        typer.echo(f"warning: and {more} more; stackweight parse writes them all down", err=True)


def read_text(path: Path) -> str:
    """Return a UTF-8 file's text.

    Raises:
        InputFailure: When the file cannot be read or is not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise InputFailure(f"cannot read {path}: it is not UTF-8 text. Save it as UTF-8") from None
    except OSError as exc:
        raise InputFailure(f"cannot read {path}: {exc.strerror or exc}") from None


def read_file[T](path: Path, read: Callable[[str], T]) -> T:
    """Return what ``read`` makes of a file's text; its errors name the file.

    Raises:
        InputFailure: When the file cannot be read or used.
    """
    text = read_text(path)
    try:
        return read(text)
    except StackweightError as exc:
        raise InputFailure(f"{path}: {exc}") from None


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
    if not catalog.cost_models():
        raise InputFailure(f"catalog {directory} holds no cost model, so nothing would be priced")
    return catalog


def warn_about_values(stack: ParsedStack) -> None:
    """Name each file with values that was not used, and why."""
    for warning in stack.warnings:
        if warning.code in VALUE_FILE_CODES:
            typer.echo(f"warning: {_said(warning)}", err=True)


def warn_about_gaps(
    graphs: Sequence[StackGraph], prices: SnapshotPriceSource, usage: UsageMap, catalog: Catalog
) -> None:
    """Warn about providers without a price snapshot and usage that changes nothing."""
    providers = {r.provider for g in graphs for r in g.resources.values() if r.mode != "data"}
    # A platform that publishes no prices has no snapshot to give.
    for provider in sorted((providers & set(PRICED_PROVIDERS)) - set(prices.providers)):
        typer.echo(
            f"warning: no price snapshot for {provider}; its resources are not priced",
            err=True,
        )
    for address in sorted(set(usage).difference(*(g.resources for g in graphs))):
        typer.echo(f"warning: usage for {address} matches no resource", err=True)
    for address, resource in ((a, r) for g in graphs for a, r in g.resources.items()):
        for _, said in unknown_keys(address, usage.get(address, {}), resource, catalog):
            typer.echo(f"warning: {said}", err=True)


def warn_about_services(
    estimates: Sequence[Estimate], graphs: Sequence[StackGraph], prices: SnapshotPriceSource
) -> None:
    """Name each service whose charges have no price because no price file holds the service."""
    provider_of = {a: r.provider for g in graphs for a, r in g.resources.items()}
    reasons = [
        (provider_of.get(i.address, ""), i.reason)
        for e in estimates
        for i in e.line_items
        if not i.priced
    ]
    for missing in missing_prices(reasons, prices):
        if missing.service is not None:  # warn_about_gaps names the providers without a file
            typer.echo(f"warning: {missing.said}", err=True)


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
