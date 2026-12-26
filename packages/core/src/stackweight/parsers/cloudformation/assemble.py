"""Turn the opened stacks of a group into resources, links and unknown records."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any, Final

from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    Framework,
    InventoryStats,
    ParsedStack,
    StackWarning,
    UnknownRecord,
)
from stackweight.models.values import Origin, Unknown
from stackweight.parsers.base import RootParse
from stackweight.parsers.cloudformation.hooks import HOOKS
from stackweight.parsers.cloudformation.mappings import (
    CloudFormationMappings,
    TemplateBuilder,
    as_mapping,
)
from stackweight.parsers.cloudformation.settle import settle
from stackweight.parsers.cloudformation.stacks import REGION, REGION_REASON, Group, Stack
from stackweight.parsers.cloudformation.values import (
    NO_VALUE,
    unknown,
)
from stackweight.parsers.mapped.build import Declared, Mappings
from stackweight.version import __version__

__all__ = ["assemble", "new_builder"]

_FOLDS: Final[Mapping[str, tuple[tuple[str, str], ...]]] = {
    "AWS::EC2::VPCGatewayAttachment": (("InternetGatewayId", "VpcId"), ("VpnGatewayId", "VpcId")),
}
"""Types that only say something about another resource: which property names it, and which
property it is given (with ``_`` in front)."""


_RECORD_GROUP: Final = "AWS::Route53::RecordSetGroup"
_GLOBAL_TABLE: Final = "AWS::DynamoDB::GlobalTable"
_ZONE_NAMES: Final = ("HostedZoneId", "HostedZoneName")


def new_builder(mapped: Mappings) -> TemplateBuilder:
    """Return a builder for CloudFormation types."""
    return TemplateBuilder(CloudFormationMappings(mapped), hooks=HOOKS)


def assemble(
    group: Group, builder: TemplateBuilder, kind: Framework, scan_time: datetime
) -> RootParse:
    """Build every resource of every stack and return them as one parse."""
    group.complete = True
    declared: list[Declared] = []
    unknowns: list[UnknownRecord] = []
    for stack in group.stacks:
        for name in stack.resources:
            item = _declare(stack, name)
            if item is None:
                continue
            declared.extend(_split(item))
            decided = stack.present(name)
            if isinstance(decided, Unknown):
                unknowns.append(_conditional(stack, name, decided))
        unknowns.extend(_parameter_records(stack))
    built = builder.build(_folded(declared, builder))
    settle(built)
    if any(r.placement.region.reason == REGION_REASON for r in built.resources.values()):
        unknowns.append(_region_record())
    warnings = [*group.warnings, *_type_warnings(group, builder)]
    records = {u.model_dump_json(): u for u in [*built.unknowns, *unknowns]}
    files = frozenset(group.files_read)
    parsed = ParsedStack(
        schema_version=SCHEMA_VERSION,
        tool_version=__version__,
        stack_kind=kind,
        frameworks=[kind],
        created_at=scan_time,
        resources=[built.resources[a] for a in sorted(built.resources)],
        edges=built.edges,
        unknowns=sorted(
            records.values(), key=lambda u: (u.address or "", u.attribute or "", u.reason)
        ),
        inventory=InventoryStats(files_total=len(files), files_parsed=len(files), files_skipped=0),
        warnings=warnings,
    )
    return RootParse(parsed, files)


def _declare(stack: Stack, name: str) -> Declared | None:
    body = stack.resources[name]
    if stack.present(name) is False or stack.address_of(name) is None:
        return None
    raw = _properties(stack, body)
    properties: dict[str, Any] = {}
    variables: dict[str, str] = {}
    defaults: set[str] = set()
    for key, node in raw.items():
        try:
            value = stack.evaluator.value(node)
        except RecursionError:
            value = unknown("values refer to each other too deeply")
        if value is NO_VALUE:
            continue
        properties[key] = value
        source, variable = stack.origin_of(node)
        if variable is not None:
            variables[key] = variable
            if source == "default":
                defaults.add(key)
    return Declared(
        key=stack.key_of(name),
        type=body["Type"],
        properties=properties,
        origin=stack.origin(name),
        region=stack.region_value,
        conditional=stack.conditional or isinstance(stack.present(name), Unknown),
        variable_paths=variables,
        default_paths=frozenset(defaults),
        prefix=stack.prefix,
    )


def _split(item: Declared) -> list[Declared]:
    """Return a record set group as the records it holds, and anything else as it is."""
    if item.type == _GLOBAL_TABLE:
        return [_own_replica_first(item)]
    if item.type != _RECORD_GROUP:
        return [item]
    records = item.properties.get("RecordSets")
    zone = {k: item.properties[k] for k in _ZONE_NAMES if k in item.properties}
    return [
        replace(
            item,
            key=f"{item.key}[{index}]",
            type="AWS::Route53::RecordSet",
            properties={**zone, **record},
        )
        for index, record in enumerate(records if isinstance(records, list) else [])
        if isinstance(record, Mapping)
    ]


def _own_replica_first(item: Declared) -> Declared:
    """Put a global table's replica in its own region first: its settings are the table's."""
    replicas = item.properties.get("Replicas")
    region = item.region.value
    if not isinstance(replicas, list) or not isinstance(region, str):
        return item
    ordered = sorted(replicas, key=lambda r: as_mapping(r).get("Region") != region)
    return replace(item, properties={**item.properties, "Replicas": ordered})


def _properties(stack: Stack, body: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return a resource's raw properties, choosing first when one function gives them all."""
    raw = as_mapping(body.get("Properties"))
    if len(raw) == 1 and next(iter(raw)).startswith("Fn::"):
        return as_mapping(stack.evaluator.value(raw))
    return raw


