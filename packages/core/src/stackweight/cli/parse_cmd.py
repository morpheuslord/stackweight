"""``stackweight parse``: parse a stack directory or zip into a ParsedStack JSON file."""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Annotated

import typer

from stackweight.errors import StackweightError
from stackweight.ingest.archive import ArchiveRejected, extract_archive
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import JSONValue
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import apply_extraction, parse_stack

EXIT_STACK_ERROR = 1
"""Exit code when the stack cannot be read or the output cannot be written."""


def parse_assignment(text: str) -> tuple[str, JSONValue]:
    """Split ``key=value`` from the command line.

    A value that starts with ``[`` or ``{`` is read as JSON; any other value is a string.

    Raises:
        typer.BadParameter: There is no ``=``, the key is empty, or the JSON is invalid.
    """
    key, sep, raw = text.partition("=")
    if not sep or not key.strip():
        msg = f"expected key=value, got {text!r}"
        raise typer.BadParameter(msg)
    value: JSONValue = raw
    if raw.lstrip().startswith(("[", "{")):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            msg = f"value of {key.strip()} is not valid JSON: {exc.msg}"
            raise typer.BadParameter(msg) from None
    return key.strip(), value


def _var_file(text: str) -> Path:
    """Resolve a ``--var-file`` argument.

    A path that exists from the current directory becomes absolute; a relative path that
    does not stays relative, so the registry looks it up inside the stack.
    """
    path = Path(text)
    if path.is_file():
        return path.resolve()
    if path.is_absolute():
        msg = f"variable file not found: {text}"
        raise typer.BadParameter(msg)
    return path


VarFiles = Annotated[
    list[str] | None,
    typer.Option(
        "--var-file",
        help="File with values: .tfvars for Terraform, or a parameter file for templates "
        "(.json, .yaml, .bicepparam). A path found from the current directory is used as "
        "given; otherwise it is looked up from each root inside the stack.",
    ),
]
Vars = Annotated[
    list[str] | None,
    typer.Option(
        "--var",
        help="Variable or parameter as key=value; wins over every file. "
        "AWS::Region=eu-west-1 and location=westeurope set where a template runs.",
    ),
]
Workspace = Annotated[str, typer.Option("--workspace", help="Value of terraform.workspace.")]
ExtraVars = Annotated[
    list[str] | None,
    typer.Option("--extra-var", help="Ansible extra var as key=value; wins over every file."),
]


def parse_options(
    var_file: list[str] | None,
    var: list[str] | None,
    workspace: str,
    extra_var: list[str] | None,
) -> ParseOptions:
    """Build parse options from the command-line values.

    Raises:
        typer.BadParameter: An assignment or an absolute variable file is not valid.
    """
    return ParseOptions(
        var_files=[_var_file(f) for f in var_file or []],
        var_overrides=dict(parse_assignment(v) for v in var or []),
        workspace=workspace,
        extra_vars=dict(parse_assignment(v) for v in extra_var or []),
    )


def parse_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory or .zip archive.", exists=True, file_okay=True, dir_okay=True
        ),
    ],
    out: Annotated[Path, typer.Option("--out", help="File to write the ParsedStack JSON to.")],
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
) -> None:
    """Parse a stack into a ParsedStack JSON file."""
    options = parse_options(var_file, var, workspace, extra_var)
    try:
        stack = parse_path(path, options)
    except (StackweightError, NotADirectoryError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_STACK_ERROR) from None
    data = stack.model_dump(mode="json", by_alias=True)
    try:
        out.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError as exc:
        typer.echo(f"error: cannot write {out}: {exc.strerror}", err=True)
        raise typer.Exit(code=EXIT_STACK_ERROR) from None
    typer.echo(
        f"wrote {out}: {len(stack.resources)} resources, {len(stack.unknowns)} unknowns, "
        f"{len(stack.warnings)} warnings"
    )


def parse_path(path: Path, options: ParseOptions) -> ParsedStack:
    """Parse a stack directory, or a zip archive extracted into a temporary directory.

    Raises:
        StackweightError: The stack holds no infrastructure code, or the zip is rejected.
        NotADirectoryError: ``path`` is a file that is not a zip archive.
    """
    if path.is_dir():
        return parse_stack(path, options, allow_external_var_files=True)
    if not zipfile.is_zipfile(path):
        msg = f"{path} is not a directory or a zip archive"
        raise NotADirectoryError(msg)
    with tempfile.TemporaryDirectory(prefix="stackweight-") as scratch:
        try:
            extraction = extract_archive(path, Path(scratch) / "stack")
        except ArchiveRejected as exc:
            msg = f"archive rejected: {exc.reason}"
            raise StackweightError(msg) from None
        stack = parse_stack(extraction.root, options, allow_external_var_files=True)
        return apply_extraction(stack, extraction)
