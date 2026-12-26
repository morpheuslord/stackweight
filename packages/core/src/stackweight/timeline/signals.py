"""What a group's scaling rules see: each metric worked out from the state of the simulation.

A rule names its metric in the platform's words, and the readers turn that into one of
:data:`~stackweight.timeline.schema.ScalingMetric`. :class:`Signals` answers for one rule at a
time, so a group can follow several. A metric the model has no figure for is None, never 0: a
rule that sees 0 would remove instances. :func:`unseen` says why, for the result.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from stackweight.timeline.distribution import time_quantiles
from stackweight.timeline.model import LoadModel, Pool
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.schema import ScalingMetric
from stackweight.timeline.system import Outcome, System

__all__ = ["Signals", "unseen"]

_OF_A_STATION: Final[dict[ScalingMetric, str]] = {
    "network_in": "network_bps",
    "network_out": "network_bps",
    "disk_io": "disk_io_per_s",
    "disk_bytes": "disk_bytes_per_s",
}
_OF_THE_NETWORK: Final[frozenset[ScalingMetric]] = frozenset({"network_in", "network_out"})
_LEVELS: Final[dict[ScalingMetric, float]] = {"response_time_p95": 0.95, "response_time_p99": 0.99}
_OF_INSTANCES: Final[frozenset[ScalingMetric]] = frozenset(
    {"cpu", "memory", "places", "connections", "use", *_OF_A_STATION}
)
"""Metrics that only a running instance reports."""


def _station(model: LoadModel, pool: Pool, dimension: str) -> int | None:
    return next((s for s in pool.stations if model.stations[s].dimension == dimension), None)


def _by_cpu(rule: Scaling) -> bool:
    return rule.metric == "cpu" or (rule.metric == "balancer_use" and rule.rated <= 0)


def unseen(model: LoadModel, p: int, rule: Scaling) -> str | None:
    """Return why a rule's metric can't be told for a group, or None when it can."""
    pool, name = model.pools[p], rule.metric
    if _by_cpu(rule) and pool.cpu is None:
        return "how many CPUs an instance has is not known"
    if name == "memory" and _station(model, pool, "memory_mb") is None:
        return "no request says how much memory it uses, or the memory of an instance is not known"
    if name in _OF_THE_NETWORK and pool.network.get(name):
        return None
    if name in _OF_A_STATION and _station(model, pool, _OF_A_STATION[name]) is None:
        return "no request says how much of it it uses, or the limit of an instance is not known"
    if name == "places" and pool.workers is None and pool.group.elastic is None:
        return "how many requests an instance takes at once is not known (runtime.concurrency)"
    if name == "use" and not any(model.stations[s].per_instance for s in pool.stations):
        return "what one unit can take is not known (give its limits under services)"
    if name == "connections" and not pool.connections and not _callers(model, p):
        return "no connection pool is given for it (runtime.connections)"
    return None


def _callers(model: LoadModel, p: int) -> list[int]:
    """Return the pools whose instances keep connections to pool ``p``."""
    return [q for q, other in enumerate(model.pools) if p in other.connections]


class Signals:
    """Reads the metrics of every group off a system.

    Attributes:
        owed: Events that a function could not start yet, by action.
        inside: Messages that the Jobs of a group have taken.
        doors: What waits for the first instance of a group, by group and action.
        here: The actions that each group handles.
    """

    def __init__(self, model: LoadModel, system: System) -> None:
        """Read the metrics of ``model`` in ``system``."""
        self.model = model
        self.system = system
        self.owed = [0.0] * len(model.actions)
        self.here = [
            [i for i, a in enumerate(model.actions) if a.handler == p]
            for p in range(len(model.pools))
        ]
        self.doors: dict[int, dict[int, float]] = {
            p: {}
            for p, pool in enumerate(model.pools)
            if self.here[p] and pool.group.elastic is None
        }
        self.inside: dict[int, float] = {}
        self.callers = [_callers(model, p) for p in range(len(model.pools))]

    def of(
        self, p: int, rule: Scaling, counted: float, outcome: Outcome, offered: Sequence[float]
    ) -> float | None:
        """Return the metric of a rule.

        Args:
            p: The group.
            rule: The rule.
            counted: Instances whose figures count.
            outcome: What the last step served.
            offered: What came in it, a second, by action.
        """
        if rule.jobs is not None:  # the messages that no Job has taken yet
            return sum(self.doors.get(p, {}).values())
        value = self._each(p, rule, counted, outcome, offered)
        if value is None or not rule.whole_group:
            return value
        there = self.system.ready[p]
        return value * (there if there > 0 else 1.0)

    def _each(
        self, p: int, rule: Scaling, counted: float, outcome: Outcome, offered: Sequence[float]
    ) -> float | None:
        system, name = self.system, rule.metric
        if name in _OF_INSTANCES and system.speed[p] <= 0:
            return None
        if name == "cpu" and "EngineCPU" in rule.measures:
            return self._engine(p)
        if name in ("cpu", "memory"):
            return self._cpu(p, counted) if name == "cpu" else self._memory(p, offered)
        if name == "use":
            return self._use(p)
        if name == "balancer_use":
            if rule.rated > 0:
                return self._requests(p, offered) / max(system.ready[p], 1e-9) / rule.rated * 100
            used = self._share_of_cpu(p, counted)
            return None if used is None else used * 100 / rule.rated_cpu * 100
        # What waits for a first instance is counted as if there were one.
        ready = system.ready[p] if system.ready[p] > 0 else 1.0
        if name == "requests":  # each gets as many, whether or not its figures count
            return self._requests(p, offered) / ready
        if name == "concurrency":
            inside = sum(outcome.served[i] * system.inside[i] / 1000 for i in self.here[p])
            # Requests that have come and wait for a place are there as well as those at work.
            limited = self.model.pools[p].workers is not None or system.ready[p] <= 0
            return max(inside, self.waiting(p) if limited else 0.0) / ready
        if name.startswith("response_time"):
            return self._response(p, name, outcome)
        if moved := self.model.pools[p].network.get(name):
            return self._bytes(p, moved, offered if name == "network_in" else outcome.served)
        if name in _OF_A_STATION:
            s = _station(self.model, self.model.pools[p], _OF_A_STATION[name])
            return None if s is None else system.used[s] / ready
        if name == "places":
            pool = self.model.pools[p]
            known = pool.workers is not None or pool.group.elastic is not None
            return system.occupied[p] * 100 if known else None
        if name == "connections":
            return self._connections(p)
        waiting = self.waiting(p)
        if name == "queue_age":
            served = sum(outcome.served[i] for i in self.here[p])
            return waiting / served if served > 0 else 0.0
        if name != "backlog":  # a queue doesn't count the messages that are worked on
            waiting -= self._worked_on(p)
        return max(waiting, 0.0) / ready

    def _bytes(self, p: int, moved: dict[int, float], rates: Sequence[float]) -> float:
        """Return the bytes a second that one instance gets or sends, up to its bandwidth."""
        s, ready = _station(self.model, self.model.pools[p], "network_bps"), self.system.ready[p]
        most = math.inf if s is None else self.system.capacity[s]
        return min(sum(rates[a] * n for a, n in moved.items()) / max(ready, 1e-9), most)

    def _worked_on(self, p: int) -> float:
        """Return the requests or messages that have a worker."""
        system, workers = self.system, self.model.pools[p].workers
        return 0.0 if workers is None else system.occupied[p] * workers * system.ready[p]

    def _share_of_cpu(self, p: int, counted: float) -> float | None:
        cpu, system = self.model.pools[p].cpu, self.system
        if cpu is None:
            return None
        # A CPU cannot be more than fully used, which is why one reading adds only so many.
        return min(system.cpu_of_oldest(p, counted) / system.capacity[cpu], 1.0)

    def _engine(self, p: int) -> float | None:
        """Return the use of the one core that works on a cache's commands, in percent."""
        cpu, system = self.model.pools[p].cpu, self.system
        if cpu is None:
            return None
        return min(system.used[cpu] / (1000.0 * system.ready[p]), 1.0) * 100

    def _cpu(self, p: int, counted: float) -> float | None:
        pool, used = self.model.pools[p], self._share_of_cpu(p, counted)
        if pool.cpu is None or used is None:
            return None
        asked = pool.group.vcpus_requested
        whole = asked * 1000 / self.system.capacity[pool.cpu] if asked else 1.0
        return used / whole * 100

    def _memory(self, p: int, offered: Sequence[float]) -> float | None:
        """Return the memory that requests hold for the time that they take now."""
        pool, system, uses = self.model.pools[p], self.system, list[float]()
        for s in pool.stations:
            station = self.model.stations[s]
            if station.dimension != "memory_mb":
                continue
            held = math.fsum(self._held(s, offered).values())
            uses.append(held / max(system.capacity[s] * system.ready[p], 1e-9))
        if not uses:
            return None
        asked, limit = pool.group.memory_requested, pool.group.memory
        whole = asked / limit if asked and limit else 1.0
        return min(max(uses), 1.0) / whole * 100

    def _held(self, s: int, offered: Sequence[float]) -> dict[int, float]:
        """Return the memory that the requests of each action hold."""
        system = self.system
        return {
            a: offered[a] * system.work_of(s, a) * max(1.0, system.inside[a] / system.at_rest[a])
            for a in self.model.stations[s].work
        }

    def _memory_varies(self, p: int, offered: Sequence[float]) -> float:
        """Return the relative variance of the memory in use, which is read at one moment.

        The requests that are there vary as a count does, so few large ones vary most.
        """
        most = 0.0
        for s in self.model.pools[p].stations:
            if self.model.stations[s].dimension != "memory_mb":
                continue
            held = self._held(s, offered)
            whole = math.fsum(held.values())
            if whole > 0:
                squares = math.fsum(h * h / (offered[a] * self.system.inside[a] / 1000)
                                    for a, h in held.items() if h > 0)  # fmt: skip
                most = max(most, squares / (whole * whole))
        return most

    def _use(self, p: int) -> float | None:
        """Return the use of the fullest limit that every unit brings its share of, in percent.

        What a quota refuses still counts: the service sees it. Work that waits does not, because
        nothing can be more than busy.
        """
        stations, use = self.model.stations, self.system.use
        found = [
            min(use[s], 10.0 if stations[s].kind == "rate" else 1.0) * 100
            for s in self.model.pools[p].stations
            if stations[s].per_instance
        ]
        return max(found, default=None)

    def _requests(self, p: int, offered: Sequence[float]) -> float:
        """Return the requests a second that come to a group."""
        if self.here[p]:
            return sum(offered[i] for i in self.here[p])
        stations = (self.model.stations[s] for s in self.model.pools[p].stations)
        return max((sum(offered[a] * v for a, v in s.visits.items()) for s in stations),
                   default=0.0)  # fmt: skip

    def _response(self, p: int, name: ScalingMetric, outcome: Outcome) -> float:
        """Return the response time of a group's requests: their average, or a percentile."""
        shares = [(outcome.served[i], i) for i in self.here[p]]
        total = sum(n for n, _ in shares)
        if total <= 0:
            return 0.0
        mean = sum(n * outcome.mean[i] for n, i in shares) / total
        level = _LEVELS.get(name)
        if level is None:
            return mean
        square = sum(n * (outcome.variance[i] + outcome.mean[i] ** 2) for n, i in shares) / total
        return time_quantiles(mean, max(square - mean * mean, 0.0), (level,))[0]

    def _connections(self, p: int) -> float | None:
        """Return the connections to one instance, or those it keeps itself."""
        pools, ready = self.model.pools, self.system.ready
        if self.callers[p]:
            total = sum(ready[q] * pools[q].connections[p] for q in self.callers[p])
            return total / max(ready[p], 1e-9)
        own = pools[p].connections.values()
        return float(sum(own)) if own else None

    def uneven(self, p: int, rule: Scaling, offered: Sequence[float]) -> float:
        """Return the relative variance by chance of a second of a rule's metric.

        The work that comes in a time is a sum over random requests, so its variance is their
        number times the average square of their work. A count of requests varies by itself alone,
        and so do their bytes.
        """
        counts = rule.metric in ("requests", "network_in", "network_out")
        if counts or (rule.metric == "balancer_use" and rule.rated > 0):
            came = self._requests(p, offered)
            return 1 / came if came > 0 else 0.0
        if rule.metric in ("queue", "backlog") and self.system.ready[p] > 0:
            return self._queue_varies(p, rule)
        if rule.metric == "memory":
            return self._memory_varies(p, offered) * rule.period
        cpu = self.model.pools[p].cpu
        if cpu is None or not _by_cpu(rule) or self.system.use[cpu] >= 1:
            return 0.0
        visits, _, spread = self.model.stations[cpu].mixed(list(offered))
        return (1 + spread) / visits if visits > 0 else 0.0

    def _queue_varies(self, p: int, rule: Scaling) -> float:
        """Return the same for the length of a queue, which is read at one moment.

        Messages at work vary as a count does, and a line that comes and goes as much as it is long.
        """
        there, at_work = self.waiting(p), self._worked_on(p)
        line = max(there - at_work, 0.0) * self.system.door_wobble[p]
        read = there if rule.metric == "backlog" else line
        varies = (at_work if rule.metric == "backlog" else 0.0) + line + line * line
        return varies / (read * read) * rule.period if read > 0 else 0.0

    def waiting(self, p: int) -> float:
        """Return the events waiting for a pool."""
        system, pool = self.system, self.model.pools[p]
        elastic = pool.group.elastic
        if elastic is not None and elastic.kind == "function":
            return sum(self.owed[i] for i in self.here[p])
        outside = sum(self.doors[p].values()) if self.doors.get(p) else 0.0
        if p in self.inside:
            return outside + self.inside[p]
        if pool.workers is not None:
            return outside + system.crowd[p] * system.ready[p]
        inside = max((system.level[s] for s in pool.stations), default=0.0)
        return outside + inside * system.ready[p]
