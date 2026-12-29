"""The estimate engine's inputs and outputs.

Money is ``Decimal`` in USD everywhere; quantities are ``Decimal`` too, so a line item's
monthly cost is exactly its quantity times its unit price (or its tiered cost).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.config import JsonDict

from stackweight.kubernetes.model import ClusterFit
from stackweight.models.left_out import LeftOut
from stackweight.models.values import Source, Unknown
from stackweight.pricing.money import Amount

__all__ = [
    "Alternative",
    "Coverage",
    "DisplayTotal",
    "Estimate",
    "Flow",
    "LineItem",
    "ResourceState",
    "TierPool",
    "Totals",
    "UnpricedReason",
    "UsageFigure",
    "UsageMap",
    "WorkedOutCost",
    "WorkedOutTotal",
    "estimate_json",
]

type UsageMap = dict[str, dict[str, float | Unknown]]
"""Monthly usage figures: resource address to usage key to quantity (or ``Unknown``)."""


class ResourceState(StrEnum):
    """How completely a resource is priced."""

    PRICED = "priced"
    PRICED_WITH_ASSUMPTIONS = "priced_with_assumptions"
    FREE = "free"
    EXCLUDED = "excluded"
    UNPRICED = "unpriced"


class UnpricedReason(StrEnum):
    """Why a component or resource has no price. Line item reasons start with one of these."""

    NO_COST_MODEL = "no_cost_model"
    UNKNOWN_INPUT = "unknown_input"
    REGION_UNKNOWN = "region_unknown"
    PRICE_NOT_FOUND = "price_not_found"
    NOT_PUBLISHED = "not_published"
    INVALID_QUANTITY = "invalid_quantity"
    EXPRESSION_FAILED = "expression_failed"
    PRICE_TIERS = "price_tiers"
    COMMITMENT_PRICE_NOT_FOUND = "commitment_price_not_found"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Flow(_Model):
    """Data moving between two resources in a month, from the load engine.

    Attributes:
        source: The sending resource's address.
        target: The receiving resource's address, or a name outside the stack such as
            ``internet``.
        bytes_per_month: Bytes sent in an average month.
        via: The address of a resource the data passes through (a NAT gateway), if any.
        assumed: The bytes come from an assumed size per call (a database or cache call
            whose relation gives no ``bytes_each``), so line items priced from the flow
            read an assumed input.
    """

    source: str
    target: str
    bytes_per_month: float = Field(ge=0)
    via: str | None = None
    assumed: bool = False


class TierPool(_Model):
    """Line items whose price tiers were run once, on their summed quantity.

    Providers apply volume tiers to an account's total use of a price, not to each resource
    on its own. When several line items share a price whose tiers they cross together, the
    tiers are run on the sum and the cost shared out in proportion to each item's quantity.

    Attributes:
        quantity: The summed quantity of every line item in the pool, in the item's unit.
        lines: How many line items share it.
    """

    quantity: Amount
    lines: int = Field(ge=2)


class UsageFigure(_Model):
    """A usage figure nobody gave, worked out from the stack and its load.

    Attributes:
        key: The usage key.
        value: The monthly figure the cost rests on.
        low: The lowest figure to expect.
        high: The highest figure to expect.
        reason: How it was worked out, in plain words.
        reference: The page that documents what is counted.
    """

    key: str
    value: float
    low: float
    high: float
    reason: str
    reference: str


class WorkedOutCost(_Model):
    """What a line item costs at the ends of the worked-out figures it rests on.

    Attributes:
        low_usd: The monthly cost at the lowest figures.
        high_usd: The monthly cost at the highest figures.
        figures: The figures, by key.
    """

    low_usd: Amount
    high_usd: Amount
    figures: list[UsageFigure]


class WorkedOutTotal(_Model):
    """The part of the total that rests on worked-out usage figures.

    Attributes:
        usd: What those figures add to the total, after free allowances and discounts.
        low_usd: What they add at their lowest.
        high_usd: What they add at their highest.
        lines: How many line items rest on them.
    """

    usd: Amount
    low_usd: Amount
    high_usd: Amount
    lines: int = Field(ge=1)


def _is_none(value: object) -> bool:
    return value is None


def _can_be_missing(schema: JsonDict) -> None:
    schema.pop("default", None)


_WHEN_THERE: Final = Field(default=None, exclude_if=_is_none, json_schema_extra=_can_be_missing)
"""Left out of JSON when there is none; without a default in the schema, a reader knows it."""


class OwnPriceUse(_Model):
    """The price a person entered that a line item was priced with.

    Attributes:
        amount: The price in ``currency``, for ``per`` units.
        currency: ISO 4217 code; the line itself is in US dollars.
        unit: What it is paid for.
        per: How many units the amount is for.
        note: Where the person has it from.
        entered_by: Who entered it.
        entered_on: The day it was entered or last changed.
        instead_of_pulled: Whether it took the place of a price from the price list.
    """

    amount: Amount
    currency: str
    unit: str
    per: Amount
    note: str
    entered_by: str | None = None
    entered_on: date | None = None
    instead_of_pulled: bool = False


class LineItem(_Model):
    """One priced (or unpriced) part of the estimate.

    Attributes:
        address: The resource address, or ``adjustment.<provider>`` for adjustments that
            belong to no one resource.
        component_id: The cost component id; ``adjustment:<kind>`` for adjustments.
        category: ``fixed``, ``usage`` or ``hidden``.
        quantity: The monthly quantity in ``unit``; ``None`` when it is not known.
        unit: The quantity's unit.
        unit_price_usd: The price per unit; for a tiered price, the average over the
            quantity. ``None`` when unpriced.
        monthly_usd: The monthly cost; negative for savings; ``None`` when unpriced.
        priced: Whether the item has a cost.
        reason: Why it is unpriced, starting with an :class:`UnpricedReason` value.
        price_skus: The SKUs of the price used.
        alternatives: Other SKUs that matched and were not chosen.
        snapshot_id: The price snapshot the price came from.
        input_sources: Where each input the item read came from, by input name (attribute
            name, ``usage.<key>``, ``region``, ``zone``).
        rule_id: The hidden-cost rule that produced the item.
        flow: The data flow a flow-scope hidden rule priced.
        label: A plain-language name for an adjustment line, such as ``AWS free allowance:
            CloudFront 1 TB data out``.
        tier_pool: Set when the item's cost comes from tiers run on the summed quantity of
            several items (see :class:`TierPool`).
        worked_out: Set when the item rests on usage figures nobody gave, which were worked
            out from the stack: its lowest and highest cost and the reasons.
        own_price: Set when a person entered the price.
    """

    address: str
    component_id: str
    category: Literal["fixed", "usage", "hidden"]
    quantity: Amount | None
    unit: str
    unit_price_usd: Amount | None
    monthly_usd: Amount | None
    priced: bool
    reason: str | None = None
    price_skus: list[str] = []
    alternatives: list[str] = []
    snapshot_id: str | None = None
    input_sources: dict[str, Source] = {}
    rule_id: str | None = None
    flow: Flow | None = None
    label: str | None = None
    tier_pool: TierPool | None = None
    worked_out: Annotated[WorkedOutCost | None, _WHEN_THERE] = None
    own_price: Annotated[OwnPriceUse | None, _WHEN_THERE] = None


class Alternative(_Model):
    """Another way to pay for part of a resource's bill, cheaper than the lines it replaces.

    Alternatives are suggestions: they are not in the totals.

    Attributes:
        id: What kind of alternative, such as a plan id or ``aws.s3_gateway_endpoint``.
        address: The resource whose lines it replaces.
        title: A short name, such as ``CloudFront Premium flat-rate plan``.
        monthly_usd: What the alternative costs a month.
        replaces_usd: What the lines it replaces cost a month now.
        saving_usd: ``replaces_usd - monthly_usd``; above zero.
        replaces: The component ids of the lines it replaces.
        explanation: Plain words on what it is and what it covers.
        reference: The provider page it follows.
    """

    id: str
    address: str
    title: str
    monthly_usd: Amount
    replaces_usd: Amount
    saving_usd: Amount
    replaces: list[str]
    explanation: str
    reference: str


class Coverage(_Model):
    """How much of the stack is priced.

    Attributes:
        counts: Resources per state; every state is present.
        unpriced_reasons: Unpriced resources per :class:`UnpricedReason` value.
        score: How much of the stack is priced, from 0 to 1: the resources that are priced or
            free over all that are not excluded. A resource with charges that have no price
            counts for the share of its charges that do. 1.0 when every resource is excluded or
            there are none.
        partly_priced: Resources counted as priced that have a charge without a price.
        charges_without_price: Those charges, which the total leaves out.
        left_out: What the code asks for that is no resource of the stack: a module or template
            that is not there, a file that cannot be read, a type nobody here knows. Each counts
            as one thing without a price.
    """

    counts: dict[ResourceState, int]
    unpriced_reasons: dict[str, int]
    score: float
    partly_priced: int = 0
    charges_without_price: int = 0
    left_out: list[LeftOut] = []


class Totals(_Model):
    """Monthly totals in USD, over priced line items only."""

    total_usd: Amount
    by_provider: dict[str, Amount]
    by_category: dict[str, Amount]
    by_service: dict[str, Amount]


class DisplayTotal(_Model):
    """The expected total converted to the organisation's display currency.

    Attributes:
        code: ISO 4217 currency code.
        total: The expected monthly total in that currency.
        range: The low and high totals in that currency.
        usd_rate: Units of the currency per US dollar.
        rate_date: The day the rate was set.
        note: ``converted at <rate> on <date>``, shown next to converted figures.
    """

    code: str
    total: Amount
    range: tuple[Amount, Amount]
    usd_rate: Amount
    rate_date: date
    note: str


class Estimate(_Model):
    """The result of one estimate run.

    Attributes:
        line_items: Every line item, sorted by address, category and component.
        resource_states: State per managed resource address.
        resource_reasons: Why a resource is unpriced, free (listed as free, or its cost
            carried by its parent) or excluded, or why a charge of a priced one has no price.
            Resources priced in full have no entry.
        totals: The expected monthly totals.
        coverage: Coverage counts and score.
        range_usd: Totals at the low and high usage multipliers, with the worked-out part at
            its lowest and highest, or ``None`` when not computed.
        snapshot_ids: The price snapshot used per provider.
        display: The total in the display currency, when one is set.
        alternatives: Cheaper ways to pay for some lines (a flat-rate plan, a free gateway
            endpoint), with the saving; not in the totals.
        month: The month of the stack's life priced: stored data is its starting figure plus
            the growth up to the middle of that month.
        clusters: For stacks with Kubernetes workloads: how many nodes the pods need, how full
            the nodes are and each workload's share of their cost. The shares are part of the
            line items, not on top of them. Left out of JSON when there is no cluster.
        worked_out: The part of the total that rests on usage figures nobody gave, with its
            lowest and highest cost. Left out of JSON when there is none.
        viewers: Where the users are, as shares per edge geography, when a definition set or
            scenario says; ``None`` when they are near the stack's region.
    """

    line_items: list[LineItem]
    resource_states: dict[str, ResourceState]
    resource_reasons: dict[str, str] = {}
    totals: Totals
    coverage: Coverage
    range_usd: tuple[Amount, Amount] | None = None
    snapshot_ids: dict[str, str]
    display: DisplayTotal | None = None
    alternatives: list[Alternative] = []
    month: int = 1
    viewers: dict[str, float] | None = None
    worked_out: Annotated[WorkedOutTotal | None, _WHEN_THERE] = None
    clusters: Annotated[
        list[ClusterFit],
        # Without a default in the schema, a reader of the JSON knows it can be missing.
        Field(exclude_if=lambda fits: not fits, json_schema_extra=lambda s: s.pop("default")),
    ] = []


ZERO = Decimal(0)


def estimate_json(estimate: Estimate) -> str:
    """Return the estimate as JSON with sorted keys, two-space indents and a final newline.

    The same inputs and price snapshots give the same text, byte for byte.
    """
    data = estimate.model_dump(mode="json")
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
