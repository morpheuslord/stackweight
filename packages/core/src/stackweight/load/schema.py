"""The definition file's data model (design section 10.2).

These models check shape only: types, required fields and value ranges. Cross-field checks
that need the whole document (driver references, operation names, units, relation cycles)
are made by :func:`stackweight.load.definitions.compile_definitions`, which reports every
problem at once as :class:`Diagnostic` entries.
"""

from __future__ import annotations

import math
import re
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from stackweight.errors import StackweightError
from stackweight.load.request_schema import RequestDef, ThenDef
from stackweight.load.services_schema import ServiceDef
from stackweight.load.targets_schema import SelectorDef, Target
from stackweight.pricing.edge import check_viewers
from stackweight.timeline.schema import ClientsDef, GoalsDef, LoadProfileDef, RuntimeDef
from stackweight.units import Every

__all__ = [
    "HOURS_PER_DAY",
    "NAME_PATTERN",
    "PEAK_FACTOR_DRIVER",
    "ActionDef",
    "DefinitionDoc",
    "DefinitionError",
    "Diagnostic",
    "DriverDef",
    "HopDef",
    "RelationDef",
    "SelectorDef",
    "Target",
    "ThenDef",
    "UsageDef",
    "check_time_profile",
]

PEAK_FACTOR_DRIVER: Final = "peak_factor"
"""A count driver with this name sets the peak factor; it is never scaled."""

NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
"""Driver and action names: lower case letters, digits and underscores."""


def _finite_non_negative(value: float) -> float:
    if not math.isfinite(value) or value < 0:
        msg = f"must be a finite number of zero or more, got {value!r}"
        raise ValueError(msg)
    return value


def _no_switch(value: object) -> object:
    """Refuse ``true`` and ``on``, which would count as 1, and numbers without an end."""
    if isinstance(value, bool):
        msg = f"give a number, got {str(value).lower()}"
        raise ValueError(msg)  # a validator reports a ValueError
    if isinstance(value, str) and value.lstrip("+-").lower() in (".inf", ".nan"):
        msg = f"must be a finite number of zero or more, got {value}"
        raise ValueError(msg)
    return value


type NonNegative = Annotated[
    float, BeforeValidator(_no_switch), AfterValidator(_finite_non_negative)
]
type Amount = int | float | str


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Diagnostic(_Model):
    """One problem found in a definition set.

    Attributes:
        level: ``error`` stops the set from being saved; ``warning`` does not.
        path: Where the problem is, such as ``actions.send_message.rate``.
        message: What is wrong, in plain words.
    """

    level: Literal["error", "warning"]
    path: str
    message: str


class DefinitionError(StackweightError):
    """A definition set has errors.

    Attributes:
        diagnostics: Every problem found, errors first.
    """

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        """Create the error from ``diagnostics``."""
        self.diagnostics = sorted(diagnostics, key=lambda d: (d.level != "error", d.path))
        first = self.diagnostics[0] if self.diagnostics else None
        summary = f"{first.path}: {first.message}" if first else "invalid definitions"
        more = len(self.diagnostics) - 1
        super().__init__(summary + (f" (and {more} more)" if more > 0 else ""))


class DriverDef(_Model):
    """A business input: a count (``users``) or a rate (``messages_per_user``).

    A rate with ``per`` is per entity of that count driver (``20 per users per day``); a rate
    without ``per`` is absolute.
    """

    kind: Literal["count", "rate"]
    value: NonNegative
    per: str | None = None
    every: Every | None = None
    unit: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _rate_fields(self) -> Self:
        if self.kind == "count" and (self.per is not None or self.every is not None):
            msg = "a count driver takes no 'per' or 'every'"
            raise ValueError(msg)
        if self.kind == "rate" and self.every is None:
            msg = "a rate driver needs 'every' (second, minute, hour, day or month)"
            raise ValueError(msg)
        return self


