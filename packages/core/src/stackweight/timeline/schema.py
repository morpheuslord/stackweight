"""The parts of a definition file that say how load changes and how resources react to it.

``load_profile`` shapes the load over time, ``runtime`` says how a group of resources works
(how many requests an instance takes at once, how it scales, how large its connection pool is),
``clients`` how callers wait and retry, and ``goals`` what counts as good enough. All are
optional: what the stack's own code says is read from it, and everything else has a default
that the result names as an assumption.
"""

from __future__ import annotations

import math
from datetime import date
from itertools import pairwise
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from stackweight.load.services_schema import Bytes
from stackweight.load.targets_schema import Target
from stackweight.timeline.calendar import Clock, Cron, PlanError, clock_of, zone_of
from stackweight.units import UnitError, parse_ms

__all__ = [
    "MAX_DURATION_S",
    "MAX_POINTS",
    "BalancingDef",
    "BehaviorDef",
    "ClientsDef",
    "ColdCacheDef",
    "ConnectionsDef",
    "EventDef",
    "GoalsDef",
    "HealthDef",
    "HostsDef",
    "LoadProfileDef",
    "LockDef",
    "PaceDef",
    "PlanDef",
    "PointsUnit",
    "ProfileKind",
    "RuleDef",
    "RuntimeDef",
    "ScaleInDef",
    "ScaleStepDef",
    "ScalingDef",
    "ShapeDef",
    "WarmPoolDef",
]

MAX_POINTS: Final = 20_000
"""Most points of a custom profile: two weeks of one-minute figures."""
MAX_DURATION_S: Final = 31 * 86_400
"""Longest time simulated: a month."""


def _seconds(value: Any) -> Any:  # noqa: ANN401  # pydantic passes whatever the YAML holds
    """Read a duration: ``10m``, ``36h``, ``90s``; a plain number is seconds."""
    if isinstance(value, bool):
        msg = f"give a duration such as 10m or 36h, got {value!r}"
        raise ValueError(msg)
    if isinstance(value, int | float):
        if not math.isfinite(value) or value < 0:
            msg = f"a duration is zero or more, got {value!r}"
            raise ValueError(msg)
        return float(value)
    try:
        return parse_ms(value) / 1000
    except (UnitError, AttributeError) as exc:
        msg = f"give a duration such as 10m or 36h, got {value!r}"
        raise ValueError(msg) from exc


def _milliseconds(value: Any) -> Any:  # noqa: ANN401
    try:
        return parse_ms(value)
    except (UnitError, AttributeError) as exc:
        msg = f"give a duration such as 250ms, got {value!r}"
        raise ValueError(msg) from exc


def _share(value: Any) -> Any:  # noqa: ANN401
    """Read a share: ``1%`` or ``0.01``."""
    if isinstance(value, str) and value.strip().endswith("%"):
        try:
            return float(value.strip()[:-1]) / 100
        except ValueError:
            msg = f"give a share such as 1% or 0.01, got {value!r}"
            raise ValueError(msg) from None
    return value


def _start(value: Any) -> Any:  # noqa: ANN401
    """Take a start as YAML reads it: a date is an object there, and 18:00 a number (60 * 18)."""
    if isinstance(value, date):  # a datetime is one too
        return value.isoformat()
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
        return f"{value // 60:02d}:{value % 60:02d}"
    return value


