"""The stack registry: detect what a directory holds, parse every root, merge the results.

Addressing rule for stacks with more than one root:

- A stack with one Terraform root keeps Terraform's own addresses (``aws_instance.api[0]``).
  With several Terraform roots, every address gets the root's path relative to the stack
  and a colon in front (``envs/prod:aws_instance.api[0]``); a root at the top of the stack
  is written ``.``.
- Addresses of every other framework start with its name (``ansible.``,
  ``cloudformation.``). With several roots of one framework, the root's path and a colon
  follow that prefix (``ansible.deploy/aws:site.create_vpc.aws_vpc``).

- A framework whose roots may refer to each other (CloudFormation stacks that import each
  other's exports) is parsed in one go, with the same addresses.

So addresses never collide, whatever mix of roots a stack holds. Edges and unknown records
are renamed the same way.

Variable files: a relative path is looked up from each Terraform root and must resolve,
after following links, inside the stack. An absolute path outside the stack is used only
when the caller allows it (the command line does, for files the user names); otherwise it
is skipped with a warning.
"""

from __future__ import annotations

import functools
import importlib
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import DataSourceAssumption
from stackweight.environments.found import Picked
from stackweight.environments.reading import described, not_found, picks, with_effects
from stackweight.hiding.stack import without_secrets
from stackweight.history.system import SystemSettings, with_roots
from stackweight.ingest.archive import ExtractionResult
from stackweight.ingest.environments import Environments, find_environments
from stackweight.ingest.inventory import StackInventory, detect_stack
from stackweight.ingest.unread import Unread
from stackweight.kubernetes.choice import (
    ClusterChoice,
    folder_of,
    scope_of,
    with_cluster_choice,
)
from stackweight.kubernetes.repeats import repeated_workloads
from stackweight.models.graph import Edge
from stackweight.models.left_out import leaves_out
from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    Framework,
    InventoryStats,
    ParsedStack,
    StackWarning,
    UnknownRecord,
)
from stackweight.models.resource import Resource, with_region_code
from stackweight.models.values import AttrValue, JSONValue
from stackweight.parsers.ansible.files import walk_files
from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.ansible.templating import AFTER_APPLY
from stackweight.parsers.base import (
    UNUSED_VALUE,
    GroupParser,
    ParseOptions,
    RootParse,
    RootParser,
    unused_value,
)
from stackweight.parsers.errors import StackNotFound
from stackweight.parsers.mixed_groups import with_first_type
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.parsers.value_files import readers_of, takers
from stackweight.version import __version__
from stackweight.yamlsafe import MAX_YAML_BYTES

ANSIBLE_PREFIX = "ansible."
"""Every Ansible address starts with this."""

FRAMEWORK_PARSERS: Final[Mapping[Framework, str]] = {
    "cloudformation": "stackweight.parsers.cloudformation.parser:CloudFormationParser",
    "cdk": "stackweight.parsers.cloudformation.cdk:CdkParser",
    "arm": "stackweight.parsers.azure.parser:ArmParser",
    "bicep": "stackweight.parsers.azure.parser:BicepParser",
    "kubernetes": "stackweight.parsers.kubernetes.parser:KubernetesParser",
}
"""Where the parser class of each framework besides Terraform and Ansible is, as
``module:Class``. A module is imported when a stack first needs it."""

FRAMEWORK_LABELS: Final[Mapping[Framework, str]] = {
    "terraform": "Terraform",
    "ansible": "Ansible",
    "cloudformation": "CloudFormation",
    "cdk": "CDK",
    "arm": "Azure ARM",
    "bicep": "Bicep",
    "kubernetes": "Kubernetes",
}
"""The name people see for each framework."""

_REFERENCE: Final = re.compile(r"\$\{([^{}]+)\}")

