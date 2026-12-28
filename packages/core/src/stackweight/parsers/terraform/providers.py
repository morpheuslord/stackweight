"""Providers, regions and data sources.

Region rules:

- AWS: the resource's own ``region`` argument, else the region of its provider configuration
  (the default one, or the alias named by ``provider = aws.<alias>``, also with a key where the
  provider block has ``for_each``).
- Azure: the resource's ``location``; resources without one stay unknown here and the parser
  may derive the location from a resource they reference.
- GCP: the resource's ``region``, else its ``zone`` or ``location`` (a zone gives its region,
  marked derived), else the provider's ``region``, else the provider's ``zone``.

- Platforms: resources of a platform without regions (Cloudflare) are in ``global``; the others
  name their region themselves (``region``, Neon's ``region_id``), have the platform's
  default, or stay unknown.

A provider without a region gives ``Unknown("provider region not set")``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from stackweight.catalog.schema import DataSourceAssumption
from stackweight.models.values import AttrValue, JSONValue, Origin, Source, Unknown
from stackweight.parsers.terraform.access import iteration_pairs
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.grammar import ExpressionSyntaxError, parse_expression
from stackweight.parsers.terraform.hclvalues import EvalError, find_unknown, to_json_value
from stackweight.parsers.terraform.loader import RawBlock
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.syntax import GetAttr, Index, Name, Node
from stackweight.providers import (
    CLOUDS,
    GLOBAL_REGION,
    PLATFORMS,
    ProviderName,
    provider_of_type,
)

DATA_LOOKUP_REASON = "data source requires live lookup: {type}"
PROVIDER_LOCAL_NAMES = {name: platform.local_name for name, platform in PLATFORMS.items()}
_NOT_PARSED = ("azapi_", "outside_")
"""Prefixes the registry knows that no Terraform resource is read from: ``azapi_resource``
holds any Azure type behind one name, and ``outside_`` types come from load definitions."""
_REGION_KEYS = {
    "vercel": ("serverless_function_region",),
    "neon": ("region_id",),
    "upstash": ("primary_region",),
}
"""Arguments besides ``region`` that name a platform resource's region."""
_DEFAULT_REGIONS = {"vercel": "iad1", "neon": "aws-us-east-2"}
"""The region a platform uses when the code names none."""
_ALL_TAGS: Mapping[ProviderName, tuple[str, str]] = {
    "aws": ("tags_all", "tags"),
    "gcp": ("effective_labels", "labels"),
}
"""Where each cloud's provider puts all tags of a resource, and where the code puts its own."""
_ZONE = re.compile(r"^([a-z]+-[a-z]+\d+)-[a-z]$")
_SOURCE_ORDER = (Source.OVERRIDE, Source.VARIABLE, Source.DEFAULT)


def provider_of(resource_type: str) -> ProviderName | None:
    """Return the platform a resource type belongs to, from its prefix, or ``None``."""
    if resource_type.startswith(_NOT_PARSED):
        return None
    return provider_of_type(resource_type)


def attr_value(evaluation: Evaluation, origin: Origin | None) -> AttrValue:
    """Turn an evaluation into an ``AttrValue`` with the strongest source it read.

    Unknown parts make the whole value unknown (known parts are kept, unknown ones become
    null); assumptions make it assumed; otherwise override, variable and default win over code.
    """
    unknown = find_unknown(evaluation.value)
    value = to_json_value(evaluation.value)
    if unknown is not None:
        return AttrValue(
            value=value, source=Source.UNKNOWN, reason=unknown.reason_text(), origin=origin
        )
    if evaluation.assumptions:
        reason = "; ".join(sorted(evaluation.assumptions))
        return AttrValue(value=value, source=Source.ASSUMED, reason=reason, origin=origin)
    source = next((s for s in _SOURCE_ORDER if s in evaluation.sources), Source.CODE)
    return AttrValue(value=value, source=source, origin=origin)


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """One evaluated provider block.

    Attributes:
        region: Where its resources go.
        zone: The zone they go to, on Google Cloud.
        tags: What it puts on every resource: ``default_tags`` or ``default_labels``.
    """

    region: AttrValue | None = None
    zone: AttrValue | None = None
    tags: AttrValue | None = None