type Start = Annotated[str, BeforeValidator(_start, json_schema_input_type=str)]
type Seconds = Annotated[float, BeforeValidator(_seconds, json_schema_input_type=float | str)]
type Millis = Annotated[float, BeforeValidator(_milliseconds, json_schema_input_type=float | str)]
type Share = Annotated[
    float, BeforeValidator(_share, json_schema_input_type=float | str), Field(ge=0, le=1)
]
type Level = Annotated[float, Field(ge=0, le=10_000, allow_inf_nan=False)]
type PointsUnit = Literal["multiplier", "requests_per_second", "requests_per_minute"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


type ProfileKind = Literal["steady", "day", "week", "spike", "ramp", "launch", "points"]


class ShapeDef(_Model):
    """How load changes over time, as a multiple of the average load the drivers give.

    Attributes:
        kind: ``steady``; ``day`` and ``week`` (they repeat); ``spike`` (up, hold, down);
            ``ramp`` (from one level to another, then stay); ``launch`` (a jump that fades);
            ``points`` (your own figures).
        duration: How long to simulate. A day, a week, or the length of the event by default.
        step: Length of a simulated step; chosen to fit when not given.
        peak: ``day`` and ``week``: the busiest moment, as a multiple of the average. The peak
            factor when not given, else 2.
        trough: The quietest moment, as a multiple of the average.
        peak_hour: The hour of the busiest moment, 0 to 24.
        hours: 24 hourly multipliers that average 1, instead of ``peak`` and ``trough``.
        days: ``week``: seven multipliers, Monday first, that average 1.
        begin: ``spike``, ``ramp`` and ``launch``: the level before.
        to: The level reached.
        at: When it starts.
        rise: How long it takes to get there.
        hold: ``spike``: how long it stays.
        fall: ``spike``: how long it takes to come back.
        half_life: ``launch``: how long until half of the jump is gone.
        on_day: ``spike``, ``ramp`` and ``launch``: multiply with the day's curve
            (``hours`` or the ``time_profile``), ``at`` counting from midnight.
        points: ``[time, figure]`` pairs in time order; straight lines join them.
        unit: What the points' figures are. Requests are the total of the requests that
            clients send, and replace the drivers' average.
        repeats: Whether the profile starts again when it ends, so the state it ends in is
            the one it starts from. Days and weeks do.
    """

    kind: ProfileKind = "steady"
    duration: Seconds | None = None
    step: Seconds | None = None
    peak: Level | None = None
    trough: Level = 0.3
    peak_hour: float = Field(default=20.0, ge=0, le=24)
    hours: list[Level] | None = None
    days: list[Level] | None = None
    begin: Level = 1.0
    to: Level | None = None
    at: Seconds = 1800.0
    rise: Seconds = 60.0
    hold: Seconds = 1800.0
    fall: Seconds = 300.0
    half_life: Seconds = 7200.0
    on_day: bool = False
    points: list[tuple[Seconds, Level | float]] | None = Field(default=None, max_length=MAX_POINTS)
    unit: PointsUnit = "multiplier"
    repeats: bool | None = None

    @model_validator(mode="after")
    def _fits(self) -> Self:
        for name, values, size in (("hours", self.hours, 24), ("days", self.days, 7)):
            if values is None:
                continue
            if len(values) != size:
                msg = f"{name} needs {size} values, got {len(values)}"
                raise ValueError(msg)
            mean = math.fsum(values) / size
            if abs(mean - 1) > 1e-6:
                msg = f"{name} must average 1, got {mean:.6g}"
                raise ValueError(msg)
        if self.days is not None and self.kind != "week":
            msg = "'days' is only used with kind 'week'"
            raise ValueError(msg)
        if self.kind in ("spike", "ramp", "launch") and self.to is None:
            msg = f"a {self.kind} needs 'to', the level it reaches (5 is five times the average)"
            raise ValueError(msg)
        if self.kind in ("day", "week") and self.hours is None:
            if self.trough >= 1:
                msg = "'trough' is below 1, the average"
                raise ValueError(msg)
            if self.peak is not None and self.peak <= 1:
                msg = "'peak' is above 1, the average"
                raise ValueError(msg)
        if (self.kind == "points") != (self.points is not None):
            msg = "'points' goes with kind 'points'"
            raise ValueError(msg)
        if self.points is not None:
            times = [t for t, _ in self.points]
            if len(times) < 2 or any(b <= a for a, b in pairwise(times)):
                msg = "'points' needs two or more points in time order"
                raise ValueError(msg)
            if any(v < 0 or not math.isfinite(v) for _, v in self.points):
                msg = "a point's figure is zero or more"
                raise ValueError(msg)
        if self.duration is not None and not 0 < self.duration <= MAX_DURATION_S:
            msg = "'duration' is up to 31 days"
            raise ValueError(msg)
        if self.step is not None and self.step < 0.1:
            msg = "'step' is at least 100ms"
            raise ValueError(msg)
        return self


class ColdCacheDef(_Model):
    """A cache that starts empty: after a deploy, a flush or a failover.

    While it is cold, relations with a ``miss_ratio`` miss every time and request steps marked
    ``on_miss`` always run; both return to their usual share as the cache fills.

    Attributes:
        at: When it is emptied.
        warms_in: How long until about 95% of the usual hits are back, on a quiet day. A database
            that can't keep up makes it longer; that is worked out.
        popularity: How unevenly the keys are asked for: the exponent of Zipf's law. 0 asks for
            all alike; web pages, products and profiles are near 0.8.
    """

    at: Seconds = 0.0
    warms_in: Seconds = 900.0
    popularity: float | None = Field(default=None, ge=0, le=3)


class EventDef(_Model):
    """Something that goes wrong for a while.

    Attributes:
        target: What it happens to. With ``zone`` it may be left out: every group with instances
            in that zone loses them.
        zone: The zone that is gone, as the code names it (``eu-west-1a``) or its last letter or
            number.
        at: When it starts.
        lasts: How long it lasts.
        capacity: The share of its capacity that is left (0.5 when one zone of two is gone). A
            group loses instances; a single instance works slower. At 0 nothing answers.
        slower: How many times longer it takes to answer.
        interrupt: The share of its spot instances that the provider takes away at that moment.
            The group starts others in their place.
        label: The name shown.
    """

    target: Target | None = None
    zone: str | None = Field(default=None, min_length=1, max_length=100)
    at: Seconds
    lasts: Seconds = 600.0
    capacity: Share = 1.0
    slower: float = Field(default=1.0, ge=0.01, le=100_000)
    interrupt: Share = 0.0
    label: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _somewhere(self) -> Self:
        if self.target is None and self.zone is None:
            msg = "an event needs a 'target' or a 'zone'"
            raise ValueError(msg)
        if self.zone is not None and self.capacity < 1:
            msg = "with 'zone' the instances in it are gone, so leave 'capacity' out"
            raise ValueError(msg)
        return self


class LoadProfileDef(ShapeDef):
    """The load over time of every action, with exceptions and events.

    Attributes:
        starts: The date or the day and time at which it starts: ``2026-11-27T06:00``,
            ``friday``, ``friday 06:00`` or ``06:00``. Days, weeks and scaling by the clock
            follow it. Monday at 00:00 when not given.
        timezone: The time zone of the profile's own times, such as ``Europe/Berlin``. UTC when
            not given.
        per_action: Actions with a shape of their own, such as a job that runs at night.
        cold_cache: A cache that starts empty at some point.
        events: Things that go wrong on the way.
    """

    starts: Start | None = None
    timezone: str | None = Field(default=None, max_length=64)
    per_action: dict[str, ShapeDef] = Field(default_factory=dict)
    cold_cache: ColdCacheDef | None = None
    events: list[EventDef] = Field(default_factory=list, max_length=50)

    @property
    def clock(self) -> Clock:
        """The date and time of its first second."""
        return clock_of(self.starts, self.timezone)

    @model_validator(mode="after")
    def _has_a_clock(self) -> Self:
        try:
            _ = self.clock
        except PlanError as exc:
            raise ValueError(str(exc)) from None
        return self


class ScaleStepDef(_Model):
    """One rule of step scaling: above this figure, add this much."""

    above: float = Field(ge=0)
    add: float | None = Field(default=None, gt=0)
    add_percent: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.add is None) == (self.add_percent is None):
            msg = "a step needs 'add' or 'add_percent'"
            raise ValueError(msg)
        return self


