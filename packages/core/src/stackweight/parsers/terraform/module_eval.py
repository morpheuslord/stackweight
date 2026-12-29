"""Evaluate one module instance: variables, locals, providers, resources, data and calls.

Named values are evaluated in dependency order (``ordering.evaluation_order``). Members of a
reference cycle get a ``reference_cycle`` warning and read each other as unknown; their
resources are still listed.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from stackweight.catalog.schema import DataSourceAssumption
from stackweight.hiding.values import Hider
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import StackWarning, StateStore, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import Origin, Source, Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.expand import ExpandedInstance, base_address, expand_resource
from stackweight.parsers.terraform.hclvalues import (
    ComputedObject,
    EvalError,
    HclValue,
    from_json_value,
    limited,
)
from stackweight.parsers.terraform.instances import InstanceBuilder, scope_value
from stackweight.parsers.terraform.loader import BlockKind, ModuleConfig, RawBlock, load_module
from stackweight.parsers.terraform.modules import ModuleResolver, module_key
from stackweight.parsers.terraform.ordering import evaluation_order
from stackweight.parsers.terraform.providers import (
    PROVIDER_LOCAL_NAMES,
    ProviderConfigs,
    provider_of,
)
from stackweight.parsers.terraform.references import Reference, find_references, reference_keys
from stackweight.parsers.terraform.remote_state import REMOTE_STATE, read_store
from stackweight.parsers.terraform.scope import Provenance, Scope
from stackweight.parsers.terraform.targets import TargetFinder
from stackweight.parsers.terraform.variables import (
    is_nullable,
    is_sensitive,
    resolve_variables,
    unknown_record_for,
    value_files,
    variable_unknown_records,
)
from stackweight.parsers.terraform.vartypes import TypeConverter

MODULE_META = frozenset({"source", "version", "providers", "count", "for_each", "depends_on"})


MAX_BLOCKS: Final = 50_000
"""Most modules and resources, each instance counted, that one root may make."""


@dataclass(slots=True)
class ParseState:
    """Everything one parse collects across modules."""

    root: Path
    root_module: Path
    options: ParseOptions
    evaluator: TerraformEvaluator
    resolver: ModuleResolver
    catalog_assumptions: Mapping[str, DataSourceAssumption]
    resources: dict[str, Resource] = field(default_factory=dict)
    edges: dict[tuple[str, str, str, str | None], Edge] = field(default_factory=dict)
    unknowns: list[UnknownRecord] = field(default_factory=list)
    warnings: list[StackWarning] = field(default_factory=list)
    files_parsed: set[str] = field(default_factory=set)
    modules: dict[Path, ModuleConfig] = field(default_factory=dict)
    unsupported: dict[str, list[Origin]] = field(default_factory=dict)
    missing: dict[tuple[str, str, Origin], int] = field(default_factory=dict)
    states: list[StateStore] = field(default_factory=list)
    hider: Hider = field(default_factory=Hider)
    built: int = 0

    def full(self, origin: Origin) -> bool:
        """Count one more module or resource; past the limit, say so once and return ``True``.

        Modules that call others twice double with every level, which no machine gets through.
        """
        self.built += 1
        if self.built == MAX_BLOCKS + 1:
            message = f"more than {MAX_BLOCKS} modules and resources; the rest is left out"
            origin = Origin(file=origin.file, line=origin.line)
            self.warnings.append(
                StackWarning(code="too_many_resources", message=message, origin=origin)
            )
        return self.built > MAX_BLOCKS

    def load(self, path: Path) -> ModuleConfig:
        """Load a module directory once and record its files and warnings."""
        if path not in self.modules:
            config = load_module(path, self.root)
            self.modules[path] = config
            self.files_parsed.update(config.files)
            self.warnings.extend(config.warnings)
        return self.modules[path]


@dataclass(slots=True)
class ModuleCall:
    """How a module instance is called."""

    config: ModuleConfig
    prefix: str
    call_names: list[str]
    call_stack: list[Path]
    providers: ProviderConfigs
    inputs: dict[str, Evaluation] | None = None
    input_targets: Mapping[str, list[str]] = field(default_factory=dict)


@dataclass(slots=True)
class ModuleResult:
    """Outputs of a module instance and the resources each output references."""

    outputs: dict[str, HclValue]
    output_targets: dict[str, list[str]]


class ModuleEvaluator:
    """Evaluates one module instance into the shared ``ParseState``."""

    def __init__(self, state: ParseState, call: ModuleCall) -> None:
        """Prepare the scope of the module instance described by ``call``."""
        self.state, self.call = state, call
        self.ev = state.evaluator
        self.var: dict[str, HclValue] = {}
        self.local: dict[str, HclValue] = {}
        self.resources: dict[str, dict[str, HclValue]] = {}
        self.data: dict[str, dict[str, HclValue]] = {}
        self.module: dict[str, HclValue] = {}
        self.provenance: dict[str, Provenance] = {}
        self.instances: dict[str, list[tuple[int | str | None, str]]] = {}
        self.local_targets: dict[str, list[str]] = {}
        self.module_targets: dict[str, list[tuple[int | str | None, dict[str, list[str]]]]] = {}
        self.cyclic: list[ExpandedInstance] = []
        self.providers = call.providers
        root = state.root_module
        self.scope = Scope(
            var=self.var,
            local=self.local,
            resources=self.resources,
            data=self.data,
            module=self.module,
            path={
                "module": _rel(call.config.path, root),
                "root": ".",
                "cwd": _rel(root, state.root),
            },
            terraform={"workspace": state.options.workspace},
            provenance=self.provenance,
        )
        self.builder = InstanceBuilder(
            self.ev,
            TargetFinder(self.ev, self._targets, state.resources),
            state.resources,
            state.catalog_assumptions,
            call.inputs is None,
            state.hider,
        )

    def run(self) -> ModuleResult:
        """Evaluate the module and return its outputs."""
        self._variables()
        blocks, graph = self._graph()
        order, cycles = evaluation_order(graph)
        poisoned: set[str] = set()
        for cycle in cycles:
            poisoned.update(cycle)
            reason = "reference cycle: " + " -> ".join([*cycle, cycle[0]])
            self.state.warnings.append(
                StackWarning(code="reference_cycle", message=reason, origin=blocks[cycle[0]].origin)
            )
            for node in cycle:
                self._store(node, Unknown.of(reason))
        for node in order:
            self._evaluate(node, blocks[node], poisoned=node in poisoned)
        for inst in self.cyclic:
            for edge in self.builder.edges(inst):
                self._add_edge(edge)
        return self._outputs()

    def _add_edge(self, edge: Edge) -> None:
        self.state.edges[(edge.source, edge.target, edge.kind.value, edge.attribute)] = edge

    def _variables(self) -> None:
        config, state = self.call.config, self.state
        converter = TypeConverter(lambda node: self.ev.evaluate_node(node, Scope()))
        if self.call.inputs is None:
            broken: dict[Path, str] = {}
            values = resolve_variables(
                config, state.root, state.options, self.ev, state.hider, broken
            )
            state.warnings.extend(
                StackWarning(
                    code="var_file_unreadable",
                    message=f"none of the values in variable file {p.name} is used: {why}",
                    origin=Origin(file=_rel(p, state.root)),
                )
                for p, why in broken.items()
            )
            state.files_parsed.update(
                _rel(p, state.root)
                for p in value_files(config.path, state.options)
                if p.resolve().is_relative_to(state.root)
            )
            state.unknowns.extend(variable_unknown_records(values))
            types = {b.labels[0]: b.body.get("type") for b in config.blocks if _is_variable(b)}
            for name, attr in values.items():
                self.var[name] = (
                    Unknown.of(attr.reason or name)
                    if attr.is_unknown
                    else _typed_again(from_json_value(attr.value), types[name], converter)
                )
                sources = frozenset({attr.source})
                self.provenance[f"var.{name}"] = Provenance(sources, frozenset({name}))
            return
        for block in filter(_is_variable, config.blocks):
            name = block.labels[0]
            given = self.call.inputs.get(name)
            if given is not None and given.value is None and not is_nullable(block.body):
                given = None  # null then asks for the default
            if given is None and "default" in block.body:
                given = Evaluation(
                    self.ev.evaluate(block.body["default"], Scope()),
                    Provenance(frozenset({Source.DEFAULT})),
                )
            if given is None:
                reason = f"module input not set: {self.call.prefix}.var.{name}"
                given = Evaluation(Unknown.of(reason), Provenance())
            try:
                value = converter.convert(given.value, block.body.get("type"))
            except EvalError as exc:
                value = Unknown.of(f"variable {name}: {exc}")
            secret = is_sensitive(block.body)
            hide = state.hider.secret if secret else state.hider.named
            self.var[name] = hide(value, name)
            self.provenance[f"var.{name}"] = given.provenance

    def _graph(self) -> tuple[dict[str, RawBlock], dict[str, set[str]]]:
        blocks: dict[str, RawBlock] = {}
        exprs: dict[str, object] = {}
        for block in self.call.config.blocks:
            if block.kind is BlockKind.LOCALS:
                for name, expr in block.body.items():
                    blocks[f"local.{name}"], exprs[f"local.{name}"] = block, expr
            elif block.kind is BlockKind.PROVIDER:
                alias = block.body.get("alias")
                key = f"provider:{block.labels[0]}:{alias}"
                blocks[key], exprs[key] = block, block.body
            elif block.kind in (BlockKind.RESOURCE, BlockKind.DATA, BlockKind.MODULE):
                key = base_address(block, "")
                blocks[key], exprs[key] = block, block.body
        graph = {key: reference_keys(expr) for key, expr in exprs.items()}
        providers = [k for k in blocks if k.startswith("provider:")]
        for key, block in blocks.items():
            if block.kind is BlockKind.MODULE:
                graph[key].update(providers)
            elif block.kind in (BlockKind.RESOURCE, BlockKind.DATA):
                cloud = provider_of(block.labels[0])
                local = PROVIDER_LOCAL_NAMES[cloud] if cloud else None
                graph[key].update(k for k in providers if k.startswith(f"provider:{local}:"))
        return blocks, graph

    def _store(self, node: str, value: HclValue) -> None:
        if node.startswith("local."):
            self.local[node.removeprefix("local.")] = value
        elif node.startswith("module."):
            self.module[node.removeprefix("module.")] = value
        elif node.startswith("data."):
            _, type_, name = node.split(".", 2)
            self.data.setdefault(type_, {})[name] = value
        elif not node.startswith("provider:"):
            type_, name = node.split(".", 1)
            self.resources.setdefault(type_, {})[name] = value

    def _evaluate(self, node: str, block: RawBlock, *, poisoned: bool) -> None:
        if node.startswith("local."):
            name = node.removeprefix("local.")
            detail = self.ev.evaluate_detailed(block.body[name], self.scope)
            detail = replace(detail, value=limited(detail.value))
            self.local_targets[name] = self._collect(block.body[name], self.scope)
            if not poisoned:
                self.local[name] = self.state.hider.named(detail.value, name)
                self.provenance[node] = detail.provenance
        elif node.startswith("provider:"):
            own = ProviderConfigs.from_blocks([block], self.scope, self.ev)
            self.providers = self.providers.with_own(own)
        elif block.kind is BlockKind.MODULE:
            self._module_call(block, poisoned=poisoned)
        else:
            self._resource(node, block, poisoned=poisoned)

    def _resource(self, node: str, block: RawBlock, *, poisoned: bool) -> None:
        instances = expand_resource(block, self.scope, self.ev, self.call.prefix)
        built: list[tuple[ExpandedInstance, HclValue]] = []
        for inst in instances:
            if self.state.full(block.origin):
                break
            result = self.builder.build(block, inst, self.providers)
            built.append((inst, result.value))
            self.state.unknowns.extend(result.unknowns)
            for edge in result.edges:
                self._add_edge(edge)
            if result.resource is not None:
                self.state.resources[inst.address] = result.resource
            elif block.labels[0] == REMOTE_STATE:
                values = result.value if isinstance(result.value, dict) else {}
                folder = _rel(self.state.root_module, self.state.root)
                self.state.states.append(read_store(inst.address, values, folder))
            elif block.kind is BlockKind.RESOURCE:
                self.state.unsupported.setdefault(block.labels[0], []).append(block.origin)
        self.instances[node] = [(inst.key, inst.address) for inst in instances]
        if poisoned:
            self.cyclic.extend(instances)
        else:
            placeholder = instances[0].count_unknown if instances else None
            kind = instances[0].count_attribute if instances else None
            self._store(node, scope_value(kind, built, placeholder))

    def _module_call(self, block: RawBlock, *, poisoned: bool) -> None:
        name = block.labels[0]
        instances = expand_resource(block, self.scope, self.ev, self.call.prefix)
        for inst in instances:
            if inst.count_unknown is not None and inst.count_attribute is not None:
                self._count_not_known(inst, inst.count_attribute, inst.count_unknown)
        built: list[tuple[ExpandedInstance, HclValue]] = []
        targets: list[tuple[int | str | None, dict[str, list[str]]]] = []
        for inst in instances:
            value, out_targets = self._module_instance(block, inst)
            built.append((inst, value))
            targets.append((inst.key, out_targets))
        self.module_targets[name] = targets
        if not poisoned:
            placeholder = instances[0].count_unknown if instances else None
            kind = instances[0].count_attribute if instances else None
            self._store(f"module.{name}", scope_value(kind, built, placeholder))

    def _count_not_known(self, inst: ExpandedInstance, attribute: str, unknown: Unknown) -> None:
        """Say that everything in the module is counted once because nobody knows how often."""
        detail = self.ev.evaluate_detailed(inst.count_expression, inst.scope)
        record = unknown_record_for(
            inst.address,
            attribute,
            inst.count_expression,
            Evaluation(unknown, detail.provenance),
            static_vars=not self.call.call_names,
        )
        # A module is no resource, so its count can only be given through the variable.
        self.state.unknowns.append(record.model_copy(update={"fillable": False}))

    def _module_instance(
        self, block: RawBlock, inst: ExpandedInstance
    ) -> tuple[HclValue, dict[str, list[str]]]:
        state, name = self.state, block.labels[0]
        if state.full(block.origin):
            return Unknown.of(f"more than {MAX_BLOCKS} modules and resources"), {}
        source = self.ev.evaluate(inst.body.get("source"), inst.scope)
        if not isinstance(source, str):
            return self._unresolved(block, inst, "module source must be a literal string")
        call_names = [*self.call.call_names, name]
        path = state.resolver.resolve(source, self.call.config.path, module_key(call_names))
        if isinstance(path, Unknown):
            return self._unresolved(block, inst, path.reason_text())
        cycle = state.resolver.check_cycle(path, self.call.call_stack, block.origin)
        if cycle is not None:
            state.warnings.append(cycle)
            return Unknown.of(cycle.message), {}
        inputs = {
            k: replace(found, value=limited(found.value))
            for k, v in inst.body.items()
            if k not in MODULE_META
            for found in (self.ev.evaluate_detailed(v, inst.scope),)
        }
        self._arguments_nobody_takes(block, inputs.keys(), state.load(path))
        mapping = inst.body.get("providers")
        child = ModuleCall(
            config=state.load(path),
            prefix=inst.address,
            call_names=call_names,
            call_stack=[*self.call.call_stack, path],
            providers=self.providers.for_module(
                mapping if isinstance(mapping, dict) else None, inst.scope
            ),
            inputs=inputs,
            input_targets=self.builder.links.targets(inst, {k: v.value for k, v in inputs.items()}),
        )
        result = ModuleEvaluator(state, child).run()
        reason = f"module output not available: {inst.address}.{{name}}"
        return ComputedObject(result.outputs, inst.address, reason), result.output_targets

    def _arguments_nobody_takes(
        self, block: RawBlock, given: Iterable[str], config: ModuleConfig
    ) -> None:
        """Warn about arguments the module has no variable for: mostly, a file of it is missing."""
        known = {b.labels[0] for b in config.blocks if _is_variable(b)}
        unknown = sorted(set(given) - known)
        if not unknown or config.skipped:
            return
        what = f"module {block.labels[0]}"
        warning = StackWarning(
            code="module_argument_unknown",
            message=(
                f"{what} is given {', '.join(unknown)}, which it has no variable for. Terraform "
                "refuses that. Check the name, and that every file of the module is there"
            ),
            origin=Origin(file=block.origin.file, line=block.origin.line),
            what=what,
        )
        if warning not in self.state.warnings:
            self.state.warnings.append(warning)

    def _unresolved(
        self, block: RawBlock, inst: ExpandedInstance, reason: str
    ) -> tuple[HclValue, dict[str, list[str]]]:
        key = (block.labels[0], reason, block.origin)
        self.state.missing[key] = self.state.missing.get(key, 0) + 1
        self.state.unknowns.append(
            UnknownRecord(address=inst.address, attribute="source", reason=reason, fillable=False)
        )
        return Unknown.of(reason), {}

    def _outputs(self) -> ModuleResult:
        outputs: dict[str, HclValue] = {}
        targets: dict[str, list[str]] = {}
        for block in self.call.config.blocks:
            if block.kind is BlockKind.OUTPUT:
                expr = block.body.get("value")
                outputs[block.labels[0]] = limited(self.ev.evaluate(expr, self.scope))
                targets[block.labels[0]] = self._collect(expr, self.scope)
        return ModuleResult(outputs, targets)

    def _collect(self, expr: object, scope: Scope) -> list[str]:
        found: list[str] = []
        for ref in find_references(expr):
            found.extend(a for a in self._targets(ref, scope) if a not in found)
        return found

    def _targets(self, ref: Reference, scope: Scope) -> list[str]:
        """Resource addresses a reference points at, narrowed by its index when known."""
        if ref.key.startswith("each."):
            return []
        if ref.key.startswith("var."):
            return list(self.call.input_targets.get(ref.key.removeprefix("var."), []))
        if ref.key.startswith("local."):
            return list(self.local_targets.get(ref.key.removeprefix("local."), []))
        if ref.key.startswith("module."):
            calls = self._chosen(
                ref, self.module_targets.get(ref.key.removeprefix("module."), []), scope
            )
            return [
                a
                for outputs in calls
                for output, addresses in outputs.items()
                if ref.output in (None, output)
                for a in addresses
            ]
        return self._chosen(ref, self.instances.get(ref.key, []), scope)

    def _chosen[T](
        self, ref: Reference, instances: list[tuple[int | str | None, T]], scope: Scope
    ) -> list[T]:
        """Return the instance an index picks, or all of them when it does not say."""
        if ref.index is not None:
            key = self.ev.evaluate_node(ref.index, scope)
            chosen = [i for k, i in instances if k == key and not isinstance(key, Unknown)]
            if chosen:
                return chosen
        return [i for _, i in instances]


def _typed_again(value: HclValue, type_expr: object, converter: TypeConverter) -> HclValue:
    """Return a root variable's value with its sets, which JSON does not have.

    A secret number was hidden behind a text by now and stays that.
    """
    try:
        return converter.convert(value, type_expr)
    except EvalError:
        return value


def _is_variable(block: RawBlock) -> bool:
    return block.kind is BlockKind.VARIABLE


def _rel(path: Path, base: Path) -> str:
    """Relative POSIX path from ``base`` to ``path`` (``.`` when equal, ``../x`` when beside)."""
    return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()
