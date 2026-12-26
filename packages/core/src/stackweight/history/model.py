"""What one version of a stack changed against another, as the API, the CLI and the web show it.

A :class:`Change` splits the difference between two monthly totals into steps. Each step is one
cause, and the steps of a change always add up to the difference exactly: they are measured one
after the other, by pricing the whole system again with one more cause applied.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer

from stackweight.models.parsed_stack import Framework
from stackweight.models.resource import ProviderName
from stackweight.models.values import JSONValue
from stackweight.pricing.missing import MissingPrices
from stackweight.timeline.scales import Scales

__all__ = [
    "AttributeChange",
    "Capacity",
    "Change",
    "ChangeSide",
    "DeploymentChange",
    "Limit",
    "LoadFix",
    "LoadScene",
    "Move",
    "ResourceChange",
    "ResourceVersion",
    "Step",
    "StepKind",
    "TrafficChange",
]

type Money = Annotated[Decimal, PlainSerializer(str, return_type=str)]

type StepKind = Literal["add", "remove", "change", "follow", "load", "price", "priced"]
"""Why a step moved the price.

``add``, ``remove`` and ``change`` were edited in the code. ``follow`` was edited by nobody: it
moved because of an edit. ``load`` comes from the load definition, ``price`` from the provider's
price list or from the discounts, commitments and credits that were entered, and ``priced`` is a
cost that was always there and that this version prices for the first time (or prices better).
"""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AttributeChange(_Model):
    """One setting that differs. ``None`` is a setting that is not there."""

    name: str
    before: JSONValue
    after: JSONValue
    file: str | None = None
    line: int | None = None


class Step(_Model):
    """One cause and what it did to the monthly total.

    Attributes:
        id: Stable within the change, such as ``s3``.
        kind: Why the price moved.
        address: The resource the money is on, or ``None`` for an account-wide charge.
        label: Its short name.
        title: What happened, such as "db primary made smaller".
        why: The reason in one line, such as "instance_class: db.t3.large to db.t3.medium".
        usd: What it adds to the total, negative for a saving; ``None`` when it has no price.
        caused_by: The ``id`` of the edit behind a ``follow`` step.
        attributes: The settings that were edited.
        file: Where it is declared.
        line: The line in that file.
        deployment: The deployment it belongs to.
        count: How many resources the step stands for, when like ones are shown as one.
        lost_price: Part of it has no known price any more. ``usd`` is then what left the
            total, not a saving: nobody knows what it costs now.
    """

    id: str
    kind: StepKind
    address: str | None
    label: str
    title: str
    why: str
    usd: Money | None
    caused_by: str | None = None
    attributes: list[AttributeChange] = []
    file: str | None = None
    line: int | None = None
    deployment: str | None = None
    count: int = 1
    lost_price: bool = False


class ResourceChange(_Model):
    """One resource before and after.

    ``status`` is ``same`` for a resource whose cost and settings did not change; those are only
    listed when they have another address now. ``before_address`` is set when the resource was
    matched under another address: it moved to another file, module or framework.
    """

    address: str
    before_address: str | None = None
    label: str
    type: str
    provider: ProviderName
    deployment: str | None = None
    status: Literal["added", "removed", "changed", "follows", "same"]
    before_usd: Money | None = None
    after_usd: Money | None = None
    attributes: list[AttributeChange] = []
    steps: list[str] = []
    """The ids of the steps on this resource."""


class Limit(_Model):
    """How full one limit of one part is at the peak.

    Attributes:
        address: The part. For several that share the work, their group, or the first of them when
            they are written one by one.
        label: Its short name, for people.
        dimension: The limit, such as ``writes_per_s``.
        title: The limit in words, such as "writes per second".
        used: Share of the capacity in use; 1.0 is full.
        demand: What is asked of it.
        capacity: What it can take.
        unit: The unit of both.
        members: The resources, when the part is several.
    """

    address: str
    label: str
    dimension: str
    title: str
    used: float
    demand: float | None = None
    capacity: float | None = None
    unit: str = ""
    members: list[str] = []


class Capacity(_Model):
    """What one side holds under one scenario."""

    users: float
    """Users the scenario asks for."""
    holds_users: float | None
    """Users it can hold before the first limit is reached."""
    first: Limit | None
    """The limit that is reached first."""
    limits: list[Limit] = []
    """Every limit, the fullest first."""
    hours_over: float | None = None
    """Hours of the day in which a limit is passed."""


class LoadFix(_Model):
    """What one edit did to the load, and where.

    ``helps`` is false for an edit that made a part fuller. ``before`` and ``after`` hold the
    limits that moved, in the same order.
    """

    step: str | None
    title: str
    why: str
    address: str
    label: str
    helps: bool
    before: list[Limit]
    after: list[Limit]
    holds_before: float | None = None
    holds_after: float | None = None
    usd: Money | None = None


class LoadScene(_Model):
    """Both sides under one scenario, and the fixes in between."""

    name: str
    before: Capacity
    after: Capacity
    fixes: list[LoadFix] = []
    day: list[float] = []
    """The load of each hour from midnight as a share of the peak, 24 of them; empty when the
    load definition does not say how the day goes."""


class TrafficChange(_Model):
    """What goes from one part to another at the peak, on both sides.

    A side is ``None`` when it has no load definition, which is not the same as no traffic.
    """

    source: str
    target: str
    unit: str
    """``requests``, ``reads``, ``writes`` or ``messages``."""
    before_per_s: float | None
    after_per_s: float | None


class ScalingChange(_Model):
    """How one part scales on both sides, where that differs.

    Attributes:
        address: The part.
        label: Its short name, for people.
        text: What differs: ``most 4 to 12 instances``.
        before: How it scaled; ``None`` when it did not.
        after: How it scales; ``None`` when it does not any more.
        usd_at_most: What the change adds to a month in which it always has the most it may have;
            ``None`` when that is not known, or the part is only on one side.
    """

    address: str
    label: str
    text: str
    before: Scales | None = None
    after: Scales | None = None
    usd_at_most: Money | None = None


class DeploymentChange(_Model):
    """One deployment of the system on both sides."""

    name: str
    status: Literal["added", "removed", "changed", "same"]
    framework_before: Framework | None = None
    framework_after: Framework | None = None
    before_usd: Money | None = None
    after_usd: Money | None = None


class Move(_Model):
    """How resources were matched when the two sides are written in different ways."""

    matched: int
    renamed: int
    only_before: int
    only_after: int


class ChangeSide(_Model):
    """One of the two versions."""

    total_usd: Money
    coverage: float
    """Share of the resources that have a price, 0 to 1."""
    resources: int
    unpriced: list[str] = []
    """Labels of what has no price, and of what has a part without one."""
    partly_priced: list[str] = []
    """Those of ``unpriced`` that have a price for all but a part of what they do."""
    left_out: list[str] = []
    """What the code asks for that was not read or is not known, so that no figure holds it."""
    frameworks: list[Framework] = []


class Change(_Model):
    """Everything that differs between two versions of a system.

    Attributes:
        before: The version compared from.
        after: The version compared to.
        delta_usd: ``after`` minus ``before``; the sum of the steps' ``usd``.
        same_inputs: Whether both sides were priced with the same prices and load, so only edits
            in the code are left.
        steps: The causes, in the order they were applied.
        resources: The resources that differ.
        deployments: The deployments of either side.
        scenes: The load of both sides under each scenario; empty without a load definition.
        scaling: The parts that scale in another way, the largest difference first.
        match: How resources were paired.
        summary: Two or three plain sentences: the largest rise, the largest saving, and what
            the system now holds.
        lost_price: Labels of what had a price before and has none now. The later total leaves
            their cost out, so the difference says nothing about the bill.
        not_known: Labels of what differs and has no known price, before or after. ``delta_usd``
            leaves it out.
        missing_prices: The services that no price file holds, on either side, and how to get them.
        grouped: Whether steps stand for several edits, because there were too many to price one
            by one. They still add up exactly.
    """

    before: ChangeSide
    after: ChangeSide
    delta_usd: Money
    same_inputs: bool = False
    steps: list[Step]
    resources: list[ResourceChange]
    deployments: list[DeploymentChange] = []
    scenes: list[LoadScene] = []
    scaling: list[ScalingChange] = []
    match: Move
    summary: str
    lost_price: list[str] = []
    not_known: list[str] = []
    missing_prices: list[MissingPrices] = []
    grouped: bool = False


class ResourceVersion(_Model):
    """One version in the life of one resource."""

    version: str
    at: datetime
    usd: Money | None
    status: Literal["added", "removed", "changed", "follows", "same"]
    title: str
    attributes: list[AttributeChange] = []