class ScaleInDef(_Model):
    """The scale-in rule of step scaling: under this figure, remove this many."""

    under: float = Field(ge=0)
    remove: float = Field(default=1, gt=0)


class RuleDef(_Model):
    """One more rule of a group. What it doesn't say is as in the group's first rule.

    Attributes:
        metric: What it follows, as in ``scaling``.
        target: The figure it keeps the metric at.
        steps: Step rules instead of a target.
        scale_in: When steps are given, the rule that removes instances.
        period: How often the metric is read.
        delay: How old the metric is when it is read.
        points_out: Readings above the target before instances are added.
        points_in: Readings under the target before instances are removed.
    """

    metric: ScalingMetric
    target: float | None = Field(default=None, gt=0)
    steps: list[ScaleStepDef] | None = Field(default=None, min_length=1, max_length=20)
    scale_in: ScaleInDef | None = None
    period: Seconds | None = None
    delay: Seconds | None = None
    points_out: int | None = Field(default=None, ge=1, le=1440)
    points_in: int | None = Field(default=None, ge=1, le=1440)

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.target is None) == (self.steps is None):
            msg = "a rule needs 'target' or 'steps'"
            raise ValueError(msg)
        return self


class PlanDef(_Model):
    """Bounds or a count that change by the clock.

    Attributes:
        cron: When it starts: minute, hour, day of the month, month, day of the week.
        at: When it starts, for one that happens once: ``2026-11-27T06:00``.
        timezone: The zone its times are in, such as ``Europe/Berlin``; UTC when not given.
        min: Fewest instances from then on.
        max: Most instances from then on.
        count: The count it sets at that moment.
        until: The same as ``cron`` for its end. Without an end it holds until the next one.
        lasts: How long it holds, instead of ``until``.
    """

    cron: str | None = Field(default=None, max_length=200)
    at: Start | None = None
    timezone: str = Field(default="UTC", max_length=64)
    min: float | None = Field(default=None, ge=0)
    max: float | None = Field(default=None, ge=0)
    count: float | None = Field(default=None, ge=0)
    until: str | None = Field(default=None, max_length=200)
    lasts: Seconds | None = None

    @model_validator(mode="after")
    def _makes_sense(self) -> Self:
        if (self.cron is None) == (self.at is None):
            msg = "a plan needs 'cron' or 'at'"
            raise ValueError(msg)
        if self.min is None and self.max is None and self.count is None:
            msg = "a plan needs 'min', 'max' or 'count'"
            raise ValueError(msg)
        if self.min is not None and self.max is not None and self.min > self.max:
            msg = "'min' is more than 'max'"
            raise ValueError(msg)
        if self.until is not None and self.lasts is not None:
            msg = "give 'until' or 'lasts', not both"
            raise ValueError(msg)
        try:
            zone_of(self.timezone)
            for line in (self.cron, self.until):
                if line is not None:
                    Cron.parse(line)
            if self.at is not None:
                clock_of(self.at, self.timezone)
        except PlanError as exc:
            raise ValueError(str(exc)) from None
        return self


