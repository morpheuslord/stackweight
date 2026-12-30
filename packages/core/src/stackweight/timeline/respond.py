"""How long requests take, given how busy every station is.

:class:`Busy` holds the state of one station at one moment: the chance of waiting there and the
average wait. From it and an action's legs come the average and the variance of the response
time (:func:`moments`, used at every step of a simulation) and its whole distribution
(:func:`distribution`, used for the steady state).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from stackweight.timeline.awaiting import Reply
from stackweight.timeline.distribution import (
    Delayed,
    Fixed,
    Gamma,
    Mixed,
    OneOf,
    Part,
    Sum,
    Transform,
    slowest,
)
from stackweight.timeline.looped import Turns
from stackweight.timeline.model import ActionModel, Leg, Station
from stackweight.timeline.sharing import Shared, delay_variance
from stackweight.timeline.sliced import Pauses

__all__ = ["Busy", "Conditions", "at_each", "distribution", "leg_moments", "leg_time", "moments"]


@dataclass(slots=True)
class Busy:
    """One station at one moment.

    Attributes:
        use: Share of its servers in use.
        chance: The chance that an arrival waits.
        wait_ms: The average wait of those that wait, first come, first served.
        backlog_ms: The time a queue left over from an overload adds. In a line it is the same for
            everyone who arrives now, so it moves the response time without spreading it.
        stretch: For shared stations: the average extra time, as a multiple of the
            request's own work.
        certain: The part of ``stretch`` that everyone meets, because the crowd is there for sure.
        wait_scv: How much the wait of those that wait varies; 1 for an exponential time.
        residual_ms: The work a request found in service still needs, on average.
        wait_shape: The transform of the wait of those that wait, over its average; None when
            only the two figures above are known.
        pauses: How a container with a CPU limit stands still, for its CPU.
        apart: Where the instances of a group are not alike, the share of the requests that each
            kind of them gets and its own state; the figures above are the averages.
    """

    use: float = 0.0
    chance: float = 0.0
    wait_ms: float = 0.0
    backlog_ms: float = 0.0
    stretch: float = 0.0
    certain: float = 0.0
    wait_scv: float = 1.0
    residual_ms: float = 0.0
    wait_shape: Transform | None = None
    pauses: Pauses | Turns | None = None
    apart: tuple[tuple[float, Busy], ...] = ()

    @property
    def mean_ms(self) -> float:
        """The average wait of everyone."""
        return self.chance * self.wait_ms + self.backlog_ms


@dataclass(slots=True)
class Conditions:
    """Everything a response time depends on besides the action.

    Attributes:
        busy: The state of each station.
        workers: The chance of a wait for a worker, its average, and the wait a backlog adds,
            by pool.
        slower: How many times longer each pool takes to answer.
        cold: The share of requests that start a new environment and how long it takes, by
            pool.
        door: How much the wait for a worker varies, by pool; 1 for an exponential time.
        replies: How long the actions take that others wait for.
        views: By pool whose instances are not alike: the share of the requests that each kind of
            them gets, and the conditions there.
    """

    busy: Sequence[Busy]
    workers: Sequence[tuple[float, float, float]]
    slower: Sequence[float]
    cold: Sequence[tuple[float, float]]
    door: Sequence[float] = ()
    replies: Mapping[int, Reply] = field(default_factory=dict)
    views: Mapping[int, Sequence[tuple[float, Conditions]]] = field(default_factory=dict)


def at_each(leg: Leg, at: Conditions) -> list[tuple[float, Conditions]]:
    """Return what a leg meets at each kind of the instances it goes to."""
    out = []
    for share, busy in at.busy[leg.station].apart:
        there = list(at.busy)
        there[leg.station] = busy
        here = Conditions(there, at.workers, at.slower, at.cold, at.door, at.replies, at.views)
        out.append((share, here))
    return out


def leg_time(
    leg: Leg, stations: Sequence[Station], action: int, at: Conditions
) -> tuple[float, float, Part]:
    """Return a leg's average, its variance and its distribution, when a request takes it."""
    if leg.awaits < 0 <= leg.station and at.busy[leg.station].apart:
        whole = OneOf(
            tuple((n, leg_time(leg, stations, action, one)[2]) for n, one in at_each(leg, at))
        )
        return *leg_moments(leg, stations, action, at), whole
    if (reply := at.replies.get(leg.awaits)) is not None:
        mean, variance = leg_moments(leg, stations, action, at)
        if leg.visits != 1:
            return mean, variance, Gamma(mean, variance)
        answer = distribution(reply.action, leg.awaits, stations, at)
        return mean, variance, Sum((Fixed(max(mean - reply.mean, 0.0)), answer))
    base = leg.base_ms * (at.slower[leg.pool] if leg.pool >= 0 else 1.0)
    own_variance = leg.spread * base * base
    if leg.station < 0:
        return base, own_variance, Gamma(base, own_variance)
    station, busy = stations[leg.station], at.busy[leg.station]
    if busy.chance <= 0:
        return base, own_variance, Gamma(base, own_variance)
    visits = max(leg.visits, 1e-9)
    if station.order == "shared":
        own = base if leg.is_cpu else visits * _own_ms(station, action)
        part = Shared.of(
            base, own, leg.spread, busy.stretch, busy.chance, station.servers,
            busy.residual_ms or own / visits, busy.certain,
        )  # fmt: skip
        return *leg_moments(leg, stations, action, at), part
    if busy.pauses is not None:
        held: Part = busy.pauses.part(base, _units(leg, station, action), leg.spread, visits)
        if busy.backlog_ms > 0:
            behind = visits * busy.backlog_ms
            held = Sum((held, Gamma(behind, _uneven(leg, station) * behind * behind)))
        return *leg_moments(leg, stations, action, at), held
    wait = Delayed(busy.chance, busy.wait_ms, busy.wait_scv, busy.wait_shape)
    base += visits * busy.backlog_ms
    mean = base + visits * wait.mean
    variance = own_variance + visits * wait.variance
    if visits <= 1:
        waited: Part = wait if visits == 1 else Mixed(visits, wait)
        if visits < 1:
            variance = own_variance + waited.variance
        return mean, variance, Sum((Gamma(base, own_variance), waited))
    return (
        mean,
        variance,
        Sum((Gamma(base, own_variance), Gamma(visits * wait.mean, visits * wait.variance))),
    )


