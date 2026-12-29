"""Scenario content as the API stores it, and its translation to the core scenario.

The core scenario module (:mod:`stackweight.scenario`) applies scenarios; this module keeps
the API's shape of a scenario (:class:`ScenarioSpec`) and turns it into a core
:class:`~stackweight.scenario.model.Scenario` with :func:`to_core_scenario`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Mapping
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from stackweight.estimate.adjustments import Commitment, DisplayCurrency, PricingAdjustments
from stackweight.estimate.own_prices import OwnPrice
from stackweight.kubernetes.states import CHOICE_TYPE
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import JSONValue
from stackweight.scenario.model import ADDED_PREFIX, Scenario
from stackweight_server.org_settings import OrgSettings
from stackweight_server.project_settings import ProjectSettings

_PLACEMENT_FIELDS = frozenset(Placement.model_fields)
_INDEX = re.compile(r"\[[^\[\]]+\]$")
MAX_COUNT_FILL = 1000
"""The largest ``count`` a scenario may give a resource group."""

__all__ = [
    "ADDED_PREFIX",
    "MAX_COUNT_FILL",
    "ScenarioSpec",
    "default_adjustments",
    "to_core_scenario",
]

Address = Annotated[str, Field(min_length=1, max_length=1000)]
AttrName = Annotated[str, Field(min_length=1, max_length=200)]
UsageFigure = Annotated[float, Field(ge=0, allow_inf_nan=False)]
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
        usage: Monthly usage figures per address and usage key; they win over figures from the
            load and over worked-out ones.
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
    usage: dict[Address, dict[AttrName, UsageFigure]] = Field(default_factory=dict)
    load_inputs: LoadInputs = Field(default_factory=LoadInputs)
    pricing: PricingAdjustments | None = None
    definition_set_version_id: uuid.UUID | None = None


def default_adjustments(project: ProjectSettings, org: OrgSettings) -> PricingAdjustments:
    """Return the pricing adjustments a scenario without its own uses.

    Discounts, commitments, credits, the month's hours and the free allowance switch come from
    the project; the display currency from the organisation when it has a rate.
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
                payment=c.payment,
                discount_pct=c.discount_percent,
                used_pct=c.used_percent,
            )
            for c in project.commitments
        ],
        display=display,
        free_allowances=project.apply_free_allowances,
        credits_usd={str(k): v for k, v in project.credits.items()},
        month_hours=project.month_hours,
        own_prices=project_prices(project),
    )


def project_prices(project: ProjectSettings) -> list[OwnPrice]:
    """Return the prices people entered for the project, as the estimate takes them."""
    return [OwnPrice.model_validate(p.model_dump(exclude={"id"})) for p in project.own_prices]


def _known(addresses: frozenset[str], address: str) -> bool:
    """Whether a scenario key names a resource, a group by its base address, or an expansion."""
    if address in addresses or "#" in address:
        return True
    base = _INDEX.sub("", address)
    return any(_INDEX.sub("", a) == base and _INDEX.search(a) for a in addresses)


def _core_changes(
    changes: Mapping[str, Mapping[str, JSONValue]],
    addresses: frozenset[str],
    settings: Mapping[str, Collection[str]],
    ignored: set[str],
) -> dict[str, dict[str, JSONValue]]:
    """Return changes as the core takes them, without those that fit nothing.

    ``settings`` are the names of placement fields that a resource has as settings of its own,
    by address, such as the ``region`` of the cluster that Kubernetes objects run on.
    """
    out: dict[str, dict[str, JSONValue]] = {}
    for address, values in changes.items():
        if not _known(addresses, address):
            ignored.add(address)
            continue
        kept: dict[str, JSONValue] = {}
        for name, value in values.items():
            if name == "count" and not _valid_count(value):
                ignored.add(f"{address} (count {value!r})")
                continue
            place = name in _PLACEMENT_FIELDS and name not in settings.get(address, ())
            kept["placement." + name if place else name] = value
        if kept:
            out[address] = kept
    return out


def _valid_count(value: JSONValue) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT_FILL


def to_core_scenario(
    stack: ParsedStack,
    spec: ScenarioSpec,
    adjustments: PricingAdjustments,
    *,
    name: str = "scenario",
) -> tuple[Scenario, list[str]]:
    """Turn stored scenario content into the core scenario that the evaluator applies.

    The core scenario module refuses changes for addresses the stack does not hold. Stored
    scenarios and edits from the web app may still name them (a resource renamed between
    scans, a toggle left over), so such changes are dropped here and reported instead, as
    are ``count`` values that are not whole numbers from 0 to :data:`MAX_COUNT_FILL`.
    Placement fields may be given bare (``region``) or with the ``placement.`` prefix.

    Args:
        stack: The stored parser output.
        spec: The scenario content.
        adjustments: The pricing adjustments to evaluate with.
        name: The scenario's name.

    Returns:
        The core scenario and the keys that were dropped, sorted.
    """
    addresses = frozenset(r.address for r in stack.resources)
    settings = {
        r.address: own
        for r in stack.resources
        if r.type == CHOICE_TYPE and (own := _PLACEMENT_FIELDS & r.attributes.keys())
    }
    ignored: set[str] = set()
    toggles: dict[str, bool] = {}
    for address, on in spec.toggles.items():
        if _known(addresses, address):
            toggles[address] = on
        else:
            ignored.add(address)
    core = Scenario(
        name=name,
        overrides=_core_changes(spec.overrides, addresses, settings, ignored),
        toggles=toggles,
        added_resources=spec.added_resources,
        attribute_fills=_core_changes(spec.attribute_fills, addresses, settings, ignored),
        variable_fills=spec.variable_fills,
        usage=spec.usage,
        load_inputs=spec.load_inputs,
        pricing=adjustments,
    )
    return core, sorted(ignored)