class WarmPoolDef(_Model):
    """Instances kept ready beside the group, which join sooner than new ones.

    Attributes:
        size: How many.
        ready_after: Time until one of them serves.
        paid: The share of an instance's price that one costs while it waits: 1 when it runs,
            0 when it is stopped.
        reuse: Whether instances go back there when the group shrinks.
    """

    size: float = Field(ge=0, le=100_000)
    ready_after: Seconds
    paid: Share = 0.0
    reuse: bool = False


class PaceDef(_Model):
    """How fast a group may change in one direction, as in the ``behavior`` of an HPA.

    Attributes:
        instances: Most instances per ``every``.
        percent: The most in percent of those there per ``every``.
        every: The time both are for.
        choose: Which counts when both are given: the larger change (``most``), the smaller one
            (``least``), or none at all, never (``off``).
        window: Only the calmest count wanted in this time is followed.
        tolerance: Difference from the target that is ignored: ``5%``.
    """

    instances: float | None = Field(default=None, gt=0)
    percent: float | None = Field(default=None, gt=0)
    every: Seconds = 60.0
    choose: Literal["most", "least", "off"] = "most"
    window: Seconds | None = None
    tolerance: Share | None = None


class BehaviorDef(_Model):
    """How fast a group may grow and shrink.

    Attributes:
        out: How fast it adds instances.
        in_: How fast it removes them.
    """

    out: PaceDef | None = None
    in_: PaceDef | None = Field(default=None, alias="in")