def _folded(declared: list[Declared], builder: TemplateBuilder) -> list[Declared]:
    """Give each resource what the resources that only describe it say."""
    extra: dict[str, dict[str, Any]] = {}
    for item in declared:
        for names, gives in _FOLDS.get(item.type, ()):
            target = item.properties.get(names)
            if isinstance(target, Unknown) and target.text and gives in item.properties:
                address = target.text.removeprefix("${").rpartition(".")[0]
                extra.setdefault(address, {})[f"_{gives}"] = item.properties[gives]
    if not extra:
        return declared
    out = []
    for item in declared:
        if item.type in _FOLDS:
            continue
        own = builder.address(item.key, item.type, item.properties, item.prefix)
        more = extra.get(own or "")
        out.append(replace(item, properties={**item.properties, **more}) if more else item)
    return out


def _conditional(stack: Stack, name: str, decided: Unknown) -> UnknownRecord:
    condition = stack.resources[name].get("Condition")
    return UnknownRecord(
        address=stack.address_of(name),
        attribute=None,
        reason=f"created only when condition {condition} holds: {decided.reason_text()}",
        fillable=False,
        depends_on_vars=sorted(decided.params),
    )


def _parameter_records(stack: Stack) -> list[UnknownRecord]:
    """Return a fillable record for each parameter of a root stack that has no value."""
    if stack.parent is not None:
        return []
    out = []
    for name in stack.template.section("Parameters"):
        found = stack.parameter(name)
        if found.source == "missing" and isinstance(found.value, Unknown):
            out.append(
                UnknownRecord(
                    address=None,
                    attribute=None,
                    reason=found.value.reason_text(),
                    fillable=True,
                    variable=name,
                    depends_on_vars=[name],
                )
            )
    return out


def _region_record() -> UnknownRecord:
    return UnknownRecord(
        address=None,
        attribute="placement.region",
        reason=REGION_REASON,
        fillable=True,
        variable=REGION,
        depends_on_vars=[REGION],
    )


def _type_warnings(group: Group, builder: TemplateBuilder) -> list[StackWarning]:
    """Say which types this version does not map, and where the first of each is."""
    counts: Counter[str] = Counter()
    first: dict[str, Origin] = {}
    mappings = builder.mappings
    for stack in group.stacks:
        for name, body in stack.resources.items():
            kind = body["Type"]
            listed = isinstance(mappings, CloudFormationMappings) and mappings.is_mapped(kind)
            if listed or mappings.is_free(kind) or stack.present(name) is False:
                continue
            counts[kind] += 1
            first.setdefault(kind, stack.origin(name))
    out = []
    for kind, count in sorted(counts.items()):
        many = f"{count} resources" if count > 1 else "1 resource"
        if not kind.startswith("AWS::"):
            code, what = "unsupported_provider", "left out, as only AWS types are read"
        else:
            code, what = "unmapped_type", "shown, but this version cannot price it"
        message = f"{many} of type {kind}: {what}"
        out.append(
            StackWarning(code=code, message=message, origin=first[kind], what=kind, count=count)
        )
    return out
