"""Scenario content as the API stores it, and how it is applied to a parsed stack.

The core package's scenario module (with the load engine) will replace :func:`apply_changes`;
until then the server applies attribute overrides, unknown fills, toggles and added resources
itself, which is everything the estimate needs.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from stackweight.estimate.adjustments import Commitment, DisplayCurrency, PricingAdjustments
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight_server.org_settings import OrgSettings
from stackweight_server.project_settings import ProjectSettings

ADDED_PREFIX = "added."
"""Every resource added in a scenario has an address starting with this."""

_PLACEMENT_FIELDS = frozenset(Placement.model_fields)
_PLACEHOLDER = re.compile(r"\[\*\]$")
MAX_COUNT_FILL = 1000

Address = Annotated[str, Field(min_length=1, max_length=1000)]
AttrName = Annotated[str, Field(min_length=1, max_length=200)]
Changes = dict[Address, dict[AttrName, JSONValue]]


class ScenarioSpec(BaseModel):
    """What a scenario changes. Every field is optional; an empty spec is the baseline.

    Attributes:
        overrides: New attribute values per resource address. Placement fields (``region``,
            ``zone``, ``network_id``, ``subnet_id``) can be overridden too.
        toggles: ``false`` switches a resource off (excluded); ``true`` keeps it on.
        added_resources: Resources added by the scenario; their addresses start with
            ``added.``.
        attribute_fills: Values for unknown attributes per address. ``count`` on a placeholder
            instance (``aws_instance.api[*]``) makes that many instances.
        variable_fills: Values for unknown variables; they fill every attribute whose unknown
            record names the variable.
        load_inputs: Driver values and peak factor for the load engine.
        pricing: Discounts, commitments and range; the project's settings when ``None``.
        definition_set_version_id: The definition set version the load engine uses.
    """

    model_config = ConfigDict(extra="forbid")

    overrides: Changes = Field(default_factory=dict)
    toggles: dict[Address, bool] = Field(default_factory=dict)
    added_resources: list[Resource] = Field(default_factory=list, max_length=500)
    attribute_fills: Changes = Field(default_factory=dict)
    variable_fills: dict[AttrName, JSONValue] = Field(default_factory=dict)
    load_inputs: dict[AttrName, JSONValue] = Field(default_factory=dict)
    pricing: PricingAdjustments | None = None
    definition_set_version_id: uuid.UUID | None = None


def default_adjustments(project: ProjectSettings, org: OrgSettings) -> PricingAdjustments:
    """Return the pricing adjustments a scenario without its own uses.

    Discounts and commitments come from the project; the display currency from the
    organisation when it has a rate.
    """
    display = None
    if org.display_currency != "USD" and org.fx_rate is not None and org.fx_date is not None:
        display = DisplayCurrency(
            code=org.display_currency, usd_rate=org.fx_rate, rate_date=org.fx_date
        )
    return PricingAdjustments(
        discount_pct={str(k): v for k, v in project.discounts.items()},
        commitments=[
            Commitment(
                provider=c.provider,
                kind=c.kind,
                coverage_pct=c.coverage_percent,
                term_years=c.term_years,
                payment="no_upfront",
            )
            for c in project.commitments
        ],
        display=display,
    )


def _override(value: JSONValue) -> AttrValue:
    return AttrValue(value=value, source=Source.OVERRIDE)


def _set(resource: Resource, changes: Mapping[str, JSONValue]) -> Resource:
    attributes = dict(resource.attributes)
    placement: dict[str, Any] = {}
    for name, value in changes.items():
        if name in _PLACEMENT_FIELDS:
            placement[name] = _override(value)
        else:
            attributes[name] = _override(value)
    update: dict[str, Any] = {"attributes": attributes}
    if placement:
        update["placement"] = resource.placement.model_copy(update=placement)
    return resource.model_copy(update=update)


def _expand_count(
    resources: dict[str, Resource], edges: list[Edge], address: str, count: int
) -> list[Edge]:
    base = _PLACEHOLDER.sub("", address)
    placeholder = resources.pop(address)
    names = [f"{base}[{i}]" for i in range(count)]
    for name in names:
        resources[name] = placeholder.model_copy(update={"address": name})
    out: list[Edge] = []
    for edge in edges:
        if address not in (edge.source, edge.target):
            out.append(edge)
            continue
        for name in names:
            out.append(
                edge.model_copy(
                    update={
                        "source": name if edge.source == address else edge.source,
                        "target": name if edge.target == address else edge.target,
                    }
                )
            )
    return out


def apply_changes(stack: ParsedStack, spec: ScenarioSpec) -> tuple[ParsedStack, frozenset[str]]:
    """Apply a scenario's resource changes to a stack.

    Order: variable fills, attribute fills (with ``count`` expansion), overrides, added
    resources, then toggles. Changes for addresses the stack does not hold are ignored.

    Args:
        stack: The stored parser output.
        spec: The scenario.

    Returns:
        The changed stack and the addresses switched off.
    """
    resources = {r.address: r for r in stack.resources}
    edges = list(stack.edges)
    by_variable: dict[str, dict[str, JSONValue]] = {}
    for record in stack.unknowns:
        if (
            record.variable in spec.variable_fills
            and record.address in resources
            and record.attribute
        ):
            by_variable.setdefault(record.address, {})[record.attribute] = spec.variable_fills[
                record.variable
            ]
    for address, changes in sorted(by_variable.items()):
        resources[address] = _set(resources[address], changes)
    for address, fills in sorted(spec.attribute_fills.items()):
        if address not in resources:
            continue
        count = fills.get("count")
        rest = {k: v for k, v in fills.items() if k != "count"}
        if rest:
            resources[address] = _set(resources[address], rest)
        if (
            _PLACEHOLDER.search(address)
            and isinstance(count, int)
            and not isinstance(count, bool)
            and 0 <= count <= MAX_COUNT_FILL
        ):
            edges = _expand_count(resources, edges, address, count)
    for address, changes in sorted(spec.overrides.items()):
        if address in resources:
            resources[address] = _set(resources[address], changes)
    for added in spec.added_resources:
        address = added.address
        if not address.startswith(ADDED_PREFIX):
            address = ADDED_PREFIX + address
        resources[address] = added.model_copy(
            update={
                "address": address,
                "attributes": {
                    k: v.model_copy(update={"source": Source.OVERRIDE})
                    if v.source is not Source.UNKNOWN
                    else v
                    for k, v in added.attributes.items()
                },
            }
        )
    excluded = frozenset(a for a, on in spec.toggles.items() if not on and a in resources)
    changed = stack.model_copy(
        update={"resources": [resources[a] for a in sorted(resources)], "edges": edges}
    )
    return changed, excluded