type ScalingMetric = Literal[
    "cpu",
    "memory",
    "requests",
    "concurrency",
    "queue",
    "backlog",
    "queue_age",
    "waiting",
    "places",
    "connections",
    "response_time",
    "response_time_p95",
    "response_time_p99",
    "network_in",
    "network_out",
    "disk_io",
    "disk_bytes",
    "balancer_use",
    "use",
]
"""What a group can scale on; see :class:`ScalingDef` for the unit of each."""


class ScalingDef(_Model):
    """How a group changes its number of instances. Unset figures come from the stack's code.

    Attributes:
        min: Fewest instances.
        max: Most instances.
        metric: What it follows. In percent: ``cpu``, ``memory``, ``places`` (the requests an
            instance can take at once that are taken) and ``balancer_use`` (of what the balancer
            may send to an instance) and ``use`` (of the limit that is fullest, for services
            bought in units). Per instance: ``requests`` a second, ``concurrency``
            (requests at once), ``waiting`` (requests that wait for a place), ``queue``
            (messages waiting), ``backlog`` (those and the ones being worked on),
            ``connections`` (open to its database), ``network_in``, ``network_out`` and
            ``disk_bytes`` (bytes a second) and ``disk_io`` (reads and writes a second). Of the
            group: ``response_time``, ``response_time_p95`` and ``response_time_p99`` in
            milliseconds, and ``queue_age``, the seconds the oldest message has waited.
        target: The figure it keeps the metric at.
        steps: Step rules instead of a target.
        scale_in: When steps are given, the rule that removes instances.
        period: How often the metric is read.
        delay: How old the metric is when it is read.
        points_out: Readings above the target before instances are added.
        points_in: Readings under the target before instances are removed.
        cooldown_out: Wait after adding before adding again.
        cooldown_in: Wait after a change before removing.
        warm_up: How long a new instance is left out of the metric.
        rules: More rules of the same group, in place of those in the code. The group follows the
            one that asks for most and removes instances only when none needs them.
        schedule: Bounds or counts that change by the clock, in place of those in the code.
        warm_pool: Instances kept ready beside the group.
        behavior: How fast it may grow (``out``) and shrink (``in``).
        spot: The share of its instances that the provider may take away.
    """

    min: float | None = Field(default=None, ge=0)
    max: float | None = Field(default=None, gt=0)
    metric: ScalingMetric | None = None
    target: float | None = Field(default=None, gt=0)
    steps: list[ScaleStepDef] | None = Field(default=None, min_length=1, max_length=20)
    scale_in: ScaleInDef | None = None
    period: Seconds | None = None
    delay: Seconds | None = None
    points_out: int | None = Field(default=None, ge=1, le=1440)
    points_in: int | None = Field(default=None, ge=1, le=1440)
    cooldown_out: Seconds | None = None
    cooldown_in: Seconds | None = None
    warm_up: Seconds | None = None
    rules: list[RuleDef] | None = Field(default=None, max_length=20)
    schedule: list[PlanDef] | None = Field(default=None, max_length=200)
    warm_pool: WarmPoolDef | None = None
    behavior: BehaviorDef | None = None
    spot: Share | None = None

    @model_validator(mode="after")
    def _bounds(self) -> Self:
        if self.min is not None and self.max is not None and self.min > self.max:
            msg = "'min' is more than 'max'"
            raise ValueError(msg)
        if self.steps is not None and self.target is not None:
            msg = "give 'target' or 'steps', not both"
            raise ValueError(msg)
        return self


