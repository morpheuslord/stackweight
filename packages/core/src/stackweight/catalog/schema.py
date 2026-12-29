"""The catalog's data model: cost models, defaults, expansions, hidden-cost rules and more.

Every model forbids unknown keys, so a typo in a catalog file is an error instead of a silent
no-op. CEL strings are kept as text here; :meth:`stackweight.catalog.loader.Catalog.validate`
compiles them.

Evaluation contexts (the names a CEL string may read):

- cost component ``quantity``, ``when`` and price filter templates: ``attrs`` (the resource's
  attributes as plain values), ``usage`` (monthly usage figures named in ``usage_keys``),
  ``tables`` (the cost model's own lookup tables), ``unit_bytes``, ``region``, ``zone`` and
  ``spec`` (the instance specification from the price source: ``vcpu``, ``memory_gib``);
- hidden rule with ``scope: resource``: ``resource`` (``type``, ``attrs``, ``zone``,
  ``region``), ``usage``, ``unit_bytes`` and ``spec``;
- hidden rule with ``scope: flow``: ``flow`` (``bytes_per_month``, ``source_zone``,
  ``target_zone``, ``source_type``, ``target_type``, ``via_type``, ``crosses_zone``,
  ``leaves_provider``, ``source_cloud``, ``target_cloud``, ``target_region``, ``same_cloud``,
  ``same_region``, ``crosses_region``) and ``unit_bytes``;
- default rule ``when``: ``attrs`` and ``region``;
- expansion rule ``when``: ``attrs``, ``region`` and ``zone``;
- usage assumption ``value`` and ``when``: ``attrs``, ``region``, ``usage``, ``month_hours`` and
  ``stack`` (``resources``, ``types``, ``vcpus``, ``machines``, ``node_vcpus``,
  ``requests_per_month``, ``bytes_out_per_month``).

Numbers read from these names reach CEL as doubles; see :mod:`stackweight.expr.expression`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

from stackweight.models.graph import EdgeKind
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.pricing.money import NonNegativeAmount
from stackweight.pricing.selector import PriceSelector
from stackweight.providers import PLATFORMS, ProviderName
from stackweight.units import HOURS_PER_MONTH, SECONDS_PER_MONTH

__all__ = [
    "PROVIDER_PREFIXES",
    "AccountCharge",
    "CostComponent",
    "CostModel",
    "DataSourceAssumption",
    "DefaultRule",
    "EdgeRule",
    "ExpansionRule",
    "FlatRatePlan",
    "FreeAllowance",
    "FreeTypes",
    "Gap",
    "HiddenRule",
    "LinkRule",
    "ManualUsageKey",
    "PriceMatch",
    "PriceSelector",
    "ProviderName",
    "UsageAssumption",
    "UsageMapping",
]

PROVIDER_PREFIXES: Final[dict[str, tuple[str, ...]]] = {
    name: platform.prefixes for name, platform in PLATFORMS.items()
}
"""Resource type prefixes that belong to each provider."""

_ID: Final = re.compile(r"^[a-z0-9][a-z0-9_.\-]*$")
_KEY: Final = re.compile(r"^[a-z][a-z0-9_]*$")
_NAMED_FACTORS: Final[dict[str, float]] = {
    "SECONDS_PER_MONTH": float(SECONDS_PER_MONTH),
    "HOURS_PER_MONTH": float(HOURS_PER_MONTH),
}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_id(value: str) -> str:
    if not _ID.match(value):
        msg = f"{value!r} must be lower case letters, digits, '_', '.' or '-'"
        raise ValueError(msg)
    return value


def _check_key(value: str) -> str:
    if not _KEY.match(value):
        msg = f"{value!r} must be a lower case identifier"
        raise ValueError(msg)
    return value


type RuleId = Annotated[str, AfterValidator(_check_id)]
type Key = Annotated[str, AfterValidator(_check_key)]


class Bundle(_Model):
    """A price that covers several of a thing, with another price for each one beyond them.

    Google Cloud charges one amount for up to five forwarding rules and a smaller amount for
    every rule after the fifth. All rules of the account count together, so the bundle becomes
    volume tiers on the component's price: the first ``charged`` units at that price, nothing
    up to ``covers`` units, then ``beyond``.

    Attributes:
        charged: The units billed for the bundle however many of the covered ones are used, in
            a month of 730 hours.
        covers: The units the bundle covers in such a month.
        beyond: Price filters of each unit after them, in the same service.
    """

    charged: Decimal = Field(gt=0)
    covers: Decimal = Field(gt=0)
    beyond: dict[str, str] = Field(min_length=1)

    @model_validator(mode="after")
    def _covers_more(self) -> Self:
        if self.covers <= self.charged:
            msg = "covers must be more than charged"
            raise ValueError(msg)
        return self


class CostComponent(_Model):
    """One priced part of a resource, such as instance hours or data processed.

    Attributes:
        id: Unique within its cost model or hidden rule.
        unit: The unit of ``quantity`` as shown to users (``hour``, ``GB``, ``request``).
        unit_bytes: Bytes in one unit, for byte quantities; exposed to CEL as ``unit_bytes``.
        quantity: CEL giving the monthly quantity in ``unit``.
        usage_keys: Usage figures the quantity reads; a component with any is a usage cost.
            A missing figure is unknown, so the line item is unpriced and says which.
        optional_usage_keys: Usage figures the expressions may read with ``has()``; a missing
            one is simply absent. The estimate engine fills some of them itself (the
            viewer shares by edge geography, for example).
        skip_without_usage: Leave the component out, instead of unpriced, when any of its
            ``usage_keys`` is not set: for charges only some stacks have, such as data a CDN
            sends to the origin, or traffic from viewers in another edge geography.
        price: How to find the unit price in a price snapshot.
        bundle: Set when the price covers several units of an account; see :class:`Bundle`.
        when: CEL condition; the component is skipped when it is false.
        without_allowance: CEL condition; where it is true, no free allowance covers the
            component, though its price is one that an allowance is for.
        filters_checked: The day the price filters were last checked against a live price
            list. Components without it are listed for checking in the coverage report.
    """

    id: RuleId
    unit: str
    unit_bytes: int | None = Field(default=None, gt=0)
    quantity: str
    usage_keys: list[Key] = []
    optional_usage_keys: list[Key] = []
    skip_without_usage: bool = False
    price: PriceSelector
    bundle: Bundle | None = None
    when: str | None = None
    without_allowance: str | None = None
    filters_checked: date | None = None

    @field_validator("usage_keys", "optional_usage_keys")
    @classmethod
    def _keys(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            msg = "usage_keys has a repeated key"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _optional(self) -> Self:
        if set(self.usage_keys) & set(self.optional_usage_keys):
            msg = "a key is in both usage_keys and optional_usage_keys"
            raise ValueError(msg)
        if self.skip_without_usage and not self.usage_keys:
            msg = "skip_without_usage needs usage_keys"
            raise ValueError(msg)
        return self

    def missing_usage(self, figures: Mapping[str, object]) -> bool:
        """Whether the component is left out because a figure it needs is not set."""
        return self.skip_without_usage and any(k not in figures for k in self.usage_keys)

    @property
    def conditions(self) -> dict[str, str]:
        """The CEL conditions it has, by the name of their field."""
        given = {"when": self.when, "without_allowance": self.without_allowance}
        return {name: text for name, text in given.items() if text is not None}

    @property
    def category(self) -> Literal["fixed", "usage"]:
        """``usage`` when the quantity depends on usage figures, otherwise ``fixed``."""
        return "usage" if self.usage_keys or self.optional_usage_keys else "fixed"


def _unique_component_ids(components: list[CostComponent]) -> list[CostComponent]:
    seen: set[str] = set()
    for component in components:
        if component.id in seen:
            msg = f"component id {component.id!r} is used more than once"
            raise ValueError(msg)
        seen.add(component.id)
    return components


type Components = Annotated[
    list[CostComponent], Field(min_length=1), AfterValidator(_unique_component_ids)
]


class Gap(_Model):
    """A shape of a resource type the cost model cannot price, and why.

    Without it a resource whose components all sit out (a disk type the model does not know)
    would show no charge at all, which reads as free.

    Attributes:
        id: Unique within the cost model, shared with the components' ids.
        when: CEL condition; the gap shows as an unpriced line when it is true.
        reason: Why there is no price and what the person can do, in plain words.
    """

    id: RuleId
    when: str
    reason: str = Field(min_length=1)


class SharedTables(_Model):
    """Lookup tables every cost model and hidden rule of one provider can read.

    A cost model's own table of the same name comes first.

    Attributes:
        references: The provider pages the tables were written from.
        tables: The tables, read as ``tables.<name>[key]``.
    """

    references: list[HttpUrl] = Field(min_length=1)
    tables: dict[Key, dict[str, str | float]] = Field(min_length=1)


class CostModel(_Model):
    """How to price one resource type.

    Attributes:
        type: The canonical (Terraform) resource type.
        provider: The cloud provider.
        references: The provider's pricing or documentation pages the model was written from.
        derived_from_infracost: Whether the model follows an Infracost cost model.
        tables: Lookup tables the expressions read as ``tables.<name>[key]``: the name a price
            list uses for a size, or the vCPUs of a SKU. A key the table lacks leaves the
            component unpriced, with a reason that names the key. The provider's ``tables.yaml``
            holds the ones several types read.
        components: The priced parts.
        gaps: Shapes of the type that have no price, each with its reason.
        no_charge: Why a resource costs nothing by itself while no component and no gap applies
            to it. Its state is then free, with this reason.
    """

    type: str
    provider: ProviderName
    references: list[HttpUrl] = Field(min_length=1)
    derived_from_infracost: bool = False
    tables: dict[Key, dict[str, str | float]] = {}
    components: Annotated[list[CostComponent], AfterValidator(_unique_component_ids)]
    gaps: list[Gap] = []
    no_charge: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _prices_something(self) -> Self:
        if not self.components and not self.gaps:
            msg = "a cost model needs a component or a gap"
            raise ValueError(msg)
        return self


class DefaultRule(_Model):
    """A value the provider uses when the code leaves an attribute unset.

    Attributes:
        type: The resource type.
        attribute: Attribute name, or a dotted path into the first nested block
            (``root_block_device.volume_size``).
        value: The value applied.
        source: ``default`` for a documented provider default; ``assumed`` when the real
            value depends on something the code cannot show.
        reason: Why the value is assumed; required for ``assumed``.
        reference: The provider page that documents the default.
        when: CEL condition; the default applies only when it is true.
    """

    type: str
    attribute: str
    value: JSONValue
    source: Literal["default", "assumed"]
    reason: str | None = None
    reference: HttpUrl
    when: str | None = None

    @model_validator(mode="after")
    def _reason_when_assumed(self) -> Self:
        if self.source == "assumed" and not self.reason:
            msg = "reason is required when source is assumed"
            raise ValueError(msg)
        return self

    @cached_property
    def filled(self) -> AttrValue:
        """The attribute the rule fills in, one object for every resource that gets it."""
        if self.source == "assumed":
            return AttrValue(value=self.value, source=Source.ASSUMED, reason=self.reason)
        return AttrValue(value=self.value, source=Source.DEFAULT)


class ExpansionRule(_Model):
    """A derived resource that a configuration implies, such as a database standby.

    Attributes:
        id: Unique rule id.
        type: The parent resource type.
        when: CEL condition over the parent.
        derived_type: The derived resource's type.
        name_suffix: Appended to the parent address after ``#``.
        placement: ``other_zone`` (one node in a zone other than the parent's),
            ``per_subnet_zone`` (one node per zone of the parent's subnets) or ``same``.
        cost: ``parent`` when the parent's cost model already prices the node, ``self``
            when the derived node is priced by its own cost model.
        reference: The provider page that documents the implied resource.
    """

    id: RuleId
    type: str
    when: str
    derived_type: str
    name_suffix: Key
    placement: Literal["other_zone", "per_subnet_zone", "same"]
    cost: Literal["parent", "self"] = "parent"
    reference: HttpUrl


class HiddenRule(_Model):
    """Extra line items that configuration or topology implies.

    Attributes:
        id: Unique rule id, such as ``aws.public_ipv4``.
        title: A short name for lists, such as ``Public IPv4 addresses``.
        provider: The cloud provider.
        scope: ``resource`` rules run per resource; ``flow`` rules run per data flow.
        applies_to: Resource types; for ``flow`` scope, source types or ``"*"``.
        unless: CEL condition checked before ``when``; the rule does not fire when it is
            true. An unknown value lets ``when`` decide. Use it for cases that rule a charge
            out whatever ``when`` would say (a flow to a service that has no zones).
        when: CEL condition; the rule fires when it is true.
        tables: Lookup tables a resource rule reads, as in a cost model.
        components: The line items the rule adds.
        explanation: Plain words shown in the UI.
        reference: The provider page that documents the charge.
    """

    id: RuleId
    title: str | None = Field(default=None, min_length=1, max_length=60)
    provider: ProviderName
    scope: Literal["resource", "flow"]
    applies_to: list[str] = Field(min_length=1)
    unless: str | None = None
    when: str
    tables: dict[Key, dict[str, str | float]] = {}
    components: Components
    explanation: str = Field(min_length=1)
    reference: HttpUrl


class EdgeRule(_Model):
    """A network relationship a type declares through one of its attributes.

    Attributes:
        type: The resource type holding the attribute.
        attribute: The attribute whose references become edges (``subnet_id``).
        kind: The edge kind to add.
        placement_from: An attribute of the target that gives this resource's zone, such as
            ``availability_zone``.
    """

    type: str
    attribute: str
    kind: EdgeKind
    placement_from: str | None = None


class LinkRule(_Model):
    """An attribute a type takes from a resource it refers to.

    An autoscaling group names a launch template and the template names the instance type; an
    ECS service names a task definition and that holds the task's size. The graph builder
    copies the value onto the referring resource (see :mod:`stackweight.graph.links`), so its
    cost model, defaults and capacity read it like any other attribute. An attribute the code
    sets itself is never replaced.

    Attributes:
        type: The resource type that receives the attribute.
        attribute: The attribute filled in.
        via: The attributes whose reference is followed, tried in order.
        target: The type referred to.
        value: CEL over the target's ``attrs`` giving the value. A target that does not set
            what it reads leaves the attribute unset.
        reverse: Whether the target refers to this resource, through its own ``via``
            attributes, instead of the other way round.
        unless: Attributes that keep the rule from applying when the code sets one of them.
    """

    type: str
    attribute: Key
    via: list[Key] = Field(min_length=1)
    target: str
    value: str
    reverse: bool = False
    unless: list[Key] = []


class UsageMapping(_Model):
    """Turns a load engine demand dimension into a monthly usage figure.

    Attributes:
        type: The resource type.
        dimension: The demand dimension, such as ``object_put_per_s``.
        usage_key: The cost model usage key it fills.
        factor: Multiplier from the dimension's unit to the monthly quantity. The names
            ``SECONDS_PER_MONTH`` and ``HOURS_PER_MONTH`` are accepted.
    """

    type: str
    dimension: Key
    usage_key: Key
    factor: float = Field(gt=0)

    @field_validator("factor", mode="before")
    @classmethod
    def _named_factor(cls, value: object) -> object:
        if isinstance(value, str) and value in _NAMED_FACTORS:
            return _NAMED_FACTORS[value]
        return value


class UsageAssumption(_Model):
    """Works out a usage figure nobody gave from the stack and its load.

    Any figure from the load, the load definitions or the usage file wins. Rules of a type are
    tried in file order and the first that gives a figure is used.

    Attributes:
        types: The resource types it fills the figure for.
        usage_key: The usage key it fills.
        value: CEL expression of the monthly figure.
        range: The lowest and highest figure to expect, as multiples of the value.
        when: CEL condition; the rule is left out when it is not true.
        reason: In plain words, where the figure comes from, shown next to it.
        reference: The page that documents what is counted.
    """

    types: list[str] = Field(min_length=1)
    usage_key: Key
    value: str = Field(min_length=1)
    range: tuple[float, float]
    when: str | None = None
    reason: str = Field(min_length=1)
    reference: HttpUrl

    @field_validator("range")
    @classmethod
    def _around_the_value(cls, value: tuple[float, float]) -> tuple[float, float]:
        low, high = value
        if not 0 <= low <= 1 <= high:
            msg = "range must go from a multiple of at most 1 to one of at least 1"
            raise ValueError(msg)
        return value


_PLACEHOLDER: Final = re.compile(r"\{([a-z][a-z0-9_]*)\}")
"""A name in an assumed value: ``{region}``, or an argument the data source sets."""


class DataSourceAssumption(_Model):
    """Values assumed for a data source that would otherwise need a live lookup.

    ``attributes`` apply in every region. ``regions`` adds values for named regions only:
    when it is set, a data source in a region it does not list stays unknown. Any string value
    may hold ``{region}``, which becomes the data source's region, and ``{name}`` for any
    argument the data source sets, such as the ``{family}`` of an image. A data source whose
    region or argument is not known then stays unknown.

    Attributes:
        type: The data source type, such as ``aws_availability_zones``.
        attributes: Assumed attribute values for every region.
        regions: Assumed attribute values per region, merged over ``attributes``.
        skip_if_set: Arguments that change what the data source returns; when configuration
            sets any of them, nothing is assumed and the data source stays unknown.
        reason: Why the values are assumed, shown with every use.
        reference: The provider page the assumption follows.
    """

    type: str
    attributes: dict[Key, JSONValue] = {}
    regions: dict[str, dict[Key, JSONValue]] = {}
    skip_if_set: list[Key] = []
    reason: str = Field(min_length=1)
    reference: HttpUrl

    @model_validator(mode="after")
    def _has_values(self) -> Self:
        if not self.attributes and not self.regions:
            msg = "an assumption needs attributes or regions"
            raise ValueError(msg)
        if any(not values for values in self.regions.values()):
            msg = "every region in regions needs at least one attribute"
            raise ValueError(msg)
        return self

    def values_for(
        self, region: str | None, arguments: Mapping[str, str] | None = None
    ) -> dict[str, JSONValue] | str:
        """Return the assumed values for a data source in ``region``.

        Args:
            region: The data source's region, or ``None`` when it is not known.
            arguments: The text arguments the data source sets in configuration.

        Returns:
            The values, with the placeholders filled in, or the reason nothing can be assumed.
        """
        values: dict[str, JSONValue] = dict(self.attributes)
        if self.regions:
            if region is None:
                return "region not known"
            if region not in self.regions:
                return f"no assumed values for region {region}"
            values.update(self.regions[region])
        names = sorted({name for value in values.values() for name in _placeholders(value)})
        fill = dict(arguments or {})
        if region is not None:
            fill["region"] = region
        missing = [name for name in names if name not in fill]
        if missing:
            return f"{missing[0]} not known"
        return {key: _fill(value, fill) for key, value in values.items()} if names else values


def _placeholders(value: JSONValue) -> set[str]:
    if isinstance(value, str):
        return set(_PLACEHOLDER.findall(value))
    if isinstance(value, list):
        return {name for item in value for name in _placeholders(item)}
    if isinstance(value, dict):
        return {name for item in value.values() for name in _placeholders(item)}
    return set()


def _fill(value: JSONValue, fill: Mapping[str, str]) -> JSONValue:
    if isinstance(value, str):
        return _PLACEHOLDER.sub(lambda match: fill[match[1]], value)
    if isinstance(value, list):
        return [_fill(item, fill) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, fill) for key, item in value.items()}
    return value


class FlatRatePlan(_Model):
    """A fixed monthly price that can replace a resource's pay-as-you-go charges.

    The estimate keeps the pay-as-you-go lines and shows the cheapest plan whose limits the
    usage fits as an alternative, with what it would save (see
    :mod:`stackweight.estimate.alternatives`).

    Attributes:
        id: Unique plan id, such as ``aws.cloudfront_flat_rate.pro``.
        type: The resource type the plan is for.
        title: The plan's name as the provider writes it.
        monthly_usd: The plan's price per resource and month, for a provider whose price list
            leaves its plans out.
        price: Where the plan's price is found instead, for a provider whose page lists it.
        limits: Usage key to the most the plan includes each month; usage above any limit
            does not fit the plan.
        replaces: Component ids (or id prefixes, matched up to ``_``) whose charges the plan
            covers.
        explanation: Plain words shown with the alternative.
        reference: The provider page with the plan's price and limits.
    """

    id: RuleId
    type: str
    title: str = Field(min_length=1, max_length=80)
    monthly_usd: NonNegativeAmount | None = None
    price: PriceSelector | None = None
    limits: dict[Key, float] = Field(min_length=1)
    replaces: list[RuleId] = Field(min_length=1)
    explanation: str = Field(min_length=1)
    reference: HttpUrl

    @model_validator(mode="after")
    def _one_price(self) -> Self:
        if (self.monthly_usd is None) == (self.price is None):
            msg = "a plan needs either monthly_usd or price"
            raise ValueError(msg)
        return self


class SwapRule(_Model):
    """A setting that costs less for the same work, offered next to the estimate.

    The resource is priced again with the setting changed; the difference is the saving (see
    :mod:`stackweight.estimate.swaps`). Only for a change that keeps what the resource does: the
    same nodes with another engine, the same volume of a newer kind.

    Attributes:
        id: Unique rule id, such as ``aws.valkey``.
        applies_to: The resource types.
        when: CEL over ``attrs``, ``tables`` and ``priced_on``: whether the change is possible.
        set: Attribute (or dotted path into the first nested block) to its new value; ``null``
            takes the attribute out.
        title: A short name, such as ``Valkey instead of Redis OSS``.
        explanation: Plain words on what changes and what to check first.
        reference: The provider page it follows.
    """

    id: RuleId
    applies_to: list[str] = Field(min_length=1)
    when: str
    set: dict[str, JSONValue] = Field(min_length=1)
    title: str = Field(min_length=1, max_length=80)
    explanation: str = Field(min_length=1)
    reference: HttpUrl


class FreeTypes(_Model):
    """Resource types that cost nothing by themselves.

    Attributes:
        references: Provider pages stating the types carry no charge.
        types: The resource types.
    """

    references: list[HttpUrl] = Field(min_length=1)
    types: list[str]


class AllowanceSwitch(_Model):
    """What turns an allowance on: an attribute that must be true on a resource of the stack.

    Attributes:
        type: The resource type, such as ``azurerm_cosmosdb_account``.
        attributes: Names of the attribute, any of which may be true (providers rename them).
    """

    type: str = Field(min_length=1)
    attributes: list[str] = Field(min_length=1)


class FreeAllowance(_Model):
    """A monthly amount a provider gives every account free, such as CloudFront's first 1 TB.

    The estimate subtracts each allowance once per scope, after pricing, from the priced line
    items it matches, and shows the saving as its own negative line (see
    :mod:`stackweight.estimate.account`).

    Attributes:
        id: Unique within the provider, such as ``cloudfront_data_out``.
        label: What the allowance covers, in plain words: ``CloudFront 1 TB data out``.
        service: The price's service code the allowance applies to.
        filters: Conditions on the chosen price's attributes, written like price filters
            (``usagetype_suffix: DataTransfer-Out-Bytes``); every one must match.
        unit: The line item unit ``amount`` is in, such as ``GB`` or ``request``; only line
            items in this unit are matched.
        amount: Units free each month, or each hour with ``per_hour``.
        scope: ``account`` (once for the whole stack), ``region`` (once per region) or
            ``resource`` (once per resource).
        per_hour: The provider gives ``amount`` in every hour, so the month's amount follows
            the hours of the month.
        not_in: Region prefixes the allowance does not hold in, such as ``us-gov-``.
        enabled_by: The setting that turns the allowance on, for one an account has to choose;
            ``None`` for an allowance everybody gets.
        source: The provider page that states the allowance.
        checked: The day the source was read.
    """

    id: Key
    label: str = Field(min_length=1)
    service: str = Field(min_length=1)
    filters: dict[str, str] = {}
    unit: str = Field(min_length=1)
    amount: Decimal = Field(gt=0)
    scope: Literal["account", "region", "resource"]
    per_hour: bool = False
    not_in: list[str] = []
    enabled_by: AllowanceSwitch | None = None
    source: HttpUrl
    checked: date


class PriceMatch(_Model):
    """Which prices an account credit pays for, or an automatic discount applies to.

    Attributes:
        service: The price's service code.
        filters: Conditions on the price's attributes; every one must match.
    """

    service: str = Field(min_length=1)
    filters: dict[str, str] = {}


class AutomaticDiscount(_Model):
    """A discount the provider applies by itself to a machine that runs the whole month.

    Attributes:
        id: Unique within the provider, such as ``sustained_use_n1``.
        label: What it is, in plain words, shown on its line item.
        levels: The percentages of the price paid in each equal part of the month, first to
            last: ``[100, 80, 60, 40]`` averages 70% over a full month.
        prices: The prices it applies to.
        source: The provider page that states the discount.
        checked: The day the source was read.
    """

    id: Key
    label: str = Field(min_length=1)
    levels: list[Decimal] = Field(min_length=1)
    prices: list[PriceMatch] = Field(min_length=1)
    source: HttpUrl
    checked: date


class CommitmentName(_Model):
    """Where a price list files the committed rate of an on-demand price under another name.

    Attributes:
        service: The price's service code, the same for both.
        price: Conditions on the on-demand price's attributes.
        commitment: The filters of its committed rate, without the term.
        keep: Attributes of the on-demand price that its committed rate shares, such as a
            ``productName`` that differs from one machine series to the next.
    """

    service: str = Field(min_length=1)
    price: dict[str, str] = Field(min_length=1)
    commitment: dict[str, str] = Field(min_length=1)
    keep: list[str] = []


class AccountCharge(_Model):
    """A plan fee, or the credit that comes with a plan, charged once per account.

    Attributes:
        id: Unique within the provider, such as ``workers_paid``.
        kind: ``fee`` adds the price once; ``credit`` pays for the charges in ``covers`` up
            to the price.
        title: A short name, such as ``Workers Paid plan``.
        applies_to: Resource types; the charge applies when the stack holds any of them.
        price: The monthly fee, or the credit's monthly amount.
        covers: With ``credit``, the prices it pays for.
        explanation: Plain words shown in the UI, including what is assumed.
        reference: The provider page that states the fee or credit.
    """

    id: Key
    kind: Literal["fee", "credit"]
    title: str = Field(min_length=1, max_length=60)
    applies_to: list[str] = Field(min_length=1)
    price: PriceSelector
    covers: list[PriceMatch] = []
    explanation: str = Field(min_length=1)
    reference: HttpUrl

    @model_validator(mode="after")
    def _covers(self) -> Self:
        if (self.kind == "credit") != bool(self.covers):
            msg = "a credit needs covers, and a fee takes none"
            raise ValueError(msg)
        return self


class ManualUsageKey(_Model):
    """A usage key that users enter by hand or that comes from somewhere other than a mapping.

    Attributes:
        key: The usage key.
        description: What the figure is and its unit, shown next to the input field.
    """

    key: Key
    description: str = Field(min_length=1)