def leg_moments(
    leg: Leg, stations: Sequence[Station], action: int, at: Conditions
) -> tuple[float, float]:
    """Return the average and the variance :func:`leg_time` gives, without the distribution.

    A simulation asks for them for every leg at every step.
    """
    if leg.awaits < 0 <= leg.station and at.busy[leg.station].apart:
        each = [(n, *leg_moments(leg, stations, action, one)) for n, one in at_each(leg, at)]
        return _either(each)
    if (reply := at.replies.get(leg.awaits)) is not None:
        waited = max(leg.base_ms + leg.visits * (reply.mean - reply.rest), 0.0)
        return waited, leg.visits * reply.variance
    base = leg.base_ms * (at.slower[leg.pool] if leg.pool >= 0 else 1.0)
    own_variance = leg.spread * base * base
    if leg.station < 0:
        return base, own_variance
    station, busy = stations[leg.station], at.busy[leg.station]
    chance = busy.chance
    if chance <= 0:
        return base, own_variance
    visits = max(leg.visits, 1e-9)
    if station.order == "shared":
        own = base if leg.is_cpu else visits * _own_ms(station, action)
        mean = base + own * busy.stretch
        # Longer work has more of the variance: weigh the delay at the size that carries it.
        delay = delay_variance(
            own * (1 + leg.spread), busy.stretch, chance, station.servers,
            busy.residual_ms or own / visits, busy.certain,
        ) / (1 + leg.spread)  # fmt: skip
        return mean, leg.spread * mean * mean + delay
    if busy.pauses is not None:
        held = busy.pauses.part(base, _units(leg, station, action), leg.spread, visits)
        behind = visits * busy.backlog_ms
        return held.mean + behind, held.variance + _uneven(leg, station) * behind * behind
    if_waiting = busy.wait_ms
    wait = chance * if_waiting
    wait_variance = (1 + busy.wait_scv) * chance * if_waiting * if_waiting - wait**2
    mean = base + visits * busy.backlog_ms + visits * wait
    if visits < 1:
        wait_variance = visits * (wait_variance + wait * wait) - (visits * wait) ** 2
        return mean, own_variance + wait_variance
    return mean, own_variance + visits * wait_variance


