"""What decides how many instances there are, written from each platform's documentation.

- :class:`PodAutoscaler`: the HorizontalPodAutoscaler controller of Kubernetes 1.34, line by line
  from ``pkg/controller/podautoscaler`` (``GetResourceReplicas``, ``groupPods``,
  ``GetExternalPerPodMetricReplicas``, ``stabilizeRecommendationWithBehaviors``,
  ``convertDesiredReplicasWithBehaviorRate``).
- :class:`Keda`: what a KEDA ScaledObject adds to it: a queue or cron trigger, going to zero.
- :class:`NodeAutoscaler`: the cluster autoscaler: a look every 10 s, a node without need goes
  after 10 minutes.
- :class:`AwsGroup`: CloudWatch alarms and what an Auto Scaling group or an ECS service does with
  them: target tracking, step and simple policies, scheduled actions, warm pools, forecasts.
- :class:`AzureAutoscale`: the autoscale engine with its profiles and rules.
- :class:`GoogleGroup`: the autoscaler of a managed instance group with its schedules.

Nothing here comes from Stackweight's own model.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from support.fleet import Fleet, Machine

__all__ = [
    "AwsGroup",
    "AzureAutoscale",
    "AzureProfile",
    "AzureRule",
    "Behaviour",
    "GoogleGroup",
    "Keda",
    "NodeAutoscaler",
    "PodAutoscaler",
    "PodMetric",
    "Simple",
    "Steps",
    "Tracking",
    "Window",
]

MINUTE: Final = 60.0
CLOUDWATCH_DELAY: Final = 120.0
"""AWS measured 363 s from a jump in load to the scale-out of an ECS service at one-minute metrics
(what's new, June 2026): three one-minute points, the minute in progress, and this."""
AZURE_DELAY: Final = 60.0
"""Azure Monitor has a platform metric within a minute or so; the newest sample is that old."""


@dataclass(frozen=True)
class Window:
    """A time in which other bounds hold; ``begins`` and ``ends`` in seconds of the run."""

    begins: float
    ends: float = math.inf
    least: int | None = None
    most: int | None = None
    count: int | None = None

    def holds(self, now: float) -> bool:
        return self.begins <= now < self.ends


class _Meter:
    """Reads what a fleet did since the last reading, averaged over the instances it counts."""

    def __init__(self, fleet: Fleet, metric: str, bytes_each: float = 0.0) -> None:
        self.fleet, self.metric, self.bytes_each = fleet, metric, bytes_each
        self.before: dict[int, float] = {}
        self.since = fleet.world.now
        self.taken: dict[int, int] = {}

    def read(self, counts: Callable[[Machine], bool]) -> tuple[float, int]:
        """Return the average over the instances counted, and how many those are."""
        now, passed = self.fleet.world.now, self.fleet.world.now - self.since
        used, there = 0.0, 0
        for m in self.fleet.machines:
            if m.state == "gone":
                continue
            spent, taken = m.cpu.spent_now(), m.taken
            more, asked = spent - self.before.get(id(m), 0.0), taken - self.taken.get(id(m), 0)
            self.before[id(m)], self.taken[id(m)] = spent, taken
            if not counts(m):
                continue
            there += 1
            if self.metric == "cpu":
                used += 100 * more / (passed * self.fleet.cores)
            elif self.metric == "requests":  # a minute, as ALBRequestCountPerTarget
                used += asked * MINUTE / passed
            elif self.metric == "network":  # bytes a minute
                used += asked * self.bytes_each * MINUTE / passed
            elif self.metric == "memory":
                used += m.held
        self.since = now
        return (used / there if there else 0.0), there


# -- AWS -----------------------------------------------------------------------------------------


@dataclass
class Tracking:
    """Target tracking: three one-minute points over the target to add, fifteen under 90% of it."""

    metric: str
    target: float
    points_out: int = 3
    points_in: int = 15


@dataclass
class Steps:
    """Step scaling with its two alarms; ``steps`` are ``(from this metric, add)``."""

    metric: str
    steps: tuple[tuple[float, float], ...]
    under: float
    remove: int = 1
    points_out: int = 2
    points_in: int = 5
    percent: bool = False


@dataclass
class Simple:
    """Simple scaling: one alarm, one change, then a wait until the change has settled."""

    metric: str
    above: float
    add: int
    under: float
    remove: int = 1
    points_out: int = 2
    points_in: int = 5
    cooldown: float = 300.0


@dataclass
class AwsGroup:
    """An Auto Scaling group, or an ECS service with ``warm_up`` 0 and cooldowns.

    AWS says that target tracking removes instances gradually and gives no rule. ``one_by_one``
    plays the slowest reading (one a minute), otherwise the quickest (at once to what is needed);
    the truth is between the two, so both are played. Neither goes under what the load that was
    measured needs, because AWS does not scale in where that would cause a swing.

    ``cooldown_out`` is that of Application Auto Scaling: what the last action added counts as on
    its way for so long, as instances in their warm-up do for an Auto Scaling group.
    """

    fleet: Fleet
    least: int
    most: int
    rules: tuple[Tracking | Steps | Simple, ...]
    warm_up: float = 0.0
    cooldown_out: float = 0.0
    cooldown_in: float = 0.0
    windows: tuple[Window, ...] = ()
    warm: tuple[int, float] | None = None
    forecast: Callable[[float], int] | None = None
    one_by_one: bool = False
    bytes_each: float = 0.0
    values: list[list[tuple[float, int]]] = field(default_factory=list)
    """What each rule's alarms have seen: the average, and over how many instances."""
    acted: float = -1e9
    served: float = -1e9
    """When what was added last begins to serve."""
    added: list[tuple[float, int]] = field(default_factory=list)
    ready: int = 0

    def begin(self) -> None:
        """Start the alarms and the schedule."""
        self.meters = [_Meter(self.fleet, r.metric, self.bytes_each) for r in self.rules]
        self.values = [[] for _ in self.rules]
        self.ready = self.warm[0] if self.warm else 0
        world = self.fleet.world
        phase = world.now + world.random.random() * MINUTE
        world.at(phase, self._read)
        for window in self.windows:
            world.at(window.begins, lambda w=window: self._plan(w))
        if self.forecast is not None:
            world.at(0.0, self._ahead)

    def _plan(self, window: Window) -> None:
        self.least = window.least if window.least is not None else self.least
        self.most = window.most if window.most is not None else self.most
        wanted = window.count if window.count is not None else self.fleet.desired
        self.set(max(self.least, min(self.most, wanted)))

    def _ahead(self) -> None:
        assert self.forecast is not None
        wanted = self.forecast(self.fleet.world.now)
        if wanted > self.fleet.desired:
            self.set(min(self.most, wanted))
        self.fleet.world.at(self.fleet.world.now + MINUTE, self._ahead)

    def set(self, wanted: int) -> None:
        """Set the desired capacity."""
        more = wanted - self.fleet.desired
        if more > 0:
            self.added.append((self.fleet.world.now, more))
            quick = min(more, self.ready)
            if quick and self.warm:
                self.fleet.launch(quick, self.warm[1])
                self.ready -= quick
                self.fleet.world.at(self.fleet.world.now + self.fleet.ready_after, self._refill)
            self.fleet.launch(more - quick)
            self.served = self.fleet.world.now + self.fleet.ready_after
        elif more < 0:
            self.fleet.remove(-more)
        if more:
            self.acted = self.fleet.world.now

    def _refill(self) -> None:
        assert self.warm is not None
        self.ready = self.warm[0]

    def _warming(self, m: Machine) -> bool:
        """Whether an instance is starting, or in its warm-up after that.

        The warm-up begins when the instance is in service, and it is "when it is fully configured
        and passes the Amazon EC2 health checks", before the balancer has checked it
        (https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-lifecycle.html).
        """
        if m.runs is None:
            return m.state in ("pending", "starting")
        there = m.state in ("starting", "serving")
        return there and self.fleet.world.now - m.runs < self.warm_up

    def _read(self) -> None:
        world = self.fleet.world
        for meter, values in zip(self.meters, self.values, strict=True):
            value, there = meter.read(lambda m: m.state == "serving" and not self._warming(m))
            if there:
                world.at(world.now + CLOUDWATCH_DELAY,
                         lambda v=values, x=(value, there): v.append(x))  # fmt: skip
        world.at(world.now + CLOUDWATCH_DELAY + 0.001, self._decide)
        world.at(world.now + MINUTE, self._read)

    def _decide(self) -> None:
        now, there = self.fleet.world.now, self.fleet.desired
        warming = sum(self._warming(m) for m in self.fleet.machines if not m.dead)
        if self.cooldown_out:
            warming = sum(n for t, n in self.added if now - t < self.cooldown_out)
        settled = there - warming
        outs: list[int] = []
        ins: list[int | None] = []
        for rule, values in zip(self.rules, self.values, strict=True):
            out = less = None
            last = [v for v, _ in values[-rule.points_out :]]
            late = [v for v, _ in values[-rule.points_in :]]
            value, over = values[-1] if values else (0.0, 0)
            high = len(last) == rule.points_out
            low = len(late) == rule.points_in
            if isinstance(rule, Tracking):
                if high and min(last) > rule.target:
                    out = math.ceil(settled * value / rule.target - 1e-9)
                if low and max(late) < 0.9 * rule.target and warming == 0:
                    less = max(math.ceil(over * value / rule.target - 1e-9), 1)
                    if self.one_by_one:
                        less = max(less, there - 1)
            elif isinstance(rule, Steps):
                if high and min(last) >= rule.steps[0][0]:
                    add = max((s for s in rule.steps if value >= s[0]), default=(0, 0))[1]
                    grown = math.ceil(settled * add / 100) if rule.percent else add
                    out = settled + int(grown)
                if low and max(late) <= rule.under and warming == 0:
                    less = there - rule.remove
            # Its cooldown starts when the scaling activity is over: what was added runs then.
            elif now - max(self.acted, self.served) >= rule.cooldown:
                if high and min(last) > rule.above:
                    out = there + rule.add
                elif low and max(late) < rule.under:
                    less = there - rule.remove
            if out is not None:
                outs.append(out)
            ins.append(less)
        if outs and max(outs) > there:
            self.set(max(there, min(self.most, max(outs))))
            return
        # Tracking policies remove when all of them would; "if the step scaling policy initiates a
        # scale in activity before the target tracking policy is ready to scale in, the scale in
        # activity will not be blocked" (as-scaling-target-tracking.html, considerations).
        tracks = [n for r, n in zip(self.rules, ins, strict=True) if isinstance(r, Tracking)]
        lower = [n for r, n in zip(self.rules, ins, strict=True)
                 if n is not None and not isinstance(r, Tracking)]  # fmt: skip
        if tracks and None not in tracks:
            lower += [n for n in tracks if n is not None]
        if lower and not outs and now - self.acted >= self.cooldown_in:
            floor = max(self.least, self.forecast(now) if self.forecast else 0)
            self.set(min(there, max(floor, *lower)))


# -- Azure ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AzureRule:
    """One rule: the average of ``window`` seconds against a threshold."""

    metric: str
    over: bool
    threshold: float
    change: int
    window: float = 300.0
    cooldown: float = 300.0


@dataclass(frozen=True)
class AzureProfile:
    """Bounds and rules that hold in their windows; the default one has none."""

    least: int
    most: int
    default: int
    rules: tuple[AzureRule, ...]
    windows: tuple[tuple[float, float], ...] = ()


@dataclass
class AzureAutoscale:
    """The engine: every minute, out when any rule says so, in when all do and it can't flap."""

    fleet: Fleet
    profiles: tuple[AzureProfile, ...]
    """The default profile last."""
    samples: dict[str, list[float]] = field(default_factory=dict)
    acted: float = -1e9

    def begin(self) -> None:
        """Start sampling and the job."""
        names = {r.metric for p in self.profiles for r in p.rules}
        self.meters = {name: _Meter(self.fleet, name) for name in names}
        self.samples = {name: [] for name in names}
        world = self.fleet.world
        world.at(world.now + world.random.random() * MINUTE, self._sample)
        world.at(world.now + world.random.random() * MINUTE, self._run)

    def _sample(self) -> None:
        world = self.fleet.world
        for name, meter in self.meters.items():
            value, _ = meter.read(lambda m: m.state == "serving")
            world.at(world.now + AZURE_DELAY,
                     lambda n=name, v=value: self.samples[n].append(v))  # fmt: skip
        world.at(world.now + MINUTE, self._sample)

    def _profile(self) -> AzureProfile:
        now = self.fleet.world.now
        for profile in self.profiles:
            if not profile.windows or any(a <= now < b for a, b in profile.windows):
                return profile
        return self.profiles[-1]

    def _value(self, rule: AzureRule) -> float | None:
        kept = self.samples[rule.metric][-round(rule.window / MINUTE) :]
        return sum(kept) / len(kept) if len(kept) == round(rule.window / MINUTE) else None

    def _run(self) -> None:
        world, there = self.fleet.world, self.fleet.desired
        world.at(world.now + MINUTE, self._run)
        profile = self._profile()
        bounded = max(profile.least, min(profile.most, there))
        if bounded != there:  # not a metric's action, so no cooldown holds it back
            self._set(bounded, acted=False)
            return
        idle = world.now - self.acted
        outs = [
            r.change
            for r in profile.rules
            if r.over and idle >= r.cooldown and (self._value(r) or 0.0) > r.threshold
        ]
        if outs:
            self._set(min(profile.most, there + max(outs)))
            return
        ins = [r for r in profile.rules if not r.over]
        values = [self._value(r) for r in ins]
        if not ins or any(v is None or v >= r.threshold or idle < r.cooldown
                          for v, r in zip(values, ins, strict=True)):  # fmt: skip
            return
        wanted = max(profile.least, there - min(r.change for r in ins))
        while wanted < there and any(
            (self._value(r) or 0.0) * there / wanted > r.threshold for r in profile.rules if r.over
        ):
            wanted += 1
        self._set(wanted)

    def _set(self, wanted: int, *, acted: bool = True) -> None:
        more = wanted - self.fleet.desired
        if more > 0:
            self.fleet.launch(more)
        elif more < 0:
            self.fleet.remove(-more)
        if more and acted:
            self.acted = self.fleet.world.now


# -- Google --------------------------------------------------------------------------------------


@dataclass
class GoogleGroup:
    """A managed instance group's autoscaler.

    It keeps enough instances for the peak of the last ten minutes, leaves instances out of the sum
    while they initialize, adds at most half as many again when the CPUs are close to full, and
    never has fewer than an active schedule asks for.
    """

    fleet: Fleet
    least: int
    most: int
    target: float | None
    """Share of the CPU, or of the balancer's rate per instance with ``rate_each``."""
    initializes: float = 60.0
    rate_each: float = 0.0
    windows: tuple[Window, ...] = ()
    stabilizes: float = 600.0
    wishes: list[tuple[float, int]] = field(default_factory=list)

    def begin(self) -> None:
        """Start looking."""
        self.meter = _Meter(self.fleet, "requests" if self.rate_each else "cpu")
        world = self.fleet.world
        world.at(world.now + world.random.random() * MINUTE, self._look)

    def _look(self) -> None:
        world = self.fleet.world
        world.at(world.now + MINUTE, self._look)
        value, there = self.meter.read(
            lambda m: m.state == "serving" and world.now - m.launched >= self.initializes
        )
        wanted = self.least
        if self.target is not None and there:
            full = 100 * self.target if not self.rate_each else 60 * self.target * self.rate_each
            wanted = math.ceil(there * value / full - 1e-9)
            if not self.rate_each and value > 95:
                wanted = min(wanted, math.ceil(1.5 * there))
        world.at(world.now + MINUTE, lambda: self._set(wanted))

    def _set(self, wanted: int) -> None:
        now, there = self.fleet.world.now, self.fleet.desired
        self.wishes = [w for w in self.wishes if w[0] > now - self.stabilizes] + [(now, wanted)]
        least = max([self.least, *(w.least or 0 for w in self.windows if w.holds(now))])
        peak = max(n for _, n in self.wishes)
        # What starts already counts: the sum above left it out.
        goal = max(least, min(self.most, wanted if wanted > there else min(peak, there)))
        if goal > there:
            self.fleet.launch(goal - there)
        elif goal < there and now >= self.stabilizes:
            self.fleet.remove(there - goal)


# -- Kubernetes ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class PodMetric:
    """One metric of a HorizontalPodAutoscaler.

    Attributes:
        name: ``cpu``, ``memory``, ``requests`` (a pod's, per second) or ``queue``.
        target: Percent of the request for ``cpu`` and ``memory``, else an average per pod.
        request: What a pod asks for: CPUs, or MiB.
        outside: For ``queue``: the whole value, whatever pods there are.
    """

    name: str
    target: float
    request: float = 0.0
    outside: Callable[[], float] | None = None


@dataclass(frozen=True)
class Behaviour:
    """One direction: ``policies`` are ``(Pods or Percent, value, seconds)``."""

    policies: tuple[tuple[str, float, float], ...]
    window: float = 0.0
    select: str = "Max"


UP: Final = Behaviour((("Percent", 100, 15), ("Pods", 4, 15)))
DOWN: Final = Behaviour((("Percent", 100, 15),), 300.0)


@dataclass
class PodAutoscaler:
    """The HPA controller, and the metrics server it asks.

    ``kubelet`` is the time after which the kubelet works a pod's CPU out anew, at least and at
    most. It is 10 s and up to as much again by chance (Kubernetes 1.34:
    ``defaultHousekeepingInterval`` in ``pkg/kubelet/cadvisor/cadvisor_linux.go`` and ``jitter`` in
    cAdvisor's ``manager/container.go``). None makes the figures those of the scrape.
    """

    fleet: Fleet
    least: int
    most: int
    metrics: tuple[PodMetric, ...]
    up: Behaviour = UP
    down: Behaviour = DOWN
    tolerance: float = 0.1
    initializes: float = 300.0
    paused: bool = False
    """KEDA has the workload at zero; the controller does nothing then."""
    kubelet: tuple[float, float] | None = (10.0, 20.0)
    readings: dict[int, tuple[float, float, dict[str, float]]] = field(default_factory=dict)
    past: list[tuple[float, int]] = field(default_factory=list)
    changes: list[tuple[float, int]] = field(default_factory=list)

    def begin(self) -> None:
        """Start the metrics server's scrapes and the controller's loop, each every 15 s."""
        world = self.fleet.world
        self.spent: dict[int, tuple[float, float]] = {}
        self.worked_out: dict[int, tuple[float, float, float]] = {}
        self.asked: dict[int, tuple[float, int]] = {}
        self.each_second: dict[int, float] = {}
        world.at(world.now + world.random.random() * 15, self._scrape)
        world.at(world.now + world.random.random() * 15, self._sync)

    def _scrape(self) -> None:
        now = self.fleet.world.now
        for m in self.fleet.machines:
            if m.state == "gone" or (m.runs is None and m.state != "serving"):
                self.readings.pop(id(m), None)
                continue
            if self.kubelet is not None and id(m) not in self.worked_out:
                self._work_out(m)
            asked, held = self.asked.get(id(m), (now, 0)), self.worked_out.get(id(m))
            if now > asked[0]:  # what the pods count themselves is as new as the scrape
                self.each_second[id(m)] = (m.taken - asked[1]) / (now - asked[0])
            self.asked[id(m)] = (now, m.taken)
            at, spent, memory = held or (now, m.cpu.spent_now(), m.held)
            if (last := self.spent.get(id(m))) is not None and at > last[0]:
                self.readings[id(m)] = (at, at - last[0], {
                    "cpu": (spent - last[1]) / (at - last[0]), "memory": memory})  # fmt: skip
            self.spent[id(m)] = (at, spent)
            if id(m) in self.readings:
                self.readings[id(m)][2]["requests"] = self.each_second.get(id(m), 0.0)
        self.fleet.world.at(now + 15, self._scrape)

    def _work_out(self, m: Machine) -> None:
        """Note a pod's CPU time and memory as the kubelet does, now and again and again."""
        if self.kubelet is None or m.state == "gone":
            return
        world = self.fleet.world
        self.worked_out[id(m)] = (world.now, m.cpu.spent_now(), m.held)
        world.at(world.now + world.random.uniform(*self.kubelet), lambda: self._work_out(m))

    def _wish(self, metric: PodMetric, current: int) -> int | None:
        if metric.outside is not None:
            ratio = metric.outside() / (metric.target * current)
            if abs(1 - ratio) <= self.tolerance:
                return current
            return math.ceil(metric.outside() / metric.target - 1e-9)
        full = metric.target / 100 * metric.request if metric.request else metric.target
        values: list[float] = []
        unready = missing = 0
        for m in self.fleet.machines:
            if m.state in ("gone", "leaving") or m.dead:
                continue
            read = self.readings.get(id(m))
            if m.state == "pending" or (m.state == "starting" and m.runs is None):
                unready += 1
            elif read is None:
                missing += 1
            elif metric.name == "cpu" and (m.state == "starting" or self._too_new(m, read)):
                unready += 1
            else:
                values.append(read[2][metric.name])
        if not values:
            return None
        ratio = sum(values) / len(values) / full
        if not (unready and ratio > 1) and not missing:
            return current if abs(1 - ratio) <= self.tolerance else self._up(ratio * len(values))
        if missing:
            most = max(1.0, metric.target / 100) * metric.request if metric.request else full
            values += [most if ratio < 1 else 0.0] * missing
        if ratio > 1:
            values += [0.0] * unready
        new = sum(values) / len(values) / full
        if abs(1 - new) <= self.tolerance or (ratio < 1) != (new < 1):
            return current
        count = self._up(new * len(values))
        return current if (count > current) != (new > 1) and count != current else count

    def _too_new(self, m: Machine, read: tuple[float, float, dict[str, float]]) -> bool:
        """Whether a young pod's reading began before it was ready."""
        now = self.fleet.world.now
        return now - m.launched < self.initializes and read[0] < (m.joined or now) + read[1]

    @staticmethod
    def _up(value: float) -> int:
        return math.ceil(value - 1e-9)

    def _changed(self, seconds: float) -> int:
        now = self.fleet.world.now
        return sum(n for t, n in self.changes if t > now - seconds)

    def _sync(self) -> None:
        world = self.fleet.world
        world.at(world.now + 15, self._sync)
        current = self.fleet.desired
        if self.paused or current == 0:
            return
        wishes = [self._wish(m, current) for m in self.metrics]
        known = [w for w in wishes if w is not None]
        if not known or (None in wishes and max(known) < current):
            return
        wanted = max(known)
        now = world.now
        ups = [n for t, n in self.past if t > now - self.up.window]
        downs = [n for t, n in self.past if t > now - self.down.window]
        low, high = min([wanted, *ups]), max([wanted, *downs])
        self.past = [p for p in self.past
                     if p[0] > now - max(self.up.window, self.down.window)]  # fmt: skip
        self.past.append((now, wanted))
        steady = min(max(current, low), high)
        self._set(self._limited(current, steady))

    def _limited(self, current: int, wanted: int) -> int:
        up = wanted > current
        way = self.up if up else self.down
        if way.select == "Disabled":
            return current
        if up:
            limits = [
                (current - self._changed(s)) + value if kind == "Pods"
                else self._up((current - self._changed(s)) * (1 + value / 100))
                for kind, value, s in way.policies
            ]  # fmt: skip
            limit = max(limits) if way.select == "Max" else min(limits)
            return int(min(wanted, max(limit, current), max(self.most, current)))
        limits = [
            (current - self._changed(s)) - value if kind == "Pods"
            else int((current - self._changed(s)) * (1 - value / 100))
            for kind, value, s in way.policies
        ]  # fmt: skip
        limit = min(limits) if way.select == "Max" else max(limits)
        return int(max(wanted, min(limit, current), min(self.least, current)))

    def _set(self, wanted: int) -> None:
        wanted = max(self.least, min(self.most, wanted))
        more = wanted - self.fleet.desired
        if more:
            self.changes.append((self.fleet.world.now, more))
        if more > 0:
            self.fleet.launch(more)
        elif more < 0:
            self.fleet.remove(-more)


@dataclass
class Keda:
    """A ScaledObject: the HPA it makes, and its own loop from and to zero.

    ``active`` says whether a trigger is. With ``least`` 0 the operator starts the first pod when it
    looks and finds one, and takes the last away ``cooldown`` seconds after it last did.
    """

    hpa: PodAutoscaler
    least: int
    active: Callable[[], bool]
    polls: float = 30.0
    cooldown: float = 300.0
    seen: float = -1e9

    def begin(self) -> None:
        """Start both loops."""
        world = self.hpa.fleet.world
        self.hpa.least = max(1, self.least)
        self.hpa.begin()
        world.at(world.now + world.random.random() * self.polls, self._poll)

    def _poll(self) -> None:
        fleet = self.hpa.fleet
        world = fleet.world
        world.at(world.now + self.polls, self._poll)
        if self.active():
            self.seen = world.now
            if fleet.desired == 0:
                fleet.launch(max(1, self.least))
        elif self.least == 0 and fleet.desired and world.now - self.seen >= self.cooldown:
            fleet.remove(fleet.desired)


@dataclass
class NodeAutoscaler:
    """Nodes with room for ``each`` pods, and the cluster autoscaler that adds and removes them."""

    fleet: Fleet
    count: int
    each: int
    least: int
    most: int
    starts: float
    unneeded: float = 600.0
    paid: float = 0.0
    counts: list[tuple[float, float]] = field(default_factory=list)

    def begin(self) -> None:
        """Take the scheduler's place, and start looking every 10 s."""
        self.coming, self.idle_since, self.placed = 0, math.inf, self.fleet.desired
        self.births = [0.0] * self.count
        self.counts.append((0.0, self.count))
        self.fleet.place, self.fleet.left = self._place, self._left
        self.fleet.world.at(10.0, self._look)

    def _place(self, _machine: Machine) -> bool:
        if self.placed >= self.count * self.each:
            return False
        self.placed += 1
        return True

    def _left(self, _machine: Machine) -> None:
        self.placed -= 1
        self._fill()

    def _fill(self) -> None:
        while self.fleet.pending and self.placed < self.count * self.each:
            self.placed += 1
            self.fleet.start(self.fleet.pending.pop(0))

    def _look(self) -> None:
        world = self.fleet.world
        world.at(world.now + 10.0, self._look)
        short = len(self.fleet.pending) - self.coming * self.each
        for _ in range(max(0, min(math.ceil(short / self.each),
                                  self.most - self.count - self.coming))):  # fmt: skip
            self.coming += 1
            self.births.append(world.now)
            world.at(world.now + self.starts, self._join)
        needed = max(self.least, math.ceil(self.placed / self.each))
        if needed >= self.count or self.coming:
            self.idle_since = math.inf
        elif self.idle_since == math.inf:
            self.idle_since = world.now
        elif world.now - self.idle_since >= self.unneeded:
            for _ in range(self.count - needed):
                self.paid += world.now - self.births.pop()
            self.count = needed
            self.counts.append((world.now, self.count))

    def _join(self) -> None:
        self.coming -= 1
        self.count += 1
        self.counts.append((self.fleet.world.now, self.count))
        self._fill()

    def finish(self) -> float:
        """Return the node-seconds paid for."""
        return self.paid + sum(self.fleet.world.now - born for born in self.births)
