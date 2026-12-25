"""Turn one expanded resource or data instance into a ``Resource``, its edges and unknowns."""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from stackweight.catalog.schema import DataSourceAssumption
from stackweight.hiding.values import Hider
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Origin, Unknown
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.expand import ExpandedInstance
from stackweight.parsers.terraform.grammar import ExpressionSyntaxError, parse_expression
from stackweight.parsers.terraform.hclvalues import (
    Assumed,
    ComputedObject,
    HclValue,
    find_unknown,
    from_json_value,
)
from stackweight.parsers.terraform.loader import BLOCK_MARKER, BlockKind, RawBlock
from stackweight.parsers.terraform.placement import build_placement
from stackweight.parsers.terraform.providers import (
    DATA_LOOKUP_REASON,
    ProviderConfigs,
    attr_value,
    evaluate_data_source,
    provider_of,
)
from stackweight.parsers.terraform.references import Reference, find_references
from stackweight.parsers.terraform.remote_state import REMOTE_STATE
from stackweight.parsers.terraform.scope import Preevaluated, Scope
from stackweight.parsers.terraform.secrets import without_secrets
from stackweight.parsers.terraform.syntax import Conditional
from stackweight.parsers.terraform.variables import unknown_record_for
from stackweight.providers import canonical_type

META_ARGUMENTS = frozenset(
    {"count", "for_each", "provider", "depends_on", "lifecycle", "provisioner", "connection"}
)
AFTER_APPLY = "known after apply: "

type TargetResolver = Callable[[Reference, Scope], list[str]]


@dataclass(slots=True)
class BuiltInstance:
    """The outputs of building one instance."""

    value: HclValue
    resource: Resource | None
    edges: list[Edge] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class InstanceBuilder:
    """Builds instances of one module, with the collaborators they need."""

    evaluator: TerraformEvaluator
    resolve_targets: TargetResolver
    resources: Mapping[str, Resource]
    catalog_assumptions: Mapping[str, DataSourceAssumption]
    is_root: bool
    hider: Hider

    def build(
        self, block: RawBlock, inst: ExpandedInstance, providers: ProviderConfigs
    ) -> BuiltInstance:
        """Evaluate the instance's arguments and build its resource and edges."""
        type_ = block.labels[0]
        attrs: dict[str, AttrValue] = {}
        values: dict[str, HclValue] = {}
        provenance: dict[str, object] = {}
        out = BuiltInstance(value=None, resource=None)
        for key, expr in inst.body.items():
            if key in META_ARGUMENTS:
                continue
            detail = self.evaluator.evaluate_detailed(expr, inst.scope)
            detail = replace(detail, value=self.hider.named(detail.value, key))
            attrs[key] = attr_value(detail, block.origin)
            values[key] = detail.value
            provenance[key] = detail.provenance
            if attrs[key].is_unknown and not _only_after_apply(detail.value):
                out.unknowns.append(
                    unknown_record_for(inst.address, key, expr, detail, static_vars=self.is_root)
                )
        if inst.count_unknown is not None and inst.count_attribute is not None:
            detail = self.evaluator.evaluate_detailed(inst.count_expression, inst.scope)
            detail = Evaluation(inst.count_unknown, detail.provenance)
            out.unknowns.append(
                unknown_record_for(
                    inst.address,
                    inst.count_attribute,
                    inst.count_expression,
                    detail,
                    static_vars=self.is_root,
                )
            )
        targets = self._targets(inst)
        out.edges = _edges(inst.address, targets)
        cloud = provider_of(type_)
        region = providers.region_for(type_, inst.body, inst.scope) if cloud else None
        if block.kind is BlockKind.DATA:
            attrs = evaluate_data_source(type_, attrs, self.catalog_assumptions, region)
            out.value = _data_value(inst.address, type_, attrs, values, provenance)
        else:
            out.value = ComputedObject(values, inst.address, provenance=provenance)
        if cloud is None or region is None:
            return out
        if block.kind is not BlockKind.DATA:
            attrs |= providers.all_tags(type_, inst.body, attrs)
        out.resource = Resource(
            address=inst.address,
            provider=cloud,
            type=canonical_type(type_),
            name=block.labels[1],
            mode="data" if block.kind is BlockKind.DATA else "managed",
            attributes=without_secrets(type_, attrs),
            placement=build_placement(region, attrs, targets, self.resources),
            conditional=_is_conditional(block),
            source_ref=Origin(file=block.origin.file, line=block.origin.line),
        )
        return out

    def edges(self, inst: ExpandedInstance) -> list[Edge]:
        """Return the reference edges of an instance built earlier."""
        return _edges(inst.address, self._targets(inst))

    def _targets(self, inst: ExpandedInstance) -> dict[str, list[str]]:
        """Referenced resource addresses per attribute path, in first-seen order."""
        paths: dict[str, list[str]] = {}
        expansion = inst.count_attribute
        each_source = inst.each_source
        if expansion is not None:
            source = each_source if each_source is not None else inst.count_expression
            self._collect(paths, expansion, source, inst.scope)
        for key, expr in inst.body.items():
            if key in ("lifecycle", "provisioner", "connection", "provider"):
                continue
            self._collect(paths, key, expr, inst.scope, each_source)
            for sub, sub_expr in _nested(expr):
                self._collect(paths, f"{key}.{sub}", sub_expr, inst.scope, each_source)
        return paths

    def _collect(
        self,
        paths: dict[str, list[str]],
        path: str,
        expr: object,
        scope: Scope,
        each_source: object = None,
    ) -> None:
        found = paths.setdefault(path, [])
        prune = functools.partial(self.evaluator.evaluate_node, scope=scope)
        for ref in find_references(expr, prune):
            refs = [ref]
            if ref.key == "each.value" and each_source is not None:
                refs = find_references(each_source, prune)
            for address in (a for r in refs for a in self.resolve_targets(r, scope)):
                if address not in found:
                    found.append(address)
        if not found:
            del paths[path]