_SKIP_MESSAGES = {
    "symlink": "link not extracted",
    "nested_archive": "nested archive not extracted",
    "undecodable_name": "name could not be decoded",
    "duplicate": "name collides with another entry",
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _clusters_nowhere(
    stack: ParsedStack, inventory: StackInventory, options: ParseOptions
) -> list[StackWarning]:
    """Warn about a cluster given for a folder that holds no Kubernetes objects."""
    known = {r.as_posix() for r in inventory.roots.get("kubernetes", ())}
    objects = (r for r in stack.resources if r.provider == "kubernetes")
    known |= {folder_of(scope_of(r)) for r in objects} - {""}
    there = ", ".join(sorted(known)) or "none"
    return [
        StackWarning(
            code="cluster_for_no_folder",
            message=f"no folder {folder} holds Kubernetes objects, so the cluster given for it "
            f"is not used (there are: {there})",
        )
        for folder in options.clusters
        if folder and folder not in known
    ]


def _cluster_choices(
    inventory: StackInventory, options: ParseOptions
) -> Mapping[str, ClusterChoice]:
    """Return what was said about clusters, also when there is one folder of objects.

    Addresses then have no folder in front, so what is said for the folder is for all of them.
    """
    given = options.clusters
    roots = [r.as_posix() for r in inventory.roots.get("kubernetes", ())]
    if len(roots) == 1 and roots[0] in given and "" not in given:
        return {**given, "": given[roots[0]]}
    return given


class StackParser:
    """Parses a stack directory with the parser for each root it finds and merges them."""

    def __init__(
        self,
        *,
        terraform: RootParser | None = None,
        ansible: RootParser | None = None,
        parse_ansible: bool = True,
        clock: Callable[[], datetime] = _utc_now,
        catalog_assumptions: Mapping[str, DataSourceAssumption] | None = None,
        parsers: Mapping[Framework, RootParser] | None = None,
    ) -> None:
        """Create a registry.

        Args:
            terraform: Parser for Terraform roots; a ``TerraformParser`` on the same clock
                when not given.
            ansible: Parser for Ansible roots; an ``AnsibleParser`` on the same clock when not
                given.
            parse_ansible: When ``False``, Ansible roots are reported in a warning and not
                parsed.
            clock: Returns the scan time used for ``created_at``.
            catalog_assumptions: Data source assumptions for the default Terraform parser;
                the built-in catalog's when not given.
            parsers: Parsers for the other frameworks, in place of the built-in ones.
        """
        self.clock = clock
        if terraform is None:
            assumptions = (
                builtin_assumptions() if catalog_assumptions is None else catalog_assumptions
            )
            terraform = TerraformParser(clock=clock, catalog_assumptions=assumptions)
        self.terraform = terraform
        self.ansible = (ansible or AnsibleParser(clock=clock)) if parse_ansible else None
        self._parsers: dict[Framework, RootParser] = dict(parsers or {})

    def parse(
        self,
        root: Path,
        options: ParseOptions,
        *,
        allow_external_var_files: bool = False,
        inventory: StackInventory | None = None,
        settings: SystemSettings | None = None,
        wanted: Callable[[str], bool] | None = None,
    ) -> ParsedStack:
        """Parse every root of every framework under ``root`` into one ``ParsedStack``.

        Args:
            root: The stack directory, such as an extraction root.
            options: Variable files, overrides, workspace and Ansible extra vars. They apply
                to every root.
            allow_external_var_files: Accept absolute variable files outside ``root``. Only
                set this for files a person named directly, never for uploaded options.
            inventory: What to parse, when it is already known; else ``root`` is searched.
            settings: What people decided about the deployments, such as their names.
            wanted: Says whether a file, relative to ``root``, is a part of the system. One that
                is not is never told as unread. Goes with an ``inventory`` of the same choice.

        Returns:
            The merged stack.

        Raises:
            StackNotFound: ``root`` holds no file of a framework this version reads.
            NotADirectoryError: ``root`` is not a directory.
        """
        created_at = self.clock()
        base = root.resolve()
        inventory = inventory or detect_stack(base)
        unread = Unread(base, wanted)
        if inventory.kind == "empty":
            msg = f"no infrastructure code found in {root}: looked for {_known_frameworks()}"
            if broken := unread.warnings(frozenset()):
                more = f" (and {len(broken) - 1} more)" if len(broken) > 1 else ""
                msg = f"{msg}. {broken[0].message}{more}"
            raise StackNotFound(msg)
        found = find_environments(base, inventory)
        options = options.model_copy(update={"picked": picks(found, options)})
        if options.environment and found.has(options.environment):
            inventory = inventory.only(found.roots(options.environment))
        stack = self._parse(
            base, options, found, allow_external_var_files, inventory, settings, created_at, unread
        )

        def again(other: ParseOptions) -> ParsedStack:
            other = other.model_copy(update={"picked": picks(found, other)})
            return self._parse(
                base,
                other,
                found,
                allow_external_var_files,
                inventory,
                settings,
                created_at,
                unread,
            )

        return with_effects(stack, options, again)

    def _parse(
        self,
        base: Path,
        options: ParseOptions,
        found: Environments,
        allow_external_var_files: bool,
        inventory: StackInventory,
        settings: SystemSettings | None,
        created_at: datetime,
        unread: Unread,
    ) -> ParsedStack:
        """Parse the roots in ``inventory`` for the environments picked in ``options``."""
        warnings = not_found(found, options)
        given = _by_reader(base, inventory, options, allow_external_var_files, warnings)
        parts: list[RootParse] = []
        read: dict[str, set[str]] = {}
        many_tf = len(inventory.terraform_roots) > 1
        for tf_root in inventory.terraform_roots:
            tf_options = _terraform_options(
                base, base / tf_root, given("terraform"), allow_external_var_files, warnings
            )
            picked = options.picked_for("terraform", base / tf_root, base)
            tf_options = _for_environment(tf_options, picked)
            with _reading("terraform", tf_root, tf_options):
                part = self.terraform.parse_root_with_files(base / tf_root, base, tf_options)
            read[f"terraform:{tf_root.as_posix()}"] = set(part.files_parsed)
            if many_tf:
                part = RootParse(
                    _rename(part.stack, _prefixer(f"{tf_root.as_posix()}:")),
                    part.files_parsed,
                    part.secrets,
                )
            parts.append(_from_root(part, f"terraform:{tf_root.as_posix()}"))
        parts.extend(self._ansible_parts(base, inventory, options, warnings))
        for framework, roots in inventory.roots.items():
            if framework not in ("terraform", "ansible"):
                own_options = _values_options if framework == "kubernetes" else _framework_options
                own = own_options(base, roots, given(framework), allow_external_var_files, warnings)
                parts.extend(self._framework_parts(framework, base, roots, own))
        everything = {f for part in parts for f in part.files_parsed}
        for framework, roots in inventory.roots.items():
            for root in roots:
                read.setdefault(f"{framework}:{root.as_posix()}", everything)
        environments = described(found, options, read)
        parts = _really_unused(parts, options)
        merged = _merge(inventory, parts, warnings, created_at)
        merged = without_secrets(merged, [s for part in parts for s in part.secrets])
        late = [
            *unread.warnings(everything | _told(merged.warnings)),
            *repeated_workloads(merged.resources),
            *_clusters_nowhere(merged, inventory, options),
            *_unused_extra_vars(base, inventory, options),
        ]
        named = {e.deployment for e in environments if e.deployment}
        kept = [w for w in merged.warnings if not _told_by_environments(w, named)]
        merged = merged.model_copy(
            update={"warnings": [*kept, *late], "environments": environments}
        )
        merged = with_roots(merged, inventory.roots, settings or SystemSettings())
        return with_cluster_choice(merged, _cluster_choices(inventory, options))

    def _ansible_parts(
        self,
        base: Path,
        inventory: StackInventory,
        options: ParseOptions,
        warnings: list[StackWarning],
    ) -> Iterable[RootParse]:
        if self.ansible is None:
            warnings.extend(
                StackWarning(
                    code="ansible_not_parsed",
                    message=f"Ansible root {r.as_posix()} was found but not parsed",
                )
                for r in inventory.ansible_roots
            )
            return
        many = len(inventory.ansible_roots) > 1
        for an_root in inventory.ansible_roots:
            own = _for_environment(options, options.picked_for("ansible", base / an_root, base))
            with _reading("ansible", an_root, own):
                part = self.ansible.parse_root_with_files(base / an_root, base, own)
            if many:
                infix = f"{ANSIBLE_PREFIX}{an_root.as_posix()}:"
                part = RootParse(
                    _rename(part.stack, _infixer(infix)), part.files_parsed, part.secrets
                )
            yield part

    def _framework_parts(
        self, framework: Framework, base: Path, roots: list[Path], options: ParseOptions
    ) -> Iterable[RootParse]:
        parser = self._parsers.get(framework)
        if parser is None:
            module, _, name = FRAMEWORK_PARSERS[framework].partition(":")
            parser = getattr(importlib.import_module(module), name)(clock=self.clock)
            self._parsers[framework] = parser
        prefixes = [
            f"{framework}." if len(roots) == 1 else f"{framework}.{root.as_posix()}:"
            for root in roots
        ]
        if isinstance(parser, GroupParser):
            named = [(base / root, prefix) for root, prefix in zip(roots, prefixes, strict=True)]
            with _reading(framework, roots[0], options, len(roots) - 1):
                group = parser.parse_roots(named, base, options)
            yield group
            return
        for root, prefix in zip(roots, prefixes, strict=True):
            own = _for_environment(options, options.picked_for(framework, base / root, base))
            with _reading(framework, root, own):
                part = parser.parse_root_with_files(base / root, base, own)
            yield RootParse(_rename(part.stack, _prefixer(prefix)), part.files_parsed, part.secrets)


@contextmanager
def _reading(
    framework: Framework, root: Path, options: ParseOptions, others: int = 0
) -> Iterator[None]:
    """Say in an error that nothing foresaw what was being read, by the names of the files."""
    try:
        yield
    except Exception as exc:
        more = f" and {others} more" if others else ""
        values = ", ".join(f.name for f in options.var_files if framework != "ansible")
        given = f", with the values in {values}" if values else ""
        exc.add_note(f"reading the {FRAMEWORK_LABELS[framework]} in {root.as_posix()}{more}{given}")
        raise


def _told(warnings: Iterable[StackWarning]) -> set[str]:
    """Return the files that a warning already says are missing."""
    return {w.origin.file for w in warnings if w.origin is not None and leaves_out(w)}


def _for_environment(options: ParseOptions, picked: Picked | None) -> ParseOptions:
    """Return the options for one root, with the values of its environment under those given."""
    if picked is None:
        return options
    update: dict[str, object] = {
        "var_files": [*picked.files, *options.var_files],
        "var_overrides": {**picked.settings, **options.var_overrides},
        "extra_vars": {**picked.settings, **options.extra_vars},
    }
    if picked.workspace is not None and options.workspace == "default":
        update["workspace"] = picked.workspace
    return options.model_copy(update=update)


def _told_by_environments(warning: StackWarning, named: set[str]) -> bool:
    """Whether a chart's warning about values files says what its environments say better."""
    if warning.code != "helm_values" or warning.origin is None or "not used" not in warning.message:
        return False
    folder = Path(warning.origin.file).parent.as_posix()
    return f"kubernetes:{folder}" in named


def _known_frameworks() -> str:
    names = [FRAMEWORK_LABELS[f] for f in ("terraform", "ansible", *FRAMEWORK_PARSERS)]
    return ", ".join(names)


@functools.cache
def builtin_assumptions() -> Mapping[str, DataSourceAssumption]:
    """Return the built-in catalog's data source assumptions, loaded once per process."""
    return MappingProxyType(Catalog.load_builtin().data_source_assumptions())


def parse_stack(
    root: Path,
    options: ParseOptions,
    *,
    allow_external_var_files: bool = False,
    inventory: StackInventory | None = None,
    settings: SystemSettings | None = None,
    wanted: Callable[[str], bool] | None = None,
) -> ParsedStack:
    """Parse ``root`` with the default parsers. See :meth:`StackParser.parse`."""
    return StackParser().parse(
        root,
        options,
        allow_external_var_files=allow_external_var_files,
        inventory=inventory,
        settings=settings,
        wanted=wanted,
    )


def apply_extraction(stack: ParsedStack, extraction: ExtractionResult) -> ParsedStack:
    """Add what archive extraction recorded to a stack parsed from the extracted tree.

    The file total becomes the archive's entry count, so files that were not written count
    as skipped, and skipped links, nested archives, undecodable and colliding names become
    ``archive_entry_skipped`` warnings.

    Args:
        stack: The stack parsed from ``extraction.root``.
        extraction: The extraction result for the same archive.

    Returns:
        A copy of ``stack`` with the inventory and warnings updated.
    """
    extra = [
        StackWarning(code="archive_entry_skipped", message=f"{s.name}: {_SKIP_MESSAGES[s.reason]}")
        for s in extraction.skipped
        if s.reason in _SKIP_MESSAGES
    ]
    total = max(extraction.files_total, stack.inventory.files_parsed)
    stats = stack.inventory.model_copy(
        update={"files_total": total, "files_skipped": total - stack.inventory.files_parsed}
    )
    return stack.model_copy(
        update={"inventory": stats, "warnings": _sorted_warnings([*stack.warnings, *extra])}
    )


def _terraform_options(
    base: Path,
    module_dir: Path,
    options: ParseOptions,
    allow_external: bool,
    warnings: list[StackWarning],
) -> ParseOptions:
    kept = _usable_files(base, module_dir, options.var_files, allow_external, warnings)
    return options.model_copy(update={"var_files": kept})


def _by_reader(
    base: Path,
    inventory: StackInventory,
    options: ParseOptions,
    allow_external: bool,
    warnings: list[StackWarning],
) -> Callable[[Framework], ParseOptions]:
    """Divide the files with values among the frameworks of the stack.

    One that is for none of them is told. A file that is not found goes to all it can be for by
    its name; those say so.
    """
    present = [f for f, roots in inventory.roots.items() if roots]
    roots = [base / r for found in inventory.roots.values() for r in found]
    folders = dict.fromkeys([*(r if r.is_dir() else r.parent for r in roots), base])
    readers: dict[Path, Collection[Framework]] = {}
    for given in options.var_files:
        places = [given] if given.is_absolute() else [f / given for f in folders]
        there = next((p for p in places if _may_read(p, given, base, allow_external)), None)
        able = [f for f in takers(given.name) if f in present]
        readers[given] = readers_of(there, given.name, present) if there is not None else able
        if not able:
            *most, last = [FRAMEWORK_LABELS[f] for f in takers(given.name)]
            labels = f"{', '.join(most)} or {last}" if most else last
            message = (
                f"variable file {given.name} is not used: it is for {labels}, and none is here"
            )
            warnings.append(StackWarning(code="var_file_unused", message=message))

    def own(framework: Framework) -> ParseOptions:
        files = [f for f in options.var_files if framework in readers[f]]
        return options.model_copy(update={"var_files": files})

    return own


def _may_read(path: Path, given: Path, base: Path, allow_external: bool) -> bool:
    inside = path.resolve().is_relative_to(base) or (given.is_absolute() and allow_external)
    return inside and path.is_file()


def _values_options(
    base: Path,
    _roots: list[Path],
    options: ParseOptions,
    allow_external: bool,
    warnings: list[StackWarning],
) -> ParseOptions:
    """Return the options for charts: values files by their path from the stack."""
    kept = _usable_files(base, base, options.var_files, allow_external, warnings)
    return options.model_copy(update={"var_files": kept})


def _usable_files(
    base: Path,
    directory: Path,
    files: Iterable[Path],
    allow_external: bool,
    warnings: list[StackWarning],
) -> list[Path]:
    kept: list[Path] = []
    for given in files:
        candidate = given if given.is_absolute() else directory / given
        resolved = candidate.resolve()
        inside = resolved.is_relative_to(base)
        if not inside and not (given.is_absolute() and allow_external):
            warnings.append(
                StackWarning(
                    code="var_file_outside_stack",
                    message=f"variable file {given.as_posix()} is outside the stack; not used",
                )
            )
        elif not resolved.is_file():
            warnings.append(
                StackWarning(
                    code="var_file_missing",
                    message=f"variable file {given.as_posix()} was not found",
                )
            )
        else:
            kept.append(resolved)
    return kept


def _really_unused(parts: list[RootParse], options: ParseOptions) -> list[RootParse]:
    """Keep the warning about a value that nothing takes only when no root of the stack has it.

    Playbooks take no ``--var``, so a stack of nothing else takes none of the values. A chart
    does not say which values it knows, so nothing is said when the stack holds one.
    """

    def unused(part: RootParse) -> set[str]:
        return {w.message for w in part.stack.warnings if w.code == UNUSED_VALUE}

    kinds = [set(p.stack.frameworks) for p in parts]
    everywhere = {unused_value(name) for name in options.var_overrides}
    if any("kubernetes" in kind for kind in kinds):
        everywhere = set()
    for part, kind in zip(parts, kinds, strict=True):
        if kind != {"ansible"}:
            everywhere &= unused(part)
    out = []
    for at, part in enumerate(parts):
        kept = [w for w in part.stack.warnings if w.code != UNUSED_VALUE]
        if at == 0:
            kept += [StackWarning(code=UNUSED_VALUE, message=m) for m in sorted(everywhere)]
        stack = part.stack.model_copy(update={"warnings": kept})
        out.append(RootParse(stack, part.files_parsed, part.secrets))
    return out


def _unused_extra_vars(
    base: Path, inventory: StackInventory, options: ParseOptions
) -> list[StackWarning]:
    """Warn about each extra var whose name no file of the playbooks has in it.

    Playbooks declare no variables, so a name that is written nowhere is the only sure sign of a
    slip of the pen.
    """
    left = {n: re.compile(rf"(?<![\w]){re.escape(n)}(?![\w])") for n in options.extra_vars}
    for root in inventory.ansible_roots if left else ():
        for path in walk_files(base / root, skip={".git"}):
            if not left:
                break
            if path.is_symlink() or path.stat().st_size > MAX_YAML_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            left = {n: word for n, word in left.items() if not word.search(text)}
    return [StackWarning(code=UNUSED_VALUE, message=unused_value(name)) for name in left]


def _framework_options(
    base: Path,
    roots: list[Path],
    options: ParseOptions,
    allow_external: bool,
    warnings: list[StackWarning],
) -> ParseOptions:
    """Keep the variable files that are there, looked up from any root."""
    folders = [d if (d := base / r).is_dir() else d.parent for r in roots]
    kept: list[Path] = []
    for given in options.var_files:
        if given.is_absolute():
            found = [given.resolve()]
        else:
            found = [(f / given).resolve() for f in dict.fromkeys([*folders, base])]
        inside = [
            f for f in found if f.is_relative_to(base) or (given.is_absolute() and allow_external)
        ]
        existing = next((f for f in inside if f.is_file()), None)
        if existing is not None:
            kept.append(existing)
            continue
        code, what = (
            ("var_file_missing", "was not found")
            if inside
            else ("var_file_outside_stack", "is outside the stack; not used")
        )
        warnings.append(StackWarning(code=code, message=f"variable file {given.as_posix()} {what}"))
    return options.model_copy(update={"var_files": kept})


def _prefixer(prefix: str) -> Callable[[str], str]:
    def rename(address: str) -> str:
        return prefix + address

    return rename


def _infixer(infix: str) -> Callable[[str], str]:
    def rename(address: str) -> str:
        return infix + address.removeprefix(ANSIBLE_PREFIX)

    return rename


def _rename(stack: ParsedStack, rename: Callable[[str], str]) -> ParsedStack:
    """Give every address of a root its place in the merged stack, wherever it is written.

    Placement names networks and subnets by address, and a value that refers to another
    resource holds its address in ``${...}`` and in its reason.
    """
    names = {r.address: rename(r.address) for r in stack.resources}
    resources = [_renamed_resource(r, names, rename) for r in stack.resources]
    edges = [
        Edge(source=rename(e.source), target=rename(e.target), kind=e.kind, attribute=e.attribute)
        for e in stack.edges
    ]
    unknowns = [
        u.model_copy(update={"address": rename(u.address)}) if u.address else u
        for u in stack.unknowns
    ]
    outputs = [
        o.model_copy(update={"targets": [rename(t) for t in o.targets]}) for o in stack.outputs
    ]
    states = [
        s.model_copy(update={"read_by": rename(s.read_by)}) if s.read_by else s
        for s in stack.states
    ]
    return stack.model_copy(
        update={
            "resources": resources,
            "edges": edges,
            "unknowns": unknowns,
            "outputs": outputs,
            "states": states,
        }
    )


def _from_root(part: RootParse, root: str) -> RootParse:
    """Write down which root offers each output and keeps each state."""
    named = {
        "outputs": [o.model_copy(update={"deployment": root}) for o in part.stack.outputs],
        "states": [s.model_copy(update={"deployment": root}) for s in part.stack.states],
    }
    return RootParse(part.stack.model_copy(update=named), part.files_parsed, part.secrets)


def _renamed_resource(
    resource: Resource, names: Mapping[str, str], rename: Callable[[str], str]
) -> Resource:
    attributes = {
        k: _renamed_value(v, names) if v.is_unknown else v for k, v in resource.attributes.items()
    }
    placement = resource.placement
    places = {
        key: _renamed_place(getattr(placement, key), names) for key in ("network_id", "subnet_id")
    }
    return resource.model_copy(
        update={
            "address": rename(resource.address),
            "derived_from": rename(resource.derived_from) if resource.derived_from else None,
            "attributes": attributes,
            "placement": placement.model_copy(update=places),
        }
    )


def _renamed_place(value: AttrValue, names: Mapping[str, str]) -> AttrValue:
    if value.is_unknown:
        return _renamed_value(value, names)
    found = value.value
    if isinstance(found, str) and found in names:
        return value.model_copy(update={"value": names[found]})
    if isinstance(found, list) and any(isinstance(v, str) and v in names for v in found):
        renamed = [names.get(v, v) if isinstance(v, str) else v for v in found]
        return value.model_copy(update={"value": renamed})
    return value


def _renamed_value(value: AttrValue, names: Mapping[str, str]) -> AttrValue:
    """Rename the addresses in an unknown value and its reason."""
    reason = value.reason
    if reason is not None and AFTER_APPLY in reason:
        parts = [p.removeprefix(AFTER_APPLY) for p in reason.split("; ")]
        reason = "; ".join(
            f"{AFTER_APPLY}{names[p]}" if p in names else original
            for p, original in zip(parts, reason.split("; "), strict=True)
        )
    return value.model_copy(update={"value": _renamed_text(value.value, names), "reason": reason})


def _renamed_text(value: JSONValue, names: Mapping[str, str]) -> JSONValue:
    if isinstance(value, str) and "${" in value:
        return _REFERENCE.sub(lambda m: _renamed_reference(m, names), value)
    if isinstance(value, list):
        return [_renamed_text(v, names) for v in value]
    if isinstance(value, dict):
        return {k: _renamed_text(v, names) for k, v in value.items()}
    return value


def _renamed_reference(match: re.Match[str], names: Mapping[str, str]) -> str:
    address, dot, attribute = match[1].rpartition(".")
    return f"${{{names[address]}{dot}{attribute}}}" if address in names else match[0]


def _merge(
    inventory: StackInventory,
    parts: list[RootParse],
    warnings: list[StackWarning],
    created_at: datetime,
) -> ParsedStack:
    resources: list[Resource] = []
    edges: dict[tuple[str, str, str, str], Edge] = {}
    unknowns: dict[str, UnknownRecord] = {}
    files: set[str] = set()
    config_tasks = 0
    for part in parts:
        resources.extend(with_first_type(with_region_code(r)) for r in part.stack.resources)
        for e in part.stack.edges:
            edges[(e.source, e.target, e.kind.value, e.attribute or "")] = e
        for u in part.stack.unknowns:
            unknowns[u.model_dump_json()] = u
        warnings.extend(part.stack.warnings)
        files.update(part.files_parsed)
        config_tasks += part.stack.inventory.config_tasks
    total = max(inventory.files_total, len(files))
    kind = inventory.kind
    if kind == "empty":  # pragma: no cover - StackParser.parse raises before merging
        raise StackNotFound
    return ParsedStack(
        schema_version=SCHEMA_VERSION,
        tool_version=__version__,
        stack_kind=kind,
        frameworks=list(inventory.roots),
        created_at=created_at,
        resources=sorted(resources, key=lambda r: r.address),
        edges=[edges[k] for k in sorted(edges)],
        unknowns=sorted(
            unknowns.values(), key=lambda u: (u.address or "", u.attribute or "", u.reason)
        ),
        outputs=[o for part in parts for o in part.stack.outputs],
        states=[s for part in parts for s in part.stack.states],
        inventory=InventoryStats(
            files_total=total,
            files_parsed=len(files),
            files_skipped=total - len(files),
            config_tasks=config_tasks,
        ),
        warnings=_sorted_warnings(warnings),
    )


def _sorted_warnings(warnings: list[StackWarning]) -> list[StackWarning]:
    unique = {w.model_dump_json(): w for w in warnings}
    return sorted(
        unique.values(),
        key=lambda w: (
            w.code,
            w.origin.file if w.origin else "",
            (w.origin.line or 0) if w.origin else 0,
            w.message,
        ),
    )
