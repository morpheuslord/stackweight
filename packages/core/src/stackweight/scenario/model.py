"""The scenario model (design section 11).

A scenario belongs to a scan and holds the user's changes to the parsed stack: attribute
overrides, toggles, added resources, fills for unknown values, load inputs and pricing
adjustments. The baseline scenario has none of them.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.load.drivers import LoadInputs
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue

__all__ = ["ADDED_PREFIX", "Scenario", "ScenarioError"]

ADDED_PREFIX = "added."
"""The address prefix of resources a scenario adds."""


class ScenarioError(StackweightError):
    """A scenario cannot be applied to the stack, such as an override of a missing address."""


type Figures = dict[str, dict[str, Annotated[float, Field(ge=0, allow_inf_nan=False)]]]
"""Monthly usage figures per address and usage key."""


def _is_empty(value: object) -> bool:
    return value == {}


class Scenario(BaseModel):
    """Changes to a parsed stack, evaluated together.

    Attributes:
        name: The scenario's name.
        is_baseline: Whether this is the scan's baseline scenario.
        overrides: ``{address: {attribute: value}}``. ``placement.region`` and
            ``placement.zone`` move a resource; ``count`` on a group's base address (such as
            ``aws_instance.api``) resizes the group.
        toggles: ``{address: on}``; ``False`` switches a resource (or a whole group, by its
            base address) off.
        added_resources: New resources; their addresses get the ``added.`` prefix.
        attribute_fills: Values for unknown attributes, ``{address: {attribute: value}}``;
            ``count`` on a placeholder instance (``aws_instance.api[*]``) creates the
            instances.
        variable_fills: ``{variable: value}``, applied to every unknown whose expression was
            exactly that variable.
        usage: Monthly usage figures, ``{address: {usage key: figure}}``. They win over what the
            load brings and over what is worked out from the stack.
        load_inputs: Driver values, peak factor, scale and time profile.
        pricing: Discounts, commitments and the cost range.
        version: Incremented on every save; used for optimistic concurrency.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=200)
    is_baseline: bool = False
    overrides: dict[str, dict[str, JSONValue]] = {}
    toggles: dict[str, bool] = {}
    added_resources: list[Resource] = []
    attribute_fills: dict[str, dict[str, JSONValue]] = {}
    variable_fills: dict[str, JSONValue] = {}
    usage: Annotated[Figures, Field(exclude_if=_is_empty)] = {}
    load_inputs: LoadInputs = LoadInputs()
    pricing: PricingAdjustments = PricingAdjustments()
    version: int = Field(default=1, ge=1)