@dataclass(frozen=True, slots=True)
class ProviderConfigs:
    """Provider configurations visible to one module, keyed by ``name`` or ``name.alias``."""

    configs: Mapping[str, ProviderConfig] = field(default_factory=dict)
    evaluator: TerraformEvaluator | None = None

    @classmethod
    def from_blocks(
        cls, blocks: list[RawBlock], scope: Scope, evaluator: TerraformEvaluator
    ) -> ProviderConfigs:
        """Evaluate ``provider`` blocks, including aliased ones."""
        configs: dict[str, ProviderConfig] = {}
        for block in blocks:
            name = block.labels[0]
            alias = evaluator.evaluate(block.body.get("alias"), scope)
            key = f"{name}.{alias}" if isinstance(alias, str) else name
            for instance, inner in _instances(block, scope, evaluator):
                configs[key + instance] = ProviderConfig(
                    region=_optional(block.body, "region", inner, evaluator, block.origin),
                    zone=_optional(block.body, "zone", inner, evaluator, block.origin),
                    tags=_default_tags(block, inner, evaluator),
                )
        return cls(configs, evaluator)

    def for_module(
        self, mapping: Mapping[str, Any] | None, scope: Scope | None = None
    ) -> ProviderConfigs:
        """Return the configurations a child module sees.

        Default configurations are inherited; ``providers = { aws = aws.west }`` maps a
        child's name to one of this module's configurations. ``scope`` is the call's, for
        ``aws.by[each.key]``.
        """
        inherited = {k: v for k, v in self.configs.items() if "." not in k}
        for child_name, parent_expr in (mapping or {}).items():
            parent = self._name_of(parent_expr, scope or Scope())
            if parent is not None and parent in self.configs:
                name = child_name.removeprefix("${").removesuffix("}")  # ``aws.west`` is one too
                inherited[name] = self.configs[parent]
        return ProviderConfigs(inherited, self.evaluator)

    def with_own(self, own: ProviderConfigs) -> ProviderConfigs:
        """Return these configurations with a module's own provider blocks taking precedence."""
        return ProviderConfigs({**self.configs, **own.configs}, self.evaluator or own.evaluator)

    def region_for(
        self, resource_type: str, resource_body: Mapping[str, Any], scope: Scope
    ) -> AttrValue:
        """Return the region of a resource, with its source and the reason when unknown."""
        cloud = provider_of(resource_type)
        if cloud is None:
            return AttrValue.unknown(f"not a supported cloud resource: {resource_type}")
        if not PLATFORMS[cloud].regional:
            return AttrValue(value=GLOBAL_REGION, source=Source.DEFAULT)
        config = self._config(cloud, resource_body, scope)
        if isinstance(config, AttrValue):
            return config
        if cloud == "azure":
            return self._own(resource_body, "location", scope) or AttrValue.unknown(
                "location not set on resource"
            )
        own = self._own(resource_body, "region", scope)
        if own is not None:
            return own
        for key in _REGION_KEYS.get(cloud, ()):
            named = self._own(resource_body, key, scope)
            if named is not None:
                return named
        if cloud == "vercel":
            found = _function_region(self._own(resource_body, "resource_config", scope))
            if found is not None:
                return found
        if cloud in _DEFAULT_REGIONS:
            return AttrValue(value=_DEFAULT_REGIONS[cloud], source=Source.DEFAULT)
        if cloud not in CLOUDS:
            return AttrValue.unknown("region not set on resource")
        if cloud == "gcp":
            for key in ("zone", "location"):
                located = self._own(resource_body, key, scope)
                if located is not None:
                    return region_of_zone(located)
        if config is not None and config.region is not None:
            return config.region
        if cloud == "gcp" and config is not None and config.zone is not None:
            return region_of_zone(config.zone)
        return AttrValue.unknown("provider region not set")

    def all_tags(
        self,
        resource_type: str,
        body: Mapping[str, Any],
        own: Mapping[str, AttrValue],
        scope: Scope,
    ) -> dict[str, AttrValue]:
        """Return the attribute that holds a resource's own tags and its provider's.

        The providers call it ``tags_all`` (AWS) and ``effective_labels`` (Google Cloud). Empty
        when the provider block sets no tags for everything.
        """
        cloud = provider_of(resource_type)
        if cloud is None or cloud not in _ALL_TAGS:
            return {}
        config = self._config(cloud, body, scope)
        if not isinstance(config, ProviderConfig) or config.tags is None:
            return {}
        given = config.tags
        name, own_name = _ALL_TAGS[cloud]
        if given.is_unknown and given.value is None:
            return {name: given}
        mine = own.get(own_name)
        values = {**given.value} if isinstance(given.value, dict) else {}
        if mine is not None and isinstance(mine.value, dict):
            values |= mine.value
        return {name: given.model_copy(update={"value": values})}

    def _config(
        self, cloud: ProviderName, body: Mapping[str, Any], scope: Scope
    ) -> ProviderConfig | AttrValue | None:
        local = PROVIDER_LOCAL_NAMES[cloud]
        chosen = local
        if body.get("provider") is not None:
            name = self._name_of(body["provider"], scope)
            if name is None:
                return AttrValue.unknown(f"provider configuration not known: {body['provider']}")
            chosen = name
        if chosen not in self.configs and chosen != local:
            return AttrValue.unknown(f"provider configuration not found: {chosen}")
        return self.configs.get(chosen)

    def _name_of(self, expr: object, scope: Scope) -> str | None:
        """Return ``aws``, ``aws.west`` or, for one of several instances, ``aws.by["eu"]``."""
        node = _parsed(expr)
        if not isinstance(node, Index):
            return _name(node)
        name = _name(node.obj)
        if name is None or self.evaluator is None:
            return None
        key = self.evaluator.evaluate_node(node.key, scope)
        return f"{name}[{json.dumps(key)}]" if isinstance(key, str) else None

    def _own(self, body: Mapping[str, Any], key: str, scope: Scope) -> AttrValue | None:
        if key not in body or self.evaluator is None:
            return None
        return attr_value(self.evaluator.evaluate_detailed(body[key], scope), None)