class ActionDef(_Model):
    """Something the business does, at a rate, causing operations.

    ``runs_on`` names the resources the action runs on when it is work done inside the stack,
    such as a queue consumer: its operations then start there (divided evenly) instead of
    outside the stack or where the API requests end.

    What one event does is said by ``ops`` (amounts per event, routed by the relations), by
    ``request`` (the steps of one request, each naming what it uses), or by both when they
    name different operations. With ``request``, ``latency_ms`` is worked out from the steps
    unless it is given.

    ``then`` names the actions it sets off. An action that others set off, or that the code
    shows being started by a queue, a bucket or a schedule, needs no ``rate``; with one, both
    add up.
    """

    rate: str | None = Field(default=None, min_length=1)
    ops: dict[str, Amount] = Field(default_factory=dict)
    request: RequestDef | None = None
    latency_ms: Amount | None = None
    runs_on: Target | None = None
    then: list[ThenDef] = Field(default_factory=list, max_length=50)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _does_something(self) -> Self:
        if not self.ops and self.request is None:
            msg = "an action needs 'ops', 'request' or both"
            raise ValueError(msg)
        if self.request is not None:
            clients = self.request.at is not None or self.request.url is not None
            if clients == (self.runs_on is not None):
                msg = "a request needs 'at' or 'url', or the action 'runs_on', and not both"
                raise ValueError(msg)
            inside = self.request.path or self.request.body or self.request.reply
            if self.runs_on is not None and inside:
                msg = "work that runs inside the stack has no 'path', 'body' or 'reply'"
                raise ValueError(msg)
        return self


type Split = Literal["even", "weighted", "by_zone", "all"]


def _check_weights(split: str, weights: dict[str, NonNegative] | None) -> None:
    if split == "weighted" and not weights:
        msg = "split 'weighted' needs 'weights'"
        raise ValueError(msg)
    if split != "weighted" and weights:
        msg = "'weights' is only used with split 'weighted'"
        raise ValueError(msg)


class HopDef(_Model):
    """A following hop of a relation: the operation continues to these targets."""

    to: Target
    split: Split = "even"
    weights: dict[str, NonNegative] | None = None
    then: HopDef | None = None

    @model_validator(mode="after")
    def _weights(self) -> Self:
        _check_weights(self.split, self.weights)
        return self


class RelationDef(_Model):
    """Routes one operation to the resources that handle it.

    ``actions`` limits the relation to the units of those actions. For one operation, an
    action that some relation names uses only the relations that name it; every other action
    uses the relations without ``actions``. ``miss_to`` is a target, or a hop with its own
    ``split`` and ``then`` (a CDN miss that goes to the load balancer and on to the servers).

    ``bytes_each`` is the bytes one unit of a counted operation moves, request and answer
    together; database, cache and queue calls have defaults
    (:data:`~stackweight.load.operations.DEFAULT_BYTES_EACH`). ``consistency`` says how
    ``db_read`` and ``db_write`` units count as request units on a store that bills them
    (DynamoDB): ``eventual`` reads (the default) count half a unit per 4 KB, ``strong`` reads
    one, ``transactional`` reads and writes two; writes count one unit per 1 KB (a write
    takes only ``transactional``).
    """

    op: str
    to: Target | None = None
    split: Split = "even"
    weights: dict[str, NonNegative] | None = None
    then: HopDef | None = None
    replicate_to: Target | list[Target] | None = None
    miss_ratio: Annotated[float, Field(ge=0, le=1)] | None = None
    miss_to: HopDef | Target | None = None
    via: Target | list[Target] | None = None
    bytes_each: Amount | None = None
    consistency: Literal["eventual", "strong", "transactional"] | None = None
    actions: list[str] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.to is None and self.via is None:
            msg = "a relation needs 'to', 'via' or both"
            raise ValueError(msg)
        if self.to is None and (self.then or self.replicate_to or self.miss_to):
            msg = "'then', 'replicate_to' and 'miss_to' need 'to'"
            raise ValueError(msg)
        if (self.miss_ratio is None) != (self.miss_to is None):
            msg = "'miss_ratio' and 'miss_to' go together"
            raise ValueError(msg)
        _check_weights(self.split, self.weights)
        return self

    def replicas(self) -> list[Target]:
        """Return ``replicate_to`` as a list."""
        if self.replicate_to is None:
            return []
        if isinstance(self.replicate_to, list):
            return list(self.replicate_to)
        return [self.replicate_to]

    def vias(self) -> list[Target]:
        """Return ``via`` as a list."""
        if self.via is None:
            return []
        return list(self.via) if isinstance(self.via, list) else [self.via]

    def miss_hop(self) -> HopDef | None:
        """Return ``miss_to`` as a hop (a plain target splits evenly with no further hop)."""
        if self.miss_to is None or isinstance(self.miss_to, HopDef):
            return self.miss_to
        return HopDef(to=self.miss_to)

    def applies_to(self, action: str, named: frozenset[str]) -> bool:
        """Whether the relation takes ``action``'s units.

        Args:
            action: The action.
            named: Every action that some relation for the same operation names.
        """
        if self.actions:
            return action in self.actions
        return action not in named