def _nested(expr: object) -> list[tuple[str, object]]:
    """Attributes of nested blocks at any depth, as dotted paths.

    Placement uses them to find ``network_interface.ip_configuration.subnet_id``.
    """
    items: list[tuple[str, object]] = []
    if not isinstance(expr, list):
        return items
    for block in expr:
        body: dict[str, object] = {}
        if isinstance(block, dict) and block.get(BLOCK_MARKER) is True:
            body = {k: v for k, v in block.items() if not k.startswith("__")}
        elif isinstance(block, Preevaluated) and isinstance(block.source, dict):
            content = block.source.get("content")
            if isinstance(content, list) and content and isinstance(content[0], dict):
                body = {k: block for k in content[0] if not k.startswith("__")}
        for key, value in body.items():
            items.append((key, value))
            items.extend((f"{key}.{sub}", inner) for sub, inner in _nested(value))
    return items


def _edges(address: str, targets: Mapping[str, list[str]]) -> list[Edge]:
    edges: list[Edge] = []
    seen: set[tuple[str, str]] = set()
    for path, addresses in targets.items():
        attribute = path.split(".", 1)[0]
        for target in addresses:
            if target != address and (target, attribute) not in seen:
                seen.add((target, attribute))
                edges.append(
                    Edge(
                        source=address, target=target, kind=EdgeKind.REFERENCE, attribute=attribute
                    )
                )
    return edges


def _only_after_apply(value: HclValue) -> bool:
    unknown = find_unknown(value)
    return unknown is not None and all(r.startswith(AFTER_APPLY) for r in unknown.reasons)


def _data_value(
    address: str,
    type_: str,
    attrs: Mapping[str, AttrValue],
    values: Mapping[str, HclValue],
    provenance: Mapping[str, object],
) -> HclValue:
    data: dict[str, HclValue] = dict(values)
    for name, attr in attrs.items():
        if attr.reason and attr.source.value == "assumed":
            data[name] = Assumed(from_json_value(attr.value), attr.reason)
    data.pop("id", None)
    lookup = attrs.get("id")
    reason = DATA_LOOKUP_REASON.format(type=type_)
    if lookup is not None and lookup.is_unknown and lookup.reason:
        reason = lookup.reason
    if type_ == REMOTE_STATE:
        # Keep the output's name, so the root that declares it can be found.
        known = data.get("defaults")
        given = known if isinstance(known, dict) else {}
        data["outputs"] = ComputedObject(given, f"{address}.outputs", missing_reason=reason)
    return ComputedObject(data, address, missing_reason=reason, provenance=provenance)


def _is_conditional(block: RawBlock) -> bool:
    """A resource whose ``count`` or ``for_each`` is a conditional can be toggled off."""
    for key in ("count", "for_each"):
        expr = block.body.get(key)
        if isinstance(expr, str):
            try:
                if isinstance(parse_expression(expr), Conditional):
                    return True
            except ExpressionSyntaxError:
                return False
    return False


def scope_value(
    kind: str | None, built: list[tuple[ExpandedInstance, HclValue]], placeholder: Unknown | None
) -> HclValue:
    """Shape instance values as Terraform exposes them: object, list (count) or map (for_each)."""
    if placeholder is not None:
        return placeholder
    if kind == "count":
        return [value for _, value in built]
    if kind == "for_each":
        return {str(inst.key): value for inst, value in built}
    return built[0][1] if built else None