def _default_tags(block: RawBlock, scope: Scope, evaluator: TerraformEvaluator) -> AttrValue | None:
    """Return the tags a provider block gives to every resource, when it has any."""
    labels = _optional(block.body, "default_labels", scope, evaluator, block.origin)
    if labels is not None:
        return labels
    found = _optional(block.body, "default_tags", scope, evaluator, block.origin)
    if found is None or not isinstance(found.value, list) or not found.value:
        return None
    first = found.value[0]
    tags = first.get("tags") if isinstance(first, dict) else None
    if isinstance(tags, dict) or found.is_unknown:
        return found.model_copy(update={"value": tags})
    return None


def _function_region(config: AttrValue | None) -> AttrValue | None:
    """Return the first region a Vercel project's functions run in, when it names any."""
    if config is None or not isinstance(config.value, dict):
        return None
    regions = config.value.get("function_default_regions")
    if isinstance(regions, list) and regions and isinstance(regions[0], str):
        return AttrValue(value=regions[0], source=Source.CODE, origin=config.origin)
    return None


def region_of_zone(value: AttrValue) -> AttrValue:
    """Turn a GCP zone such as ``us-east1-c`` into its region; regions pass through."""
    if isinstance(value.value, str):
        match = _ZONE.match(value.value)
        if match:
            return AttrValue(value=match.group(1), source=Source.DERIVED, origin=value.origin)
    return value


def _optional(
    body: Mapping[str, Any], key: str, scope: Scope, evaluator: TerraformEvaluator, origin: Origin
) -> AttrValue | None:
    if key not in body:
        return None
    return attr_value(evaluator.evaluate_detailed(body[key], scope), origin)


def _instances(
    block: RawBlock, scope: Scope, evaluator: TerraformEvaluator
) -> list[tuple[str, Scope]]:
    """Return the key and scope of each configuration a provider block gives.

    OpenTofu makes one for every element of ``for_each``. None are known when that is not.
    """
    if "for_each" not in block.body:
        return [("", scope)]
    try:
        pairs = iteration_pairs(evaluator.evaluate(block.body["for_each"], scope))
    except EvalError:
        return []
    if isinstance(pairs, Unknown):
        return []
    return [(f"[{json.dumps(k)}]", scope.child(each={"key": k, "value": v})) for k, v in pairs]


def _parsed(expr: object) -> Node | None:
    if not isinstance(expr, str):
        return None
    try:
        return parse_expression(expr)
    except ExpressionSyntaxError:
        return None


def _name(node: Node | None) -> str | None:
    """Return ``aws`` or ``aws.west`` for a provider reference expression."""
    if isinstance(node, Name):
        return node.name
    if isinstance(node, GetAttr) and isinstance(node.obj, Name):
        return f"{node.obj.name}.{node.name}"
    return None


def evaluate_data_source(
    type: str,  # name fixed by the plan's interface
    body: Mapping[str, AttrValue],
    catalog_assumptions: Mapping[str, DataSourceAssumption],
    region: AttrValue | None = None,
) -> dict[str, AttrValue]:
    """Return the attributes of a data source without calling the cloud.

    Arguments set in configuration keep their values. A data source the catalog lists gets its
    assumed attribute values for its region, marked ``assumed`` with the catalog's reason.
    Any other data source, or a listed one the catalog has no values for (another region, an
    unknown region, or an argument from ``skip_if_set`` in configuration), gets an unknown
    ``id`` with the reason ``data source requires live lookup: <type>``, followed by why
    nothing was assumed; the parser gives the same reason to every attribute read from it.

    Args:
        type: The data source type.
        body: The evaluated arguments from configuration.
        catalog_assumptions: Assumptions from the catalog, keyed by data source type.
        region: The data source's region, as its provider configuration gives it.
    """
    attrs = dict(body)
    lookup = DATA_LOOKUP_REASON.format(type=type)
    assumption = catalog_assumptions.get(type)
    if assumption is None:
        attrs.setdefault("id", AttrValue.unknown(lookup))
        return attrs
    values = _assumed_values(assumption, body, region)
    if isinstance(values, str):
        attrs.setdefault("id", AttrValue.unknown(f"{lookup} ({values})"))
        return attrs
    reason = f"catalog assumption for {type}: {assumption.reason}"
    for name, value in values.items():
        if name not in body:
            attrs[name] = AttrValue(value=value, source=Source.ASSUMED, reason=reason)
    return attrs


def _assumed_values(
    assumption: DataSourceAssumption, body: Mapping[str, AttrValue], region: AttrValue | None
) -> dict[str, JSONValue] | str:
    """Return the values to assume, or why none can be."""
    configured = sorted(
        k for k in assumption.skip_if_set if k in body and (body[k].is_unknown or body[k].value)
    )
    if configured:
        return f"configuration sets {', '.join(configured)}"
    known = region.value if region is not None and not region.is_unknown else None
    arguments = {k: v.value for k, v in body.items() if isinstance(v.value, str)}
    return assumption.values_for(known if isinstance(known, str) else None, arguments)
