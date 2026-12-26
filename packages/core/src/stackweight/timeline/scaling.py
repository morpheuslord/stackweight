"""How a group of instances changes its number, as data.

:mod:`stackweight.timeline.rules` reads it from a stack's code or a definition,
:mod:`stackweight.timeline.scaler` follows it through time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:  # the definition's schema reads times with the calendar, which knows plans
    from stackweight.timeline.schema import ScalingMetric

__all__ = [
    "EVERY_DAY",
    "NEVER",
    "Forecast",
    "Idle",
    "Jobs",
    "Limit",
    "Plan",
    "Scaling",
    "Select",
    "Step",
    "StepIn",
    "Unread",
    "WarmPool",
]

EVERY_DAY: Final = (0, 1, 2, 3, 4, 5, 6)
"""Monday is 0."""
NEVER: Final = 10**9
"""Readings that never come together: a rule with this many ``points_in`` never removes."""

type Select = Literal["most", "least", "off"]


@dataclass(frozen=True, slots=True)
class Step:
    """One step rule: at or above ``above``, add ``add`` instances or ``percent`` of them.

    With ``to`` it sets the count itself (AWS ``ExactCapacity``, Azure ``ExactCount``). A
    percentage changes the count by ``least`` at the least (AWS ``MinAdjustmentMagnitude``).
    """

    above: float
    add: float = 0.0
    percent: float = 0.0
    to: float | None = None
    least: float = 1.0


@dataclass(frozen=True, slots=True)
class StepIn:
    """The same for removing: under ``under``, remove instances, a share, or down to ``to``."""

    under: float
    remove: float = 0.0
    percent: float = 0.0
    to: float | None = None
    least: float = 1.0


@dataclass(frozen=True, slots=True)
class Limit:
    """The most instances one step may add or remove: a count, or a share of those there."""

    seconds: float
    count: float = 0.0
    share: float = 0.0


@dataclass(frozen=True, slots=True)
class Plan:
    """Bounds or a count that hold from one moment on, by the clock.

    Without ``until`` they hold until the next plan of the group starts (an AWS scheduled
    action); with it they hold for that long and the group's own bounds are back afterwards (an
    Azure profile, a KEDA cron trigger, a Google schedule). Of several that hold at once, one
    with a ``max`` is a profile that takes the place of the group's own bounds (Azure: one with a
    date before one that recurs). Those with only a ``min`` never lower the group's own, and the
    largest counts (KEDA, Google).

    Attributes:
        cron: When it starts: five fields, minute first, Sunday 0. Empty for ``once``.
        once: When it starts, for a plan that starts one time: ISO 8601.
        timezone: The zone its times are in, an IANA name.
        min: Fewest instances from then on.
        max: Most instances from then on.
        count: The count it sets at that moment.
        until: The same as ``cron`` for its end, or as ``once``.
        lasts: Its length in seconds, where the code gives that instead of an end.
        source: The resource it comes from.
        label: What the code calls it.
        rules: The rules that count while it holds, instead of the group's own; the first one
            carries the others in ``also``.
    """

    cron: str = ""
    once: str = ""
    timezone: str = "UTC"
    min: float | None = None
    max: float | None = None
    count: float | None = None
    until: str = ""
    lasts: float | None = None
    source: str | None = None
    label: str = ""
    rules: Scaling | None = None


@dataclass(frozen=True, slots=True)
class Idle:
    """Going to zero instances when there is nothing to do.

    Attributes:
        after: Seconds without work before the last instance goes.
        wakes_at: The metric above which the first instance starts.
        poll: Seconds between looks while there is none.
        holds: Requests that come while there is none wait for the first instance (the KEDA HTTP
            add-on, Knative, Container Apps). Without it they fail, as at a Service without
            pods. Messages wait in their queue in any case.
    """

    after: float
    wakes_at: float = 0.0
    poll: float = 30.0
    holds: bool = False


@dataclass(frozen=True, slots=True)
class WarmPool:
    """Instances prepared ahead, which join sooner than new ones.

    Attributes:
        size: How many are kept ready beside the running ones.
        ready_after: Seconds until one of them serves.
        paid: The share of an instance's price that one of them costs while it waits.
        reuse: Whether instances go back there when the group shrinks.
        prepared: The most instances that run and wait together; the pool then shrinks as the
            group grows, but never under ``size`` (AWS ``MaxGroupPreparedCapacity``, which is
            the group's maximum when the code gives none).
    """

    size: float
    ready_after: float
    paid: float = 0.0
    reuse: bool = False
    prepared: float | None = None


@dataclass(frozen=True, slots=True)
class Forecast:
    """Capacity that follows the load of the days before, started ahead of time.

    Attributes:
        ahead: Seconds before the load that the instances are started.
        beyond_max: The share by which the forecast may pass the group's maximum.
    """

    ahead: float
    beyond_max: float = 0.0


@dataclass(frozen=True, slots=True)
class Jobs:
    """A pod for so many messages, which ends when they are done (KEDA's ScaledJob).

    Attributes:
        strategy: What is taken off the count that the messages ask for: ``default`` the Jobs that
            run, ``accurate`` those that have not begun, ``custom`` figures of the code, and
            ``eager`` fills up to the maximum.
        deduction: For ``custom``: messages' worth of Jobs that are left out.
        share: For ``custom``: the share of the running Jobs that is taken off.
        each: Messages one Job takes.
    """

    strategy: Literal["default", "accurate", "custom", "eager"] = "default"
    deduction: float = 0.0
    share: float = 1.0
    each: float = 1.0

    def starts(self, wanted: float, running: float, pending: float, most: float) -> float:
        """Return how many Jobs one look starts.

        Args:
            wanted: Jobs that the messages ask for, no more than ``most``.
            running: Jobs that have not ended.
            pending: Those of them that have not begun.
            most: The most Jobs.
        """
        if self.strategy == "accurate":
            over = wanted + running - pending > most
            found = most - running if over else wanted - pending
        elif self.strategy == "custom":
            found = min(wanted - self.deduction - running * self.share, most)
        elif self.strategy == "eager":
            found = min(most - running - pending, wanted)
        else:
            found = wanted - running
        return max(found, 0.0)


@dataclass(frozen=True, slots=True)
class Unread:
    """A part of the scaling that the code has and the simulation can't follow."""

    what: str
    why: str
    source: str | None = None


@dataclass(frozen=True, slots=True)
class Scaling:
    """How a group changes its number of instances.

    Attributes:
        name: The platform's name for it, shown in results.
        min: Fewest instances.
        max: Most instances.
        metric: What it follows; the units are those of
            :class:`~stackweight.timeline.schema.ScalingDef`.
        target: The figure it keeps the metric at; None with step rules.
        steps: Step rules, lowest first.
        under: Scale in when the metric is under this, with step rules.
        remove: Instances removed at a time, with step rules.
        period: Seconds between readings of the metric; each reading is their average.
        delay: Seconds before a reading can be used.
        points_out: Readings above the target before instances are added.
        points_in: Readings under the target before instances are removed.
        cooldown_out: Seconds after adding before adding again.
        cooldown_in: Seconds after a change before removing.
        warm_up: Seconds a new instance is left out of the metric.
        tolerance: Relative difference from the target that is ignored.
        window_in: Scale in only to the highest count wanted in this many seconds.
        scale_in_ratio: The metric must be under this share of the target to scale in.
        burst_out: Most instances added per period: a count, and a share of those asked for.
        facts: Ids of the facts it rests on.
        source: The resource the rule comes from.
        measures: What the code calls the metric, when it is not one of ours by name.
        also: Further rules of the same group. Each may ask for a count of its own.
        combine: ``most``: the group follows the rule that asks for most, and removes instances
            only when no rule needs them (AWS, the HPA, Azure's rules to add); ``first``: only
            this rule counts.
        plans: Bounds or counts that change by the clock.
        crowded: Where the CPUs are fuller than the first figure, a reading asks for at most this
            share more than the instances it is about (Google Cloud).
        out_limits: What may be added in a time, instead of ``burst_out``.
        in_limits: What may be removed in a time.
        out_select: Which of ``out_limits`` counts.
        in_select: Which of ``in_limits`` counts.
        window_out: Scale out only to the lowest count wanted in this many seconds.
        tolerance_in: Difference ignored when removing, where it is not ``tolerance``.
        idle: How it goes to zero, where it can.
        warm_pool: Instances kept started or stopped to join sooner.
        forecast: Capacity started ahead of the load it expects.
        spot: The share of its instances that the provider may take away.
        unread: Parts of its scaling that could not be used, each with the reason.
        in_steps: Step rules for removing, instead of ``under`` and ``remove``.
        whole_group: The target and the steps are for the group's total and not per instance
            (the length of a queue in an alarm, the HPA's ``Value`` of an external metric).
        alone: Its removals don't wait for the other rules to agree. An AWS step or simple policy
            acts when its own alarm goes off; target tracking, Azure and the HPA wait.
        settles: Seconds after a new instance starts to serve until its CPU counts (the HPA
            leaves it out until one whole metrics window lies after a pod became ready).
        rated: For ``balancer_use``: the requests a second an instance may get from the balancer.
            0 when the balancer goes by the use of the CPU; ``target`` is then a share of
            ``rated_cpu``.
        rated_cpu: For ``balancer_use`` by CPU: the CPU use the balancer calls full, in percent.
        least_out: Instances added at the least, as a share of those there.
        last_counts: While ``cooldown_out`` lasts, what was added counts as part of what it asks for
            next, so only a larger change follows (Application Auto Scaling).
        one_at_a_time: The service takes no change while the last one is under way.
        cooldown_all: Adding also has to wait ``cooldown_out`` after a removal (Azure).
        simple: A simple policy of an Auto Scaling group: it changes the count that is asked for,
            and its cooldown starts once what it added serves.
        in_service: The warm-up begins when an instance is in service and not at its launch: at
            AWS once it runs and is registered, before a balancer has checked it.
        average_out: Seconds whose readings are averaged before they are held against the figure
            at which it adds; 0 for each reading by itself (Azure looks at the last minutes of
            its window at every run).
        average_in: The same for removing.
        steady: It removes only as many as leaves the others under the figure at which they
            would be added again (Azure calls that flapping).
        at_once: All of ``max`` is there at any moment, and what is used of it, never less than
            ``min``, is what is paid for (Cosmos DB autoscale).
        peak_hour: Each hour costs what the most of it that ran within that hour cost.
        window: Seconds that each reading is the average of, where that is longer than ``period``
            (Knative looks every 2 seconds at the average of the last 60).
        panic: The rule only counts once it asks for this many times the instances there are, and
            then for ``panic_for`` seconds, in which nothing is removed (Knative's panic mode).
        panic_for: See ``panic``.
        one_by_one: A new instance only starts when the one before it serves (a StatefulSet).
        jobs: The group's instances are Jobs, each started for messages and gone with them.
    """

    name: str
    min: float
    max: float
    metric: ScalingMetric = "cpu"
    target: float | None = None
    steps: tuple[Step, ...] = ()
    under: float = 0.0
    remove: float = 1.0
    period: float = 60.0
    delay: float = 0.0
    points_out: int = 1
    points_in: int = 1
    cooldown_out: float = 0.0
    cooldown_in: float = 0.0
    warm_up: float = 0.0
    tolerance: float = 0.0
    window_in: float = 0.0
    scale_in_ratio: float = 1.0
    burst_out: tuple[float, float] | None = None
    crowded: tuple[float, float] | None = None
    facts: tuple[str, ...] = ()
    source: str | None = None
    measures: str = ""
    also: tuple[Scaling, ...] = ()
    combine: Literal["most", "first"] = "most"
    plans: tuple[Plan, ...] = ()
    out_limits: tuple[Limit, ...] = ()
    in_limits: tuple[Limit, ...] = ()
    out_select: Select = "most"
    in_select: Select = "most"
    window_out: float = 0.0
    tolerance_in: float | None = None
    idle: Idle | None = None
    warm_pool: WarmPool | None = None
    forecast: Forecast | None = None
    spot: float = 0.0
    unread: tuple[Unread, ...] = ()
    in_steps: tuple[StepIn, ...] = ()
    whole_group: bool = False
    alone: bool = False
    settles: float = 0.0
    rated: float = 0.0
    rated_cpu: float = 100.0
    cooldown_all: bool = False
    last_counts: bool = False
    one_at_a_time: bool = False
    simple: bool = False
    in_service: bool = False
    average_out: float = 0.0
    average_in: float = 0.0
    steady: bool = False
    least_out: float = 0.0
    peak_hour: bool = False
    at_once: bool = False

    @property
    def aim(self) -> float | None:
        """The figure a forecast plans its instances for: the target, or where the steps begin."""
        if self.target is not None or not self.steps:
            return self.target
        return self.steps[0].above if self.steps[0].above < float("inf") else None

    window: float = 0.0
    panic: float = 0.0
    panic_for: float = 0.0
    one_by_one: bool = False
    jobs: Jobs | None = None

    @property
    def acts(self) -> bool:
        """Whether the group follows a figure of the load, and doesn't only have bounds."""
        return any(r.target is not None or r.steps for r in self.rules)

    @property
    def looks_again(self) -> bool:
        """Whether it works the count out anew at every look, as a control loop does.

        It then goes by the figures of single instances, and takes back what is still starting.
        An alarm waits until that has come.
        """
        return bool(self.window_in or self.in_limits or self.out_limits or self.tolerance)

    @property
    def moves(self) -> bool:
        """Whether its count may change at all: by load, by the clock, or by losing instances."""
        return self.acts or bool(self.plans or self.idle or self.warm_pool or self.spot)

    @property
    def rules(self) -> tuple[Scaling, ...]:
        """This rule and the others of the group."""
        return (self, *self.also)
