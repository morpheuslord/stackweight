"""Parse one ARM template or Bicep file, with everything it deploys, into a ``ParsedStack``."""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    Framework,
    InventoryStats,
    ParsedStack,
    StackWarning,
    UnknownRecord,
)
from stackweight.models.values import Origin
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.arm.template import read_template, template_scope
from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.build import build_items
from stackweight.parsers.azure.deployment import Deployment
from stackweight.parsers.azure.engine import LOCATION, NO_LOCATION, NO_VALUE, Engine, RootValue
from stackweight.parsers.azure.files import StackFiles
from stackweight.parsers.azure.finders import is_written_by
from stackweight.parsers.azure.items import Collected, collect
from stackweight.parsers.azure.parameters import (
    companion_files,
    override_values,
    read_parameters,
    read_text,
)
from stackweight.parsers.azure.template import DeploymentTemplate
from stackweight.parsers.base import UNUSED_VALUE, ParseOptions, RootParse, unused_value
from stackweight.parsers.mapped.build import Built
from stackweight.version import __version__

__all__ = ["ArmParser", "BicepParser"]

_PARAMETER_SUFFIXES: Final = (".json", ".jsonc", ".bicepparam")
_RECURSION: Final = 6_000
"""Python frames allowed while one root is read; variables may build on each other."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _AzureParser:
    """What the two parsers share. A root is one file."""

    kind: Framework

    def __init__(self, *, clock: Callable[[], datetime] = _utc_now) -> None:
        """Create a parser that takes the scan time from ``clock``."""
        self.clock = clock

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the template at ``root``; only files next to it or below are read."""
        return self.parse_root_with_files(root, root.parent, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse one root template.

        Args:
            root_dir: The template file.
            stack_root: The stack root; nothing outside it is read.
            options: Parameter files and values.

        Returns:
            The parsed stack and the files read, relative to ``stack_root``.
        """
        now = self.clock()
        base = stack_root.resolve()
        file = root_dir.resolve().relative_to(base).as_posix()
        if sys.getrecursionlimit() < _RECURSION:  # never lowered: other threads may parse too
            sys.setrecursionlimit(_RECURSION)
        return _RootRead(self.kind, base, file, options, now).run()


class ArmParser(_AzureParser):
    """Parses ARM JSON templates."""

    kind: Framework = "arm"


class BicepParser(_AzureParser):
    """Parses Bicep files."""

    kind: Framework = "bicep"


class _RootRead:
    """Reads one root file and everything it refers to."""

    def __init__(
        self, kind: Framework, base: Path, file: str, options: ParseOptions, now: datetime
    ) -> None:
        self.kind = kind
        self.file = file
        self.options = options
        self.now = now
        self.files = StackFiles(base)
        self.templates: dict[str, DeploymentTemplate] = {}
        self.warnings: list[StackWarning] = []
        self.given: set[str] = set()

    def run(self) -> RootParse:
        """Read the root, or the JSON it compiles to when a module cannot be read."""
        outputs = self.outputs() if self.kind == "bicep" else []
        found = self.read()
        missing = any(w.code == "azure_module_not_in_stack" for w in self.files.warnings)
        if missing and outputs:
            other = _RootRead(self.kind, self.files.root, outputs[0], self.options, self.now)
            message = (
                f"{self.file} uses modules that are not in the stack, so {outputs[0]}, the JSON "
                "it compiles to, was read in its place; build it again if the Bicep file is newer"
            )
            other.files.warn("azure_compiled_used", message, self.file)
            return other.read()
        if not outputs:
            return found
        message = (
            f"{', '.join(outputs)} holds what {self.file} compiles to, so only the Bicep file "
            "was read"
        )
        note = StackWarning(
            code="azure_compiled_skipped", message=message, origin=Origin(file=self.file)
        )
        stack = found.stack.model_copy(update={"warnings": [*found.stack.warnings, note]})
        return RootParse(stack, found.files_parsed)

    def outputs(self) -> list[str]:
        """Return the JSON templates next to this file that Bicep wrote from it."""
        path = PurePosixPath(self.file)
        folder = self.files.root / path.parent
        out = []
        for other in sorted(folder.glob("*.json")):
            name = (path.parent / other.name).as_posix()
            try:
                if is_written_by(path.stem, other.name, StackFiles(self.files.root).text(name)):
                    out.append(name)
            except EvalError:
                continue
        return out

    def read(self) -> RootParse:
        engine = Engine(self.files, self.now, self.load, self.options.var_overrides)
        built, params, template = Built(), set[str](), None
        try:
            template = self.load(self.file)
        except EvalError as exc:
            self.files.warn("azure_template_not_read", str(exc), self.file)
        if template is not None:
            values = self.root_values(engine)
            self.warn_unused(template)
            self.given = {n.lower() for n in values}
            root = Deployment(
                engine, template, engine.root_place.at(template.scope), root_values=values
            )
            collected = Collected()
            try:
                collect(root, collected)
            except (EvalError, RecursionError) as exc:
                self.stopped(exc)
            built, params = build_items(engine, collected)
        return RootParse(
            self.assemble(built, self.parameter_records(template, params, built)),
            frozenset(self.files.read),
        )

    def stopped(self, exc: Exception) -> None:
        reason = "it is nested too deeply" if isinstance(exc, RecursionError) else str(exc)
        message = f"the template was read only in part: {reason}"
        self.files.warn("azure_template_limit", message, self.file)

    def warn_unused(self, template: DeploymentTemplate) -> None:
        """Warn about values given for a parameter that the template does not have."""
        known = {LOCATION, *(name.lower() for name in template.parameters)}
        self.warnings.extend(
            StackWarning(
                code=UNUSED_VALUE,
                message=unused_value(name),
            )
            for name in sorted(self.options.var_overrides)
            if name.lower() not in known
        )

    # Files

    def load(self, path: str) -> DeploymentTemplate:
        """Return the parsed template at ``path``.

        Raises:
            EvalError: When the file is missing or cannot be read at all.
        """
        if path not in self.templates:
            text = self.files.text(path)
            if path.lower().endswith(".bicep"):
                from stackweight.parsers.azure.bicep.template import read_bicep

                self.templates[path] = read_bicep(text, path, self.files.warn)
            else:
                self.templates[path] = _read_json_template(text, path, self.files)
        return self.templates[path]

    def root_values(self, engine: Engine) -> dict[str, RootValue]:
        """Collect parameter values; a later source wins, as with the Azure tools."""
        values: dict[str, RootValue] = {}
        for name in companion_files(self.file, self.files):
            if (text := self.parameter_text(name)) is not None:
                values.update(self.parameter_file(engine, name, text))
        for given in self.options.var_files:
            if not given.name.lower().endswith(_PARAMETER_SUFFIXES):
                continue
            inside = self.in_stack(given)
            text = self.parameter_text(inside) if inside is not None else read_text(given)
            if text is None and inside is not None:
                continue
            if text is None or (inside is None and not given.is_absolute()):
                message = f"parameter file {given.as_posix()} was not found or is not text"
                self.warnings.append(StackWarning(code="var_file_missing", message=message))
                continue
            values.update(self.parameter_file(engine, inside or given.as_posix(), text))
        values.update(override_values(self.options.var_overrides))
        return values

    def parameter_text(self, name: str) -> str | None:
        """Return the text of a parameter file of the stack; one that cannot be read is told."""
        try:
            return self.files.text(name)
        except EvalError as exc:
            self.files.warn("azure_parameters", f"its values are left out: {exc}", name)
            return None

    def in_stack(self, given: Path) -> str | None:
        """Return a named file as a path from the stack root, or ``None`` when it is outside.

        A relative path is looked up next to the template first, then from the stack root.
        """
        root = self.files.root
        folder = (root / self.file).parent
        places = [given] if given.is_absolute() else [folder / given, root / given]
        for place in places:
            full = place.resolve()
            if full.is_relative_to(root) and full.is_file():
                return full.relative_to(root).as_posix()
        return None

    def parameter_file(self, engine: Engine, name: str, text: str) -> dict[str, RootValue]:
        if name.lower().endswith(".bicepparam"):
            from stackweight.parsers.azure.bicep.parameters import read_bicepparam

            return read_bicepparam(engine, text, name, self.file)
        return read_parameters(text, name, self.files.warnings)

    # Result

    def parameter_records(
        self, template: DeploymentTemplate | None, used: set[str], built: Built
    ) -> list[UnknownRecord]:
        """Return a fillable record for every parameter that needs a value.

        One that only says where resources are is a record for their region, so that a value
        given later moves them all.
        """
        regions = {
            r.placement.region.reason
            for r in built.resources.values()
            if r.placement.region.is_unknown
        }
        declared = template.parameters if template is not None else {}
        out: dict[str, str] = {}
        given = next((p for n, p in declared.items() if n.lower() == LOCATION), None)
        for name in used:
            # A parameter called location usually takes the resource group's by default.
            of_group = name == LOCATION and (given is None or given.default is not None)
            out[name] = NO_LOCATION if of_group else NO_VALUE + name
        for name, param in declared.items():
            optional = param.default is not None or param.nullable or param.secure
            if not optional and name.lower() not in self.given:
                out[name] = NO_VALUE + name
        return [
            UnknownRecord(
                address=None,
                attribute="placement.region" if reason in regions else None,
                reason=reason,
                fillable=True,
                variable=name,
                depends_on_vars=[name],
            )
            for name, reason in sorted(out.items())
        ]

    def assemble(self, built: Built, records: list[UnknownRecord]) -> ParsedStack:
        """Put the result together in the order every parser uses."""
        warnings = [*self.warnings, *self.files.warnings, *self.unmapped(built)]
        unknowns = {u.model_dump_json(): u for u in [*records, *built.unknowns]}
        total = sum(1 for p in self.files.root.rglob("*") if p.is_file())
        read = len(self.files.read)
        return ParsedStack(
            schema_version=SCHEMA_VERSION,
            tool_version=__version__,
            stack_kind=self.kind,
            frameworks=[self.kind],
            created_at=self.now,
            resources=sorted(built.resources.values(), key=lambda r: r.address),
            edges=built.edges,
            unknowns=sorted(
                unknowns.values(), key=lambda u: (u.address or "", u.attribute or "", u.reason)
            ),
            inventory=InventoryStats(
                files_total=total, files_parsed=read, files_skipped=total - read
            ),
            warnings=warnings,
        )

    def unmapped(self, built: Built) -> list[StackWarning]:
        """Say which resource types this version does not know."""
        return [
            StackWarning(
                code="unsupported_resource_type",
                message=f"{count} of type {type_} not in the estimate: this version does not "
                "know what it costs",
                origin=Origin(file=self.file),
                what=type_,
                count=count,
            )
            for type_, count in sorted(built.unmapped.items())
        ]


def _read_json_template(text: str, path: str, files: StackFiles) -> DeploymentTemplate:
    try:
        data = read_json(text)
    except JsonError as exc:
        files.warn("json_syntax", f"could not parse file: {exc}", path, exc.line)
        raise EvalError(f"{path} is not valid JSON") from None
    except RecursionError:
        raise EvalError(f"{path} is nested too deeply") from None
    if template_scope(data) is None and not (isinstance(data, dict) and "resources" in data):
        raise EvalError(f"{path} is not a deployment template")
    return read_template(data, path)