class ConnectionsDef(_Model):
    """The connection pool each instance keeps to a database or a cache.

    Attributes:
        to: What it connects to.
        per_instance: Most connections one instance opens.
    """

    to: Target
    per_instance: int = Field(ge=1, le=100_000)


class LockDef(_Model):
    """Rows or keys that many requests change, so they take turns.

    Nothing in the stack's code shows this, so it is an assumption you make: the share of
    the writes that meet on the busiest row, and how long each holds its lock.

    Attributes:
        share: Share of ``db_write`` operations that lock the busiest row.
        held: How long one of them holds the lock, the network round trips of its
            transaction included.
    """

    share: Share
    held: Millis


class HostsDef(_Model):
    """The machines that containers run on, when they can run out of room.

    Attributes:
        per_host: Instances (pods, tasks) that fit on one machine.
        count: Machines at the start.
        max: Most machines the node group or cluster autoscaler may reach.
        ready_after: Time a new machine takes to accept work.
        group: The node group, whose cost then follows the number of machines.
    """

    per_host: float = Field(gt=0)
    count: float = Field(gt=0)
    max: float | None = Field(default=None, gt=0)
    ready_after: Seconds | None = None
    group: Target | None = None


class BatchDef(_Model):
    """Messages that a worker takes from a queue at once and works on one after the other.

    Attributes:
        size: Most messages it takes.
        done: ``each``: a message is finished when its own work is; ``together``: when the whole
            batch is, as when a worker deletes all of them at the end.
    """

    size: int = Field(ge=1, le=10_000)
    done: Literal["each", "together"] = "each"

    @model_validator(mode="before")
    @classmethod
    def _only_a_size(cls, value: Any) -> Any:  # noqa: ANN401
        return {"size": value} if isinstance(value, int) else value


class HealthDef(_Model):
    """How a balancer notices that an instance works again or no longer. Unset: as in the code.

    Attributes:
        every: Time between two checks.
        fails_after: Failed checks in a row until an instance gets nothing more.
        joins_after: Good checks in a row until one gets requests.
        timeout: How long a check waits for its answer.
    """

    every: Seconds | None = Field(default=None, gt=0)
    fails_after: int | None = Field(default=None, ge=1, le=100)
    joins_after: int | None = Field(default=None, ge=1, le=100)
    timeout: Seconds | None = None


class BalancingDef(_Model):
    """How requests are handed out to the instances, for what the stack's code can't say.

    Attributes:
        algorithm: ``random``, ``round_robin``, ``least_requests``, ``two_choices`` (the better of
            two picked at random), ``two_draws`` (the same, but both may be the same one) or
            ``hash`` (by a key of the client).
        balancers: How many nodes hand out requests, each on its own.
        sticky: How long a client stays with its instance; 0 for every request on its own.
        clients: How many clients there are at once, for clients that stay. With few of them some
            instances get more work than others.
        slow_start: Time in which a new instance's share grows to that of the others.
        zones: Instances by zone, or their proportions.
        cross_zone: Whether the share of a zone goes to all instances or only to its own.
        weights: Shares of single instances by a name of your choice, against each other.
        health: Its health checks.
        drain: How long an instance that leaves keeps the requests it has.
    """

    algorithm: (
        Literal["random", "round_robin", "least_requests", "two_choices", "two_draws", "hash"]
        | None
    ) = None
    balancers: int | None = Field(default=None, ge=1, le=10_000)
    sticky: Seconds | None = None
    clients: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    slow_start: Seconds | None = None
    zones: dict[str, Annotated[float, Field(ge=0, allow_inf_nan=False)]] | None = Field(
        default=None, min_length=1, max_length=20
    )
    cross_zone: bool | None = None
    weights: dict[str, Annotated[float, Field(ge=0, allow_inf_nan=False)]] | None = Field(
        default=None, min_length=1, max_length=50
    )
    health: HealthDef | None = None
    drain: Seconds | None = None

    @model_validator(mode="after")
    def _some(self) -> Self:
        for name, given in (("zones", self.zones), ("weights", self.weights)):
            if given is not None and sum(given.values()) <= 0:
                msg = f"'{name}' needs a figure above 0"
                raise ValueError(msg)
        return self


