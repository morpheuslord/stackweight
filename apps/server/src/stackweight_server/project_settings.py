"""Project settings stored in ``projects.settings``."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Any, Final, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from stackweight.estimate.own_prices import OwnPrice
from stackweight.load.drivers import MAX_MONTH
from stackweight.pricing.edge import check_viewers
from stackweight.providers import ProviderName
from stackweight.security.model import Accepted
from stackweight.units import HOURS_PER_MONTH

Cloud = Literal["aws", "azure", "gcp"]
"""The providers that sell savings plans and reserved capacity."""
Percent = Annotated[Decimal, Field(ge=0, le=100)]
Credit = Annotated[Decimal, Field(ge=0, le=10_000_000)]
"""US dollars a month."""
Region = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")]
"""A provider region name as the provider writes it: ``ap-south-1``, ``asia-south1``."""

NOT_PRICED: Final = frozenset(
    {"retain_uploads", "accept_agent_code", "display_currency", "cloud_security"}
)
"""Settings that change no estimate; any other has the newest scans worked out again."""

#: Currencies a project can show figures in. Prices are in US dollars and the server has no
#: exchange rate source, so only US dollars for now.
DisplayCurrency = Literal["USD"]


MAX_OWN_PRICES: Final = 300


class KeptPrice(OwnPrice):
    """A price a person entered, with the id it is changed and removed by."""

    id: uuid.UUID


class Commitment(BaseModel):
    """Savings plan or reserved capacity coverage for one provider.

    Attributes:
        provider: Cloud provider.
        kind: ``savings_plan`` or ``reserved``.
        coverage_percent: Share of eligible usage the commitment covers.
        term_years: Commitment term.
        payment: How the commitment is paid; the price list has a rate for each way.
        discount_percent: What the commitment takes off, from the provider's console or pricing
            page. With it the price list is not asked, which is how to enter a savings plan or a
            flexible commitment whose rates no price list holds.
        used_percent: How much of the commitment is used, above 0. The unused rest is paid too.
    """

    model_config = ConfigDict(extra="forbid")

    provider: Cloud
    kind: Literal["savings_plan", "reserved"]
    coverage_percent: Percent
    term_years: Literal[1, 3]
    payment: Literal["no_upfront", "partial_upfront", "all_upfront"] = "no_upfront"
    discount_percent: Percent | None = None
    used_percent: Annotated[Decimal, Field(gt=0, le=100)] = Decimal(100)


class CloudSecurity(BaseModel):
    """The security map of the running cloud. It is off, and needs a scanner, unless set up.

    Attributes:
        enabled: Whether the project has a security map and its cloud may be read.
        depth: ``map`` reads the account with cloudg alone. ``full`` also runs the scanners that
            come with it, which takes much longer.
        schedule: How often the cloud is read without anybody asking.
        regions: The regions to read; those of the newest scan when empty.
        accepted: Problems of the map that may stay as they are, with the reason.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    depth: Literal["map", "full"] = "map"
    schedule: Literal["off", "daily", "weekly"] = "off"
    regions: list[Region] = Field(default_factory=list, max_length=50)
    accepted: list[Accepted] = Field(default_factory=list, max_length=200)


class ProjectSettings(BaseModel):
    """Settings one project controls.

    Attributes:
        retain_uploads: Keep uploaded archives after parsing (deleted by default).
        discounts: Discount percentage per provider, shown as an adjustment in estimates.
        commitments: Commitment coverage, shown as an adjustment in estimates.
        credits: Dollars of credit each provider's bill gets in a month, such as the credit of
            a new account, shown as an adjustment that pays what is left after the discounts.
        month_hours: Hours the stack runs in a month: 730, the average month, unless set.
        default_definition_set_id: Definition set used for new scenarios.
        default_regions: Per provider, the region priced for a resource whose region the
            stack does not say. The value is marked as a default in every source badge.
        display_currency: Currency the project's figures are shown in.
        apply_free_allowances: Subtract the providers' always-free monthly allowances
            (CloudFront's first 1 TB, the first 100 GB of internet egress and so on) once per
            account, as negative line items. Turn off when the cloud account already uses
            them for something else.
        estimate_month: Which month of the stack's life scenarios price when they do not
            say: stored data is the starting figure plus the growth up to the middle
            of that month.
        viewers: Where the project's users are, as a share per edge geography adding up to
            1, for scenarios and definitions that do not say; ``None`` means near the
            stack's region.
        accept_agent_code: Accept the code files an agent sends with a scan, and keep them like
            kept uploads. Off by default: the agent then sends results only.
        cloud_security: The security map of the running cloud, off by default.
        own_prices: Prices people entered. They have requests of their own, which say who did;
            a change of the settings as a whole leaves them out.
    """

    model_config = ConfigDict(extra="forbid")

    retain_uploads: bool = False
    discounts: dict[ProviderName, Percent] = Field(default_factory=dict)
    commitments: list[Commitment] = Field(default_factory=list, max_length=20)
    credits: dict[ProviderName, Credit] = Field(default_factory=dict)
    month_hours: int = Field(default=HOURS_PER_MONTH, ge=1, le=744)
    default_definition_set_id: uuid.UUID | None = None
    default_regions: dict[ProviderName, Region] = Field(default_factory=dict)
    display_currency: DisplayCurrency = "USD"
    apply_free_allowances: bool = True
    estimate_month: int = Field(default=1, ge=1, le=MAX_MONTH)
    viewers: Annotated[
        dict[str, Annotated[float, Field(ge=0, le=1)]] | None, AfterValidator(check_viewers)
    ] = None
    accept_agent_code: bool = False
    cloud_security: CloudSecurity = Field(default_factory=CloudSecurity)
    own_prices: list[KeptPrice] = Field(default_factory=list, max_length=MAX_OWN_PRICES)

    @classmethod
    def of(cls, raw: dict[str, Any] | None) -> ProjectSettings:
        """Read stored settings, ignoring keys this version does not know."""
        fields = set(cls.model_fields)
        known = {k: v for k, v in (raw or {}).items() if k in fields}
        return cls.model_validate(known)
