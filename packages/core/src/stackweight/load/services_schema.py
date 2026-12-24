"""The ``services`` part of a definition file: what the application uses outside the stack."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, HttpUrl, model_validator

from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue
from stackweight.units import UnitError, parse_ms, parse_size

__all__ = [
    "SERVICE_KINDS",
    "SERVICE_PREFIX",
    "IncludedDef",
    "ServiceDef",
    "ServiceKind",
    "ServicePriceDef",
]

SERVICE_PREFIX: Final = "service."
"""Addresses of services named in the definitions start with this."""

type ServiceKind = Literal["api", "database", "cache", "queue", "storage", "warehouse", "other"]
SERVICE_KINDS: Final = ("api", "database", "cache", "queue", "storage", "warehouse", "other")


def _money(value: Any) -> Any:  # noqa: ANN401  # pydantic passes whatever the YAML holds
    """Accept a number or a decimal in quotes; keep every digit."""
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        msg = f"give an amount in US dollars, got {value!r}"
        raise ValueError(msg)
    try:
        amount = Decimal(str(value).strip().removeprefix("$"))
    except InvalidOperation:
        msg = f"give an amount in US dollars, got {value!r}"
        raise ValueError(msg) from None
    if not amount.is_finite() or amount < 0:
        msg = f"an amount is zero or more, got {value!r}"
        raise ValueError(msg)
    return amount


def _bytes(value: Any) -> Any:  # noqa: ANN401
    try:
        return float(parse_size(value))
    except UnitError as exc:
        raise ValueError(str(exc)) from None


def _duration(value: Any) -> Any:  # noqa: ANN401
    try:
        return parse_ms(value)
    except UnitError as exc:
        raise ValueError(str(exc)) from None


type Money = Annotated[Decimal, BeforeValidator(_money, json_schema_input_type=float | str)]
type Bytes = Annotated[float, BeforeValidator(_bytes, json_schema_input_type=float | str)]
type Milliseconds = Annotated[float, BeforeValidator(_duration, json_schema_input_type=float | str)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class IncludedDef(_Model):
    """What the price already covers each month, taken off before the rest is charged."""

    calls: float = Field(default=0, ge=0)
    bytes_out: Bytes = 0.0
    bytes_in: Bytes = 0.0
    bytes_stored: Bytes = 0.0
    bytes_scanned: Bytes = 0.0


class ServicePriceDef(_Model):
    """What a service costs, in US dollars, as its contract or pricing page says.

    Attributes:
        per_month: A fixed monthly fee.
        per_hour: Per running hour (730 a month unless ``running_hours_per_month`` is set).
        per_credit: Per credit or unit a warehouse uses while it runs.
        per_call: Per request, query or message.
        per_gb_out: Per GB (10^9 bytes) the service sends back.
        per_gb_in: Per GB sent to the service.
        per_gb_month: Per GB kept for a month (``stored_bytes`` in ``usage``).
        per_tb_scanned: Per TB (10^12 bytes) a query reads.
        included: What is free each month.
        reference: The page or contract the figures come from.
    """

    per_month: Money | None = None
    per_hour: Money | None = None
    per_credit: Money | None = None
    per_call: Money | None = None
    per_gb_out: Money | None = None
    per_gb_in: Money | None = None
    per_gb_month: Money | None = None
    per_tb_scanned: Money | None = None
    included: IncludedDef = Field(default_factory=IncludedDef)
    reference: HttpUrl | None = None

    @model_validator(mode="after")
    def _some_price(self) -> Self:
        if not self.amounts():
            msg = "a price needs at least one amount, such as per_month or per_call"
            raise ValueError(msg)
        return self

    def amounts(self) -> dict[str, str]:
        """Return the amounts that are set, as decimal text."""
        names = (n for n in type(self).model_fields if n.startswith("per_"))
        found = {n: getattr(self, n) for n in names}
        return {n: format(v, "f") for n, v in found.items() if v is not None}


class ServiceDef(_Model):
    """One service the application uses that the stack's code does not declare.

    It is one of three things:

    - ``kind`` (with ``host`` when it has one): any service, priced by ``price``. When the
      application's settings already name the host, this replaces the node found there;
    - ``type`` with ``attributes`` and ``region``: a resource the catalog knows, such as a
      ``supabase_project`` made by hand, priced like one in the code;
    - ``resource``: an address of the stack that has no published price, to give it one.

    Attributes:
        kind: What sort of service it is.
        type: A resource type of the catalog.
        resource: An address in the stack.
        attributes: The resource's settings, for ``type``.
        host: The host name the application calls.
        label: The name shown.
        cloud: The cloud it runs in, when known; it decides what traffic to it costs.
        region: Its region.
        latency: How long the application waits for one call.
        price: What it costs.
        limits: The most it takes, by capacity dimension (``service_call_per_s: 100``,
            ``connections: 60``).
        description: Free text.
    """

    kind: ServiceKind | None = None
    type: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9]*_[a-z0-9_]+$")
    resource: str | None = Field(default=None, min_length=1)
    attributes: dict[str, JSONValue] = Field(default_factory=dict)
    host: str | None = Field(default=None, pattern=r"^[A-Za-z0-9.-]+$", max_length=253)
    label: str | None = Field(default=None, max_length=100)
    cloud: Literal["aws", "azure", "gcp"] | None = None
    region: str | None = Field(default=None, max_length=64)
    latency: Milliseconds | None = None
    price: ServicePriceDef | None = None
    limits: dict[Dimension, float] = Field(default_factory=dict)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        given = [n for n in ("kind", "type", "resource") if getattr(self, n) is not None]
        if len(given) != 1:
            msg = "a service needs exactly one of 'kind', 'type' or 'resource'"
            raise ValueError(msg)
        if self.attributes and self.type is None:
            msg = "'attributes' is only used with 'type'"
            raise ValueError(msg)
        if self.type is not None and self.price is not None:
            msg = "a service with 'type' is priced by the catalog; use 'kind' to give a price"
            raise ValueError(msg)
        if self.resource is not None and (self.host or self.cloud or self.region or self.label):
            msg = "with 'resource' only 'price', 'limits' and 'latency' can be set"
            raise ValueError(msg)
        if any(v <= 0 for v in self.limits.values()):
            msg = "a limit is more than zero"
            raise ValueError(msg)
        return self