class RuntimeDef(_Model):
    """How the resources a target matches do their work.

    Attributes:
        target: The resources.
        instances: How many instances each resource stands for, when its code does not say.
        vcpus: CPUs of one instance, when its machine type is not known; 0.5 is half of one.
        memory: Memory of one instance.
        concurrency: Requests one instance works on at once (worker processes times threads).
            Unlimited when not given.
        batch: Messages each of these takes from a queue at once, to work on them one after the
            other; one of them when ``concurrency`` is not given.
        variability: Spread of the time one piece of work takes: the standard deviation over
            the average. 0 is always the same, 1 is the default.
        order: ``shared``: work in progress shares the CPU (the default for CPU time);
            ``in_order``: first come, first served (the default for everything else).
        ready_after: Time from the launch of an instance to its first request.
        cold_start: Time the first request of a new environment waits, for functions and
            services that scale from zero.
        scaling: How the number of instances changes.
        hosts: The machines its instances run on, for containers.
        balancing: How requests are handed out to its instances.
        connections: Its connection pools.
        queue_limit: Requests that may wait at one instance before new ones are refused (a
            listen backlog). As many as can still be answered in time when not given.
        lock: The busiest row of a database.
        hot_key: Share of a table's traffic that goes to its busiest partition key.
        reuse_connections: Whether calls to other services keep their connections open for
            the next call. Without it each call uses a new port.
        unlimited_credits: For burstable sizes: keep bursting for a charge when the CPU
            credits run out, instead of slowing down to the baseline.
    """

    target: Target
    instances: float | None = Field(default=None, gt=0)
    vcpus: float | None = Field(default=None, gt=0, le=10_000)
    memory: Bytes | None = None
    concurrency: float | None = Field(default=None, gt=0, le=1_000_000)
    batch: BatchDef | None = None
    variability: float | None = Field(default=None, ge=0, le=20)
    order: Literal["shared", "in_order"] | None = None
    ready_after: Seconds | None = None
    cold_start: Millis | None = None
    scaling: ScalingDef | None = None
    hosts: HostsDef | None = None
    balancing: BalancingDef | None = None
    connections: list[ConnectionsDef] = Field(default_factory=list, max_length=20)
    queue_limit: float | None = Field(default=None, ge=0)
    lock: LockDef | None = None
    hot_key: Share | None = None
    reuse_connections: bool = True
    unlimited_credits: bool | None = None


class ClientsDef(_Model):
    """How the callers of the application behave.

    Attributes:
        timeout: How long they wait for an answer.
        retries: How many times they try again after a failure.
        backoff: Average wait before a retry.
        arrivals: Spread of the gaps between requests; 1 is random, 0 is a metronome.
        waits: Spread of the waits the definitions give for other services.
        abandoned_work: Whether the application still works on requests whose caller has
            gone. When it does, an overload does not end by itself: see the load model page.
    """

    timeout: Seconds | None = None
    retries: int = Field(default=0, ge=0, le=20)
    backoff: Seconds = 1.0
    arrivals: float | None = Field(default=None, ge=0, le=20)
    waits: float | None = Field(default=None, ge=0, le=20)
    abandoned_work: bool = False


class GoalsDef(_Model):
    """What the application promises; a moment that breaks one is reported.

    Attributes:
        p95: The response time 95% of the requests of every action stay within.
        errors: The largest share of requests that may fail.
        queue_age: The longest a message may wait in a queue.
    """

    p95: Millis | None = None
    errors: Share = 0.01
    queue_age: Seconds = 900.0
