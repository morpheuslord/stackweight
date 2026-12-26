"""``CloudFormationParser``: turn templates into a ``ParsedStack``."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from stackweight.environments.found import Picked
from stackweight.ingest.cloudformation import is_template
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Origin, Source
from stackweight.parsers.base import UNUSED_VALUE, ParseOptions, RootParse, unused_value
from stackweight.parsers.cloudformation.assemble import assemble, new_builder
from stackweight.parsers.cloudformation.files import StackFiles
from stackweight.parsers.cloudformation.mappings import builtin_mappings
from stackweight.parsers.cloudformation.parameters import (
    DEFAULT_SECTION,
    ParameterFileError,
    conventional_files,
    read_parameters,
    read_sam_config,
)
from stackweight.parsers.cloudformation.stacks import (
    REGION,
    REGION_REASON,
    Deployment,
    Group,
    Stack,
    open_all,
)
from stackweight.parsers.mapped.build import Mappings

__all__ = ["CloudFormationParser", "Given", "given_values"]

_PSEUDO: Final = "AWS::"
_SAM_CONFIG: Final = "samconfig.toml"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Given:
    """Parameter values with where each came from, later files winning."""

    def __init__(self) -> None:
        """Start with nothing given."""
        self.values: dict[str, Any] = {}
        self.region: AttrValue = AttrValue.unknown(REGION_REASON)
        self.name: str | None = None

    def add(self, values: Mapping[str, Any], source: Source, file: str | None = None) -> None:
        """Take parameter values, and the pseudo parameters among them."""
        origin = Origin(file=file) if file is not None else None
        for name, value in values.items():
            if name == REGION and isinstance(value, str) and value:
                self.region = AttrValue(value=value, source=source, origin=origin)
            elif name == "AWS::StackName" and isinstance(value, str) and value:
                self.name = value
            self.values[name] = value

    def deployment(self) -> Deployment:
        """Return what is known about the deployment."""
        account = self.values.get("AWS::AccountId")
        return Deployment(
            region=self.region,
            name=self.name,
            account=str(account) if account else None,
            parameters={k: v for k, v in self.values.items() if not k.startswith(_PSEUDO)},
        )


def given_values(
    group: Group, options: ParseOptions, given: Given, picked: Picked | None = None
) -> Given:
    """Add the values of the user's parameter files and of ``--var`` to ``given``.

    Those of the environment picked for the template come before them.
    """
    root = group.files.root
    files = options.var_files
    if picked is not None:
        given.add(picked.settings, Source.VARIABLE)
        files = [*picked.files, *files]
    for path in files:
        shown = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        try:
            given.add(read_parameters(path), Source.VARIABLE, shown)
        except ParameterFileError as exc:
            message = f"parameter file {shown} was not read: {exc}"
            if message not in [w.message for w in group.warnings]:
                group.warn("parameter_file_unreadable", message)
            continue
        if path.is_relative_to(root):
            group.files_read.add(shown)
    given.add(options.var_overrides, Source.OVERRIDE)
    return given


class CloudFormationParser:
    """Parses CloudFormation and SAM templates without running anything or calling AWS."""

    kind = "cloudformation"

    def __init__(
        self, *, clock: Callable[[], datetime] = _utc_now, mappings: Mappings | None = None
    ) -> None:
        """Create a parser.

        Args:
            clock: Returns the scan time.
            mappings: Mapping files in place of the shipped ones.
        """
        self.clock = clock
        self._mappings = mappings

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the one template at ``root``; nothing outside its directory is read."""
        return self.parse_root_with_files(root, root.parent, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse one template of the stack extracted to ``stack_root``."""
        return self.parse_roots([(root_dir, "")], stack_root, options)

    def parse_roots(
        self, roots: Sequence[tuple[Path, str]], stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse templates that are deployed side by side, linking exports to imports.

        Args:
            roots: Each template file and what its addresses start with.
            stack_root: The stack root; nothing outside it is read.
            options: Parameter files and values. They apply to every template.
        """
        builder = new_builder(self._mappings or builtin_mappings())
        base = stack_root.resolve()
        group = Group(StackFiles(base), builder)
        opened: list[Stack] = []
        for path, prefix in roots:
            template = group.template(path.resolve())
            if template is None:
                continue
            picked = options.picked_for("cloudformation", path.resolve(), base)
            section = picked.section if picked is not None else None
            beside = self._beside(group, template.path, section or DEFAULT_SECTION)
            given = given_values(group, options, beside, picked)
            stack = Stack(group, template, given.deployment(), prefix=prefix)
            if group.add(stack):
                opened.append(stack)
        open_all(group, opened)
        _unused(group, opened, options)
        return assemble(group, builder, "cloudformation", self.clock())

    def _beside(self, group: Group, template: Path, section: str) -> Given:
        """Read the parameter files kept next to a template.

        Args:
            group: The templates read together.
            template: The template.
            section: The environment of ``samconfig.toml`` to read.
        """
        given = Given()
        root = group.files.root
        config = template.parent / _SAM_CONFIG
        if config.is_file() and not config.is_symlink():
            shown = config.relative_to(root).as_posix()
            try:
                values, settings = read_sam_config(config, section)
            except ParameterFileError as exc:
                group.warn("parameter_file_unreadable", f"{shown} was not read: {exc}")
            else:
                if "region" in settings:
                    values[REGION] = settings["region"]
                if "stack_name" in settings:
                    values["AWS::StackName"] = settings["stack_name"]
                given.add(values, Source.VARIABLE, shown)
                group.files_read.add(shown)
        found = [p for p in conventional_files(template) if not _is_template_file(p)]
        if len(found) > 1:
            names = ", ".join(p.relative_to(root).as_posix() for p in found[:5])
            group.warn(
                "parameter_files_ambiguous",
                f"several parameter files fit {template.relative_to(root).as_posix()} ({names}); "
                "none is used, so name one with --var-file",
            )
        elif found:
            shown = found[0].relative_to(root).as_posix()
            try:
                given.add(read_parameters(found[0]), Source.VARIABLE, shown)
                group.files_read.add(shown)
            except ParameterFileError as exc:
                group.warn("parameter_file_unreadable", f"{shown} was not read: {exc}")
        return given


def _is_template_file(path: Path) -> bool:
    try:
        return is_template(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return False


def _unused(group: Group, roots: Sequence[Stack], options: ParseOptions) -> None:
    """Warn about values given for a parameter that no template has."""
    known = {n for s in roots for n in s.template.section("Parameters")}
    for name in sorted(options.var_overrides):
        if roots and name not in known and not name.startswith(_PSEUDO):
            group.warn(UNUSED_VALUE, unused_value(name))