def _uneven(leg: Leg, station: Station) -> float:
    """Return how much the wait for a crowd varies, squared and over its average.

    Where a CPU is shared, twice the work takes twice as long beside the same others. In a line
    everybody waits for all who came before.
    """
    return leg.spread if station.order in ("shared", "sliced") else 0.0


def _either(each: Sequence[tuple[float, float, float]]) -> tuple[float, float]:
    """Return the average and the variance of one of several times, given with their shares."""
    mean = square = 0.0
    for share, own, variance in each:
        mean += share * own
        square += share * (variance + own * own)
    return mean, max(square - mean * mean, 0.0)


def _units(leg: Leg, station: Station, action: int) -> float:
    """Return the CPU time that a leg asks for, of all that the request asks this station for."""
    if leg.is_cpu:
        return leg.base_ms
    return station.work.get(action, 0.0) * leg.visits / max(station.visits.get(action, 1.0), 1e-9)


def _own_ms(station: Station, action: int) -> float:
    """Return the time one visit keeps one server of a shared station busy."""
    units, visits = station.work.get(action, 0.0), station.visits.get(action, 1.0)
    if station.capacity <= 0 or visits <= 0:
        return 0.0
    return units / visits / station.capacity * station.servers * 1000


def _groups(legs: Sequence[Leg]) -> list[list[int]]:
    """Group the positions of legs that run side by side."""
    out: list[list[int]] = []
    where: dict[int, int] = {}
    for position, leg in enumerate(legs):
        if leg.beside >= 0 and leg.beside in where:
            where[position] = where[leg.beside]
            out[where[position]].append(position)
        else:
            where[position] = len(out)
            out.append([position])
    return out


def _by_misses(legs: Sequence[Leg]) -> list[int]:
    """Return the positions of the legs that follow a miss, those that fewest requests take last.

    A request that misses takes all of them: the call, the service and its database. So they are
    not chances of their own. When their shares differ, those who take the rarer one are among
    those who take the others. Legs that run side by side with another one are left out.
    """
    found = [n for n, leg in enumerate(legs) if leg.on_miss]
    if len(found) < 2:
        return []
    grouped = {leg.beside for leg in legs}
    found = [
        n for n in found
        if legs[n].share < 1 and legs[n].beside < 0 and n not in grouped and not legs[n].in_path
    ]  # fmt: skip
    return sorted(found, key=lambda n: -legs[n].share) if len(found) > 1 else []


def _missed(
    legs: Sequence[Leg], order: Sequence[int], times: Sequence[tuple[float, float]]
) -> tuple[float, float]:
    """Return the average and the variance of all that follows a miss, over all requests."""
    mean = variance = 0.0
    for n in range(len(order) - 1, -1, -1):
        above = legs[order[n - 1]].share if n else 1.0
        own_mean, own_variance = times[n]
        share = legs[order[n]].share / above if above > 0 else 0.0
        mean, variance = _shared(share, own_mean + mean, own_variance + variance)
    return mean, variance


