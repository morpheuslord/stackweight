"""Loaded catalog content with the file each item came from."""

from __future__ import annotations

from dataclasses import dataclass, field

from stackweight.catalog.schema import (
    AccountCharge,
    AutomaticDiscount,
    CommitmentName,
    CostModel,
    DataSourceAssumption,
    DefaultRule,
    EdgeRule,
    ExpansionRule,
    FlatRatePlan,
    FreeAllowance,
    FreeTypes,
    HiddenRule,
    LinkRule,
    ManualUsageKey,
    SharedTables,
    SwapRule,
    UsageAssumption,
    UsageMapping,
)
from stackweight.pricing.pages import PricePage


@dataclass(frozen=True, slots=True)
class CatalogIssue:
    """A problem found in a catalog file.

    Attributes:
        path: The file, relative to the catalog directory, with ``/`` separators.
        message: What is wrong.
    """

    path: str
    message: str


@dataclass(frozen=True, slots=True)
class Located[T]:
    """A catalog item with the file it came from and the provider directory it sits in."""

    path: str
    provider: str
    item: T


@dataclass(slots=True)
class CatalogContent:
    """Every item loaded from a catalog directory, and the problems met while loading."""

    cost_models: list[Located[CostModel]] = field(default_factory=list)
    defaults: list[Located[DefaultRule]] = field(default_factory=list)
    expansions: list[Located[ExpansionRule]] = field(default_factory=list)
    hidden: list[Located[HiddenRule]] = field(default_factory=list)
    free: list[Located[FreeTypes]] = field(default_factory=list)
    edges: list[Located[EdgeRule]] = field(default_factory=list)
    links: list[Located[LinkRule]] = field(default_factory=list)
    tables: list[Located[SharedTables]] = field(default_factory=list)
    usage_maps: list[Located[UsageMapping]] = field(default_factory=list)
    assumptions: list[Located[DataSourceAssumption]] = field(default_factory=list)
    usage_assumptions: list[Located[UsageAssumption]] = field(default_factory=list)
    allowances: list[Located[FreeAllowance]] = field(default_factory=list)
    manual_keys: list[Located[ManualUsageKey]] = field(default_factory=list)
    plans: list[Located[FlatRatePlan]] = field(default_factory=list)
    swaps: list[Located[SwapRule]] = field(default_factory=list)
    account_charges: list[Located[AccountCharge]] = field(default_factory=list)
    automatic: list[Located[AutomaticDiscount]] = field(default_factory=list)
    commitment_names: list[Located[CommitmentName]] = field(default_factory=list)
    price_pages: list[Located[PricePage]] = field(default_factory=list)
    issues: list[CatalogIssue] = field(default_factory=list)
