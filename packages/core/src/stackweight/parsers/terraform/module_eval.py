"""Evaluate one module instance: variables, locals, providers, resources, data and calls.

Named values are evaluated in dependency order (``ordering.evaluation_order``). Members of a
reference cycle get a ``reference_cycle`` warning and read each other as unknown; their
resources are still listed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from stackweight.catalog.schema import DataSourceAssumption
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import StackWarning, StateStore, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import Source, Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.secrets import strings_in, without_values
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.expand import ExpandedInstance, base_address, expand_resource
from stackweight.parsers.terraform.hclvalues import (
    ComputedObject,
    EvalError,
    HclValue,
    from_json_value,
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
from stackweight.parsers.terraform.variables import (
    resolve_variables,
    sensitive_variables,
    value_files,
    variable_unknown_records,
)
from stackweight.parsers.terraform.vartypes import TypeConverter

MODULE_META = frozenset({"source", "version", "providers", "count", "for_each", "depends_on"})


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
    unsupported: set[str] = field(default_factory=set)
    states: list[StateStore] = field(default_factory=list)
    secrets: dict[str, set[str]] = field(default_factory=dict)
    """The texts in each root variable marked ``sensitive``."""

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
        self.module_targets: dict[str, dict[str, list[str]]] = {}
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
            self.ev, self._targets, state.resources, state.catalog_assumptions, call.inputs is None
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

    def _kept(self, resource: Resource, value: object) -> Resource:
        """Return a resource without what it got from variables marked ``sensitive``."""
        if not self.state.secrets or not isinstance(value, ComputedObject):
            return resource
        attributes = dict(resource.attributes)
        for name, held in resource.attributes.items():
            read = value.provenance.get(name)
            variables = read.variables if isinstance(read, Provenance) else frozenset()
            hide = {s for v in variables for s in self.state.secrets.get(v, ())}
            if hide:
                kept = without_values(held.value, hide)
                attributes[name] = held.model_copy(update={"value": kept})
        return resource.model_copy(update={"attributes": attributes})

    def _add_edge(self, edge: Edge) -> None:
        self.state.edges[(edge.source, edge.target, edge.kind.value, edge.attribute)] = edge

    def _variables(self) -> None:
        config, state = self.call.config, self.state
        if self.call.inputs is None:
            values = resolve_variables(config, state.root, state.options, self.ev)
            state.files_parsed.update(
                _rel(p, state.root)
                for p in value_files(config.path, state.options)
                if p.resolve().is_relative_to(state.root)
            )
            state.unknowns.extend(variable_unknown_records(values))
            for name in sensitive_variables(config):
                state.secrets[name] = strings_in(values[name].value)
            for name, attr in values.items():
                self.var[name] = (
                    Unknown.of(attr.reason or name)
                    if attr.is_unknown
                    else from_json_value(attr.value)
                )
                sources = frozenset({attr.source})
                self.provenance[f"var.{name}"] = Provenance(sources, frozenset({name}))
            return
        converter = TypeConverter(lambda node: self.ev.evaluate_node(node, Scope()))
        for block in config.blocks:
            if block.kind is not BlockKind.VARIABLE:
                continue
            name = block.labels[0]
            given = self.call.inputs.get(name)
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
            self.var[name] = value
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
            self.local_targets[name] = self._collect(block.body[name], self.scope)
            if not poisoned:
                self.local[name] = detail.value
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
            result = self.builder.build(block, inst, self.providers)
            built.append((inst, result.value))
            self.state.unknowns.extend(result.unknowns)
            for edge in result.edges:
                self._add_edge(edge)
            if result.resource is not None:
                self.state.resources[inst.address] = self._kept(result.resource, result.value)
            elif block.labels[0] == REMOTE_STATE:
                values = result.value if isinstance(result.value, dict) else {}
                folder = _rel(self.state.root_module, self.state.root)
                self.state.states.append(read_store(inst.address, values, folder))
            else:
                self.state.unsupported.add(block.labels[0])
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
        built: list[tuple[ExpandedInstance, HclValue]] = []
        targets: dict[str, list[str]] = {}
        for inst in instances:
            value, out_targets = self._module_instance(block, inst)
            built.append((inst, value))
            for output, addresses in out_targets.items():
                targets.setdefault(output, []).extend(addresses)
        self.module_targets[name] = targets
        if not poisoned:
            placeholder = instances[0].count_unknown if instances else None
            kind = instances[0].count_attribute if instances else None
            self._store(f"module.{name}", scope_value(kind, built, placeholder))

    def _module_instance(
        self, block: RawBlock, inst: ExpandedInstance
    ) -> tuple[HclValue, dict[str, list[str]]]:
        state, name = self.state, block.labels[0]
        source = self.ev.evaluate(inst.body.get("source"), inst.scope)
        if not isinstance(source, str):
            return self._unresolved(inst, "module source must be a literal string")
        call_names = [*self.call.call_names, name]
        path = state.resolver.resolve(source, self.call.config.path, module_key(call_names))
        if isinstance(path, Unknown):
            return self._unresolved(inst, path.reason_text())
        cycle = state.resolver.check_cycle(path, self.call.call_stack, block.origin)
        if cycle is not None:
            state.warnings.append(cycle)
            return Unknown.of(cycle.message), {}
        inputs = {
            k: self.ev.evaluate_detailed(v, inst.scope)
            for k, v in inst.body.items()
            if k not in MODULE_META
        }
        mapping = inst.body.get("providers")
        child = ModuleCall(
            config=state.load(path),
            prefix=inst.address,
            call_names=call_names,
            call_stack=[*self.call.call_stack, path],
            providers=self.providers.for_module(mapping if isinstance(mapping, dict) else None),
            inputs=inputs,
        )
        result = ModuleEvaluator(state, child).run()
        reason = f"module output not available: {inst.address}.{{name}}"
        return ComputedObject(result.outputs, inst.address, reason), result.output_targets

    def _unresolved(
        self, inst: ExpandedInstance, reason: str
    ) -> tuple[HclValue, dict[str, list[str]]]:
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
                outputs[block.labels[0]] = self.ev.evaluate(expr, self.scope)
                targets[block.labels[0]] = self._collect(expr, self.scope)
        return ModuleResult(outputs, targets)

    def _collect(self, expr: object, scope: Scope) -> list[str]:
        found: list[str] = []
        for ref in find_references(expr):
            found.extend(a for a in self._targets(ref, scope) if a not in found)
        return found

    def _targets(self, ref: Reference, scope: Scope) -> list[str]:
        """Resource addresses a reference points at, narrowed by its index when known."""
        if ref.key.startswith(("var.", "each.")):
            return []
        if ref.key.startswith("local."):
            return list(self.local_targets.get(ref.key.removeprefix("local."), []))
        if ref.key.startswith("module."):
            outputs = self.module_targets.get(ref.key.removeprefix("module."), {})
            if ref.output is not None:
                return list(outputs.get(ref.output, []))
            return [a for addresses in outputs.values() for a in addresses]
        instances = self.instances.get(ref.key, [])
        if ref.index is not None:
            key = self.ev.evaluate_node(ref.index, scope)
            chosen = [a for k, a in instances if k == key and not isinstance(key, Unknown)]
            if chosen:
                return chosen
        return [a for _, a in instances]


def _rel(path: Path, base: Path) -> str:
    """Relative POSIX path from ``base`` to ``path`` (``.`` when equal, ``../x`` when beside)."""
    return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()