def moments(
    action: ActionModel, i: int, stations: Sequence[Station], at: Conditions
) -> tuple[float, float, float, float]:
    """Return the average response time and its variance, in all and inside the handler.

    Returns:
        ``(average, variance, average inside, variance inside)`` in milliseconds. Inside
        leaves out the way to the handler and the wait for a worker.
    """
    if views := at.views.get(action.handler):
        found = [(share, moments(action, i, stations, one)) for share, one in views]
        whole = _either([(share, m, v) for share, (m, v, _, _) in found])
        return *whole, *_either([(share, m, v) for share, (_, _, m, v) in found])
    inside = inside_variance = path = path_variance = 0.0
    beside = any(leg.beside >= 0 for leg in action.legs)
    if order := _by_misses(action.legs):
        each = [leg_moments(action.legs[n], stations, i, at) for n in order]
        inside, inside_variance = _missed(action.legs, order, each)
    if beside:
        for group in _groups(action.legs):
            if group[0] in order:
                continue
            times = [leg_time(action.legs[p], stations, i, at) for p in group]
            shares = [action.legs[p].share for p in group]
            if len(group) == 1:
                mean, variance = _shared(shares[0], times[0][0], times[0][1])
            else:
                part = slowest([Mixed(s, t[2]) for s, t in zip(shares, times, strict=True)])
                mean, variance = part.mean, part.variance
            if action.legs[group[0]].in_path:
                path, path_variance = path + mean, path_variance + variance
            else:
                inside, inside_variance = inside + mean, inside_variance + variance
    else:
        for n, leg in enumerate(action.legs):
            if n in order:
                continue
            mean, variance = leg_moments(leg, stations, i, at)
            if leg.share < 1:
                mean, variance = _shared(leg.share, mean, variance)
            if leg.in_path:
                path += mean
                path_variance += variance
            else:
                inside += mean
                inside_variance += variance
    mean, variance = path + inside, path_variance + inside_variance
    if action.handler >= 0:
        chance, wait, backlog = at.workers[action.handler]
        mean += backlog
        if chance > 0:
            delay = Delayed(chance, wait, at.door[action.handler] if at.door else 1.0)
            mean, variance = mean + delay.mean, variance + delay.variance
        share, cold_ms = at.cold[action.handler]
        if share > 0 and cold_ms > 0:
            extra = Mixed(share, Fixed(cold_ms))
            mean, variance = mean + extra.mean, variance + extra.variance
    return mean, variance, inside, inside_variance


def _shared(share: float, mean: float, variance: float) -> tuple[float, float]:
    if share >= 1:
        return mean, variance
    return share * mean, share * (variance + mean * mean) - (share * mean) ** 2


def distribution(action: ActionModel, i: int, stations: Sequence[Station], at: Conditions) -> Part:
    """Return the distribution of an action's response time."""
    if views := at.views.get(action.handler):
        return OneOf(tuple((n, distribution(action, i, stations, one)) for n, one in views))
    parts: list[Part] = []
    order = _by_misses(action.legs)
    follows: Part | None = None
    for n in range(len(order) - 1, -1, -1):
        leg, above = action.legs[order[n]], action.legs[order[n - 1]].share if n else 1.0
        own = leg_time(leg, stations, i, at)[2]
        follows = Mixed(leg.share / above, own if follows is None else Sum((own, follows)))
    if follows is not None:
        parts.append(follows)
    for group in _groups(action.legs):
        if group[0] in order:
            continue
        found: list[Part] = []
        for position in group:
            leg = action.legs[position]
            part = leg_time(leg, stations, i, at)[2]
            found.append(part if leg.share >= 1 else Mixed(leg.share, part))
        parts.append(slowest(found))
    if action.handler >= 0:
        chance, wait, backlog = at.workers[action.handler]
        if backlog > 0:
            parts.append(Fixed(backlog))
        if chance > 0:
            parts.append(Delayed(chance, wait, at.door[action.handler] if at.door else 1.0))
        share, cold_ms = at.cold[action.handler]
        if share > 0 and cold_ms > 0:
            parts.append(Mixed(share, Fixed(cold_ms)))
    return Sum(tuple(parts))
