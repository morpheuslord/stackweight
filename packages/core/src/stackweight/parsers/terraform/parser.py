"""``TerraformParser``: turn a Terraform root module into a ``ParsedStack``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from stackweight.catalog.schema import DataSourceAssumption
from stackweight.hiding.files import secrets_of_files
from stackweight.hiding.values import Hider
from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    InventoryStats,
    ParsedStack,
    StackOutput,
    StackWarning,
    StateStore,
)
from stackweight.models.values import JSONValue
from stackweight.parsers.base import UNUSED_VALUE, ParseOptions, RootParse, unused_value
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.fn_secret import secret_functions
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.hclvalues import to_json_value
from stackweight.parsers.terraform.loader import LABELS_KEY, BlockKind, ModuleConfig
from stackweight.parsers.terraform.module_eval import (
    ModuleCall,
    ModuleEvaluator,
    ModuleResult,
    ParseState,
)
from stackweight.parsers.terraform.modules import OUTSIDE_STACK, ModuleResolver
from stackweight.parsers.terraform.providers import ProviderConfigs
from stackweight.parsers.terraform.remote_state import own_store, stack_outputs
from stackweight.parsers.terraform.scope import Scope
from stackweight.version import __version__


def _utc_now() -> datetime:
    return datetime.now(UTC)


_NO_CLOUD: Final = (
    "archive_",
    "cloudinit_",
    "external",
    "http",
    "local_",
    "null_",
    "random_",
    "template_",
    "terraform_",
    "time_",
    "tls_",
)
"""Types of the providers that only compute, wait or write files where Terraform runs."""


class TerraformParser:
    """Parses a Terraform configuration without running Terraform or calling any cloud.

    Every value the parser cannot know statically is recorded as unknown with a reason; one bad
    expression or file never fails the whole parse.
    """

    kind = "terraform"

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utc_now,
        catalog_assumptions: Mapping[str, DataSourceAssumption] | None = None,
    ) -> None:
        """Create a parser.

        Args:
            clock: returns the scan time (``created_at`` and ``timestamp()``).
            catalog_assumptions: assumed attribute values per data source type, from the
                catalog; data sources not listed need a live lookup and stay unknown.
        """
        self.clock = clock
        self.catalog_assumptions = dict(catalog_assumptions or {})

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the root module in ``root``; no file outside ``root`` is read."""
        return self.parse_root(root, root, options)

    def parse_root(self, module_dir: Path, stack_root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the root module in ``module_dir`` of a stack extracted to ``stack_root``.

        Files, modules and ``file()`` reads must stay inside ``stack_root``.
        """
        return self.parse_root_with_files(module_dir, stack_root, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse like :meth:`parse_root` and also return the files read.

        Args:
            root_dir: The root module directory.
            stack_root: The stack root; nothing outside it is read.
            options: Variable files, overrides and the workspace.

        Returns:
            The parsed stack and the files read, relative to ``stack_root``.
        """
        module_dir = root_dir
        scan_time = self.clock()
        stack_root, module_dir = stack_root.resolve(), module_dir.resolve()
        functions = default_registry(stack_root, scan_time)
        hider = Hider()
        for function in secret_functions(hider):
            functions.register(function)
        evaluator = TerraformEvaluator(functions)
        state = ParseState(
            root=stack_root,
            root_module=module_dir,
            options=options,
            evaluator=evaluator,
            resolver=ModuleResolver(stack_root, module_dir),
            catalog_assumptions=self.catalog_assumptions,
            hider=hider,
        )
        config = state.load(module_dir)
        call = ModuleCall(
            config=config,
            prefix="",
            call_names=[],
            call_stack=[module_dir],
            providers=ProviderConfigs({}, evaluator),
        )
        found = ModuleEvaluator(state, call).run()
        stack = self._assemble(state, scan_time)
        extra = {"outputs": _outputs(config, found), "states": _states(state, config, module_dir)}
        texts = functions.sandbox.texts if functions.sandbox is not None else ()
        files = frozenset(state.files_parsed)
        secrets = secrets_of_files(texts) | state.hider.found
        return RootParse(stack.model_copy(update=extra), files, secrets)

    def _assemble(self, state: ParseState, scan_time: datetime) -> ParsedStack:
        resources = sorted(state.resources.values(), key=lambda r: r.address)
        known = set(state.resources)
        edges = sorted(
            (e for e in state.edges.values() if e.source in known and e.target in known),
            key=lambda e: (e.source, e.target, e.kind.value, e.attribute or ""),
        )
        warnings = [*state.warnings, *_left_out(state)]
        declared = {
            b.labels[0]
            for b in state.load(state.root_module).blocks
            if b.kind is BlockKind.VARIABLE and b.labels
        }
        warnings += [
            StackWarning(code=UNUSED_VALUE, message=unused_value(name))
            for name in state.options.var_overrides
            if name not in declared
        ]
        unknowns = sorted(
            {u.model_dump_json(): u for u in state.unknowns}.values(),
            key=lambda u: (u.address or "", u.attribute or "", u.reason),
        )
        total = sum(1 for p in state.root.rglob("*") if p.is_file())
        parsed = len(state.files_parsed)
        return ParsedStack(
            schema_version=SCHEMA_VERSION,
            tool_version=__version__,
            stack_kind="terraform",
            frameworks=["terraform"],
            created_at=scan_time,
            resources=resources,
            edges=edges,
            unknowns=unknowns,
            inventory=InventoryStats(
                files_total=total, files_parsed=parsed, files_skipped=total - parsed
            ),
            warnings=sorted(
                warnings,
                key=lambda w: (
                    w.code,
                    w.origin.file if w.origin else "",
                    (w.origin.line or 0) if w.origin else 0,
                    w.message,
                ),
            ),
        )


def _left_out(state: ParseState) -> list[StackWarning]:
    """Name what the code declares that is in no figure: modules not there, types not known."""
    out = [
        StackWarning(
            code="module_missing",
            message=f"{reason}, so what module {name} makes is not counted; "
            f"{_module_advice(reason)}",
            origin=origin,
            what=f"module {name}",
            count=count,
        )
        for (name, reason, origin), count in state.missing.items()
    ]
    for type_, origins in sorted(state.unsupported.items()):
        if type_.startswith(_NO_CLOUD):
            continue
        out.append(
            StackWarning(
                code="unsupported_provider",
                message=f"{len(origins)} of type {type_} not counted: this version does not read "
                "that provider",
                origin=origins[0],
                what=type_,
                count=len(origins),
            )
        )
    return out


def _module_advice(reason: str) -> str:
    if reason.startswith(OUTSIDE_STACK):
        return "read a folder that holds both"
    if "literal string" in reason:
        return "write the source as plain text"
    if "./" in reason:
        return "check the path"
    return "run terraform get first, so that .terraform/modules holds it"


def _outputs(config: ModuleConfig, found: ModuleResult) -> list[StackOutput]:
    sensitive = {
        b.labels[0]
        for b in config.blocks
        if b.kind is BlockKind.OUTPUT and str(b.body.get("sensitive", "false")).lower() != "false"
    }
    return stack_outputs(found.outputs, found.output_targets, sensitive)


def _states(state: ParseState, config: ModuleConfig, module_dir: Path) -> list[StateStore]:
    """Return where this root keeps its state, then the states it reads."""

    def plain(block: object) -> JSONValue:
        entries = block if isinstance(block, list) else [block]
        out: list[JSONValue] = []
        for entry in entries:
            values = to_json_value(state.evaluator.evaluate(entry, Scope()))
            if isinstance(values, dict) and isinstance(entry, dict):
                out.append({**values, LABELS_KEY: list(entry.get(LABELS_KEY) or [])})
        return out

    blocks = [
        {k: plain(v) for k, v in b.body.items() if k in ("backend", "cloud")}
        for b in config.blocks
        if b.kind is BlockKind.TERRAFORM
    ]
    folder = module_dir.relative_to(state.root).as_posix()
    own = own_store(blocks, folder, state.options.workspace)
    return [own, *state.states]