HOURS_PER_DAY: Final = 24
_PROFILE_TOLERANCE: Final = 1e-6


def check_time_profile(profile: list[float] | None) -> list[float] | None:
    """Check 24 hourly multipliers of average load whose mean is 1.0.

    Raises:
        ValueError: When there are not 24 values or they do not average 1.0.
    """
    if profile is None:
        return None
    if len(profile) != HOURS_PER_DAY:
        msg = f"time_profile needs {HOURS_PER_DAY} hourly values, got {len(profile)}"
        raise ValueError(msg)
    mean = math.fsum(profile) / HOURS_PER_DAY
    if abs(mean - 1.0) > _PROFILE_TOLERANCE:
        msg = f"time_profile values must average 1.0, got {mean:.6g}"
        raise ValueError(msg)
    return profile


class UsageDef(_Model):
    """Usage figures for the resources a target matches.

    Attributes:
        target: An address, pattern or selector; every resource it matches gets the figures.
        figures: Usage key to amount, in the unit the cost model reads (monthly counts,
            figures per second where the key says so); sizes such as ``800GiB`` are bytes.
    """

    target: Target
    figures: dict[str, Amount] = Field(min_length=1)


class DefinitionDoc(_Model):
    """A whole definition file.

    Attributes:
        version: The file format, 1.
        drivers: Business inputs by name.
        services: What the application uses outside the stack, by name. Relations name one as
            ``service.<name>``.
        actions: Actions by name.
        relations: How each operation is routed.
        time_profile: 24 hourly multipliers of average load (hour 0 to 23, mean 1.0), used
            when the scenario gives none.
        usage: Usage figures for cost components the load cannot measure, such as bytes
            stored. A figure here replaces the load's figure for the same resource and key;
            it is not scaled by load sweeps.
        viewers: Where the users are, as a share per geography (``united_states``,
            ``europe``, ``india`` ... see :data:`~stackweight.pricing.edge.
            VIEWER_GEOGRAPHIES`) adding up to 1. A CDN prices data out, requests and uploads
            by the edge geography that serves each viewer. When not given, every viewer is
            near the stack's region; a scenario can set its own.
        load_profile: How the load changes over time, for a simulation; a scenario can set
            its own.
        runtime: How groups of resources work: requests at once, scaling, connection pools.
        clients: How callers wait and retry.
        goals: What counts as good enough.
    """

    version: Literal[1]
    drivers: dict[str, DriverDef] = Field(default_factory=dict)
    services: dict[str, ServiceDef] = Field(default_factory=dict)
    actions: dict[str, ActionDef] = Field(default_factory=dict)
    relations: list[RelationDef] = Field(default_factory=list)
    time_profile: Annotated[list[NonNegative] | None, AfterValidator(check_time_profile)] = None
    usage: list[UsageDef] = Field(default_factory=list)
    viewers: Annotated[dict[str, NonNegative] | None, AfterValidator(check_viewers)] = None
    load_profile: LoadProfileDef | None = None
    runtime: list[RuntimeDef] = Field(default_factory=list, max_length=500)
    clients: ClientsDef = Field(default_factory=ClientsDef)
    goals: GoalsDef = Field(default_factory=GoalsDef)
