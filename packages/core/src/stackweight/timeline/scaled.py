"""What the scaling of each part did during a run, as people are shown it.

A group that scales by rules keeps a list of its changes and where its instances are at every step
(:class:`~stackweight.timeline.scaler.Stand`), and so do node pools and tables. A platform that
follows the load by itself has only a count, whose rises and falls are told as one change each.
Moments in which nothing changes are one row, so a quiet day is a few rows long.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise
from typing import Final

from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.model import LoadModel, Pool, Station
from stackweight.timeline.scales import (
    PREPARED,
    Phase,
    ScaleEvent,
    ScaleReason,
    ScaleTrack,
    amount,
    figure,
    kept_key,
    named,
    one_of,
    step_reached,
    unit_of,
)
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.simulate import Happening, Run
from stackweight.timeline.stands import Change, Stand

__all__ = ["tracks_of", "with_prices"]

_MOST_ROWS: Final = 288
_MOST_EVENTS: Final = 400
_SMALL: Final = 1e-6
_SWING: Final = 0.2
"""The share of its highest count by which a platform's own count has to turn to be told."""
_TOLD_APART: Final = 40
"""The steps in which the highest count of a part that changes in small ones is told."""
_THROUGHPUT: Final = {
    "db_read_per_s": "read units",
    "db_write_per_s": "write units",
    "request_units_per_s": "RU/s",
}
_REASONS: Final[Mapping[str, ScaleReason]] = {
    "plan": "plan",
    "forecast": "forecast",
    "work": "work",
    "idle": "idle",
    "room": "room",
    "tasks": "room",
    "interrupt": "interrupt",
}


def _round(value: float) -> float:
    return float(f"{value:.5g}")


@dataclass(slots=True)
class _Track:
    """What is read of one part before it is written down."""

    run: Run
    unit: str
    stands: Sequence[Stand]
    rule: Scaling | None = None
    outages: list[Happening] = field(default_factory=list)
    called: str = ""
    """What its metric is called, where that is not its usual name."""
    healed: dict[Happening, float] = field(default_factory=dict)
    """When others had taken the place of those an outage took, before its end."""

    def failed(self, n: int) -> float:
        """Return the share of the instances that don't work at a step."""
        now, left = self.run.times[n], 1.0
        for event in self.outages:
            if event.start <= now < min(event.end, self.healed.get(event, math.inf)):
                left *= event.capacity
        return 1 - left

    def rows(self) -> list[Phase]:
        """Return a row for each stretch in which nothing changes."""
        out: list[Phase] = []
        for n, stand in enumerate(self.stands):
            gone = stand.ready * self.failed(n) if self.outages else 0.0
            most = _round(stand.high) if stand.high < 1e9 else None
            low, *counts = (
                _round(v)
                for v in (stand.low, stand.ready - gone, stand.starting, stand.draining,
                          stand.waiting, stand.warm, gone)
            )  # fmt: skip
            ready, starting, draining, waiting, warm, failed = counts
            at = _round(self.run.times[n])
            row = (at, low, most, ready, starting, draining, waiting, warm, failed)
            if not out or out[-1][1:] != row[1:]:
                out.append(row)
        if len(out) <= _MOST_ROWS:
            return out
        size = math.ceil(len(out) / _MOST_ROWS)
        # The moment in which most is under way stands for its neighbours.
        return [
            (out[i][0], *max(out[i : i + size], key=lambda r: r[4] + r[5] + r[6])[1:])
            for i in range(0, len(out), size)
        ]

    def done(self, change: Change) -> float | None:
        """Return when a change is finished: the new ones serve, or the last ones are gone."""
        first = min(int(change.at / self.run.step_s), len(self.stands))
        for n in range(first, len(self.stands)):
            stand = self.stands[n]
            if change.after > change.before and stand.ready >= change.after - _SMALL:
                return _round(max(self.run.times[n], change.at))
            if change.after < change.before and stand.draining <= _SMALL:
                return _round(max(self.run.times[n], change.at))
        return None

    def event(self, change: Change) -> ScaleEvent:
        """Write a change down with its reason."""
        reason = _REASONS.get(change.why, "rule")
        text, value, target = self._words(change, reason)
        high = self.stands[min(int(change.at / self.run.step_s), len(self.stands) - 1)].high
        return ScaleEvent(
            at_s=_round(max(change.at, 0.0)),
            before=_round(change.before),
            after=_round(change.after),
            reason=reason,
            text=text,
            metric=change.why if reason == "rule" else None,
            value=_round(value) if value is not None else None,
            target=target,
            done_s=self.done(change),
            at_most=change.after > change.before and change.after >= high - _SMALL,
        )

    def _words(self, change: Change, reason: ScaleReason) -> tuple[str, float | None, float | None]:
        some = figure(abs(change.after - change.before))
        if reason != "rule":
            label = f" ({change.label})" if change.label else ""
            what = "tasks" if change.why == "tasks" else "pods"
            return (
                {
                    "plan": f"by the clock{label}",
                    "forecast": "ahead of the expected load",
                    "work": "work came in",
                    "idle": f"{one_of(self.unit)} not needed for a while"
                    if self.unit == "nodes" or self.rule is None
                    else "nothing to do for a while",
                    "room": f"{what} had no place",
                    "interrupt": f"the provider took {some} back; new ones start",
                }[reason],
                None,
                None,
            )
        adds = change.after > change.before
        rule = self._rule(change)
        metric = self.called or change.why
        read = f"{named(metric)} {amount(metric, change.metric)}"
        target = step_reached(rule, change.metric, adds=adds) if rule is not None else None
        if target is None:
            return read, change.metric, None
        limit = amount(metric, target)
        if amount(metric, change.metric) == limit:  # it passed the limit by less than a digit
            read = read.replace(figure(change.metric), f"{change.metric:,.1f}")
        if adds and change.metric < target:  # one reading passed it, by chance
            return f"{read}, some readings over {limit}", change.metric, target
        if not adds and change.metric >= target:  # it has more than its rules need
            return f"{read}, kept at {limit}", change.metric, target
        return f"{read} {'over' if adds else 'under'} {limit}", change.metric, target

    def _rule(self, change: Change) -> Scaling | None:
        if self.rule is None:
            return None
        planned = [r for p in self.rule.plans if p.rules is not None for r in p.rules.rules]
        return next((r for r in (*self.rule.rules, *planned) if r.metric == change.why), None)

    def broken(self) -> list[ScaleEvent]:
        """Return what failed on the way, and when it came back."""
        out: list[ScaleEvent] = []
        last = len(self.stands) - 1
        for event in self.outages:
            there = self.stands[min(int(event.start / self.run.step_s), last)].ready
            healed = self.healed.get(event, math.inf)
            anew = healed < event.end
            end = min(event.end, healed)
            back = self.stands[min(int(end / self.run.step_s), last)].ready
            what = f"zone {event.zone} failed" if event.zone else "some of them failed"
            if event.capacity <= 0:
                what = "all of them failed"
            out.append(
                ScaleEvent(
                    at_s=_round(event.start), before=_round(there),
                    after=_round(there * event.capacity), reason="failure", text=what,
                    done_s=_round(event.start),
                )
            )  # fmt: skip
            if end <= self.run.times[-1]:
                out.append(
                    ScaleEvent(
                        at_s=_round(end), before=_round(back * event.capacity),
                        after=_round(back), reason="back",
                        text=f"new {self.unit} in the other zones" if anew
                        else "what failed works again",
                        done_s=_round(end),
                    )
                )  # fmt: skip
        return out


def _turns(values: Sequence[float]) -> list[tuple[int, int]]:
    """Return the stretches in which a count rises or falls, leaving small ripples out."""
    least = max(1.0, _SWING * max(values, default=0.0)) - _SMALL
    turns: list[int] = []  # positions of the lowest and the highest points, in turn
    way = low = high = 0
    for n, value in enumerate(values):
        if not turns:
            low, high = (n if value <= values[low] else low), (n if value >= values[high] else high)
            if value - values[low] >= least:
                turns, way = [low, n], 1
            elif values[high] - value >= least:
                turns, way = [high, n], -1
        elif (value - values[turns[-1]]) * way > 0:
            turns[-1] = n
        elif (values[turns[-1]] - value) * way >= least:
            way = -way
            turns.append(n)
    out: list[tuple[int, int]] = []
    for a, b in pairwise(turns):
        begins = a  # it starts to move after it stood still
        while begins < b and values[begins + 1] == values[begins]:
            begins += 1
        out.append((begins, b))
    return out


def _moves(
    run: Run, count: Sequence[float], high: float, reason: ScaleReason, text: str
) -> list[ScaleEvent]:
    """Tell a count that follows the load in small steps as one change for each rise and fall."""
    return [
        ScaleEvent(
            at_s=_round(run.times[a]),
            before=_round(count[a]),
            after=_round(count[b]),
            reason=reason,
            text=text,
            done_s=_round(run.times[b]),
            at_most=count[b] > count[a] and count[b] >= high - _SMALL,
        )
        for a, b in _turns(count)[:_MOST_EVENTS]
    ]


def _stepped(count: Sequence[float], least: float) -> list[float]:
    """Return a count in steps that can be told apart, so that a day is not a row a minute."""
    step = max(least, least * round(max(count, default=0.0) / least / _TOLD_APART))
    return [math.ceil(c / step - _SMALL) * step for c in count]


def _platform_track(run: Run, pool: Pool, p: int, members: list[str]) -> ScaleTrack | None:
    """Return the track of a platform that adds capacity by itself."""
    elastic, series = pool.group.elastic, run.series
    if elastic is None or elastic.kind == "on_demand":
        return None
    count = _stepped(series.ready[p], 0.5 if elastic.kind == "acu" else 1.0)
    if elastic.pauses_after is not None:  # a paused database costs nothing, but its size is kept
        count = [c if paid > 0 else 0.0 for c, paid in zip(count, series.paid[p], strict=True)]
    if elastic.kind == "function":
        # What is started for each request stays for the next ones, so whole environments count.
        count = _stepped([use * elastic.high for use in series.occupied[p]], 1.0)
    to_none = elastic.kind == "function" or elastic.pauses_after is not None
    low = 0.0 if to_none else elastic.low
    unit = unit_of(pool.group)
    read = _Track(run, unit, [Stand(low, elastic.high, c) for c in count])
    return ScaleTrack(
        address=pool.address, members=members, unit=unit, by="the platform",
        phases=read.rows(),
        events=_moves(run, count, elastic.high, "load", "follows the load by itself"),
    )  # fmt: skip


def _table_track(run: Run, station: Station, s: int, pool: Pool) -> ScaleTrack | None:
    """Return the track of a table's throughput, which changes a little every minute."""
    rule, stands = station.autoscale, run.series.units.get(s)
    if rule is None:
        return None
    if stands is None:  # all of it is there at any moment, and what is used is paid for
        stands = [Stand(rule.min, rule.max, there) for there in run.series.capacity[s]]
    unit = _THROUGHPUT.get(station.dimension, "units")
    count = _stepped([stand.ready for stand in stands], 1.0)
    read = _Track(run, unit, [Stand(t.low, t.high, c) for t, c in zip(stands, count, strict=True)])
    high = max((stand.high for stand in stands), default=0.0)
    reason: ScaleReason = "load" if rule.at_once else "rule"
    text = f"throughput in use kept at {figure(rule.target)}%" if rule.target else "rules"
    if rule.at_once:
        text = "follows the load by itself, and an hour costs its highest"
    return ScaleTrack(
        address=pool.address, members=pool.several, unit=unit, by=rule.name,
        phases=read.rows(), events=_moves(run, count, high, reason, text),
    )  # fmt: skip


def _jobs_track(run: Run, pool: Pool, rule: Scaling, stands: Sequence[Stand]) -> ScaleTrack:
    """Return the track of Jobs, which come and go with every look at the queue.

    The simulation counts them on average, so whole ones are told: those there are at most.
    """
    unit = unit_of(pool.group)
    # As many on average may be one Job more or less at a moment.
    there = _stepped([s.ready + s.starting + s.waiting for s in stands], 1.0)
    told: list[Stand] = []
    for stand, every in zip(stands, there, strict=True):
        starts, waits = float(round(stand.starting)), float(round(stand.waiting))
        ready = max(every - starts - waits, 0.0)
        told.append(stand._replace(ready=ready, starting=starts, waiting=waits))
    each = rule.target or 1.0
    text = f"a Job for {'each message' if each <= 1 else f'{figure(each)} messages'}"
    return ScaleTrack(
        address=pool.address, members=pool.several, unit=unit, by=rule.name,
        phases=_Track(run, unit, told, rule).rows(),
        events=_moves(run, there, rule.max, "rule", text),
    )  # fmt: skip


def _group_track(run: Run, pool: Pool, p: int, rule: Scaling) -> ScaleTrack:
    """Return the track of a group that scales by rules, or of nodes."""
    stands = run.series.stands[p]
    if rule.jobs is not None:
        return _jobs_track(run, pool, rule, stands)
    outages = [h for h in run.happenings if p in h.pools and h.capacity < 1]
    healed = {event: at for (group, event), at in run.healed.items() if group == p}
    read = _Track(run, unit_of(pool.group), stands, rule, outages, healed=healed)
    nodes = pool.group.type == NODE_POOL
    changes = run.node_changes.get(p, []) if nodes else run.changes.get(p, [])
    events = [read.event(c) for c in (*changes, *run.interrupted.get(p, ()))] + read.broken()
    events.sort(key=lambda e: e.at_s)
    return ScaleTrack(
        address=pool.address, members=pool.several, unit=read.unit, by=rule.name,
        phases=read.rows(), events=events[:_MOST_EVENTS],
    )  # fmt: skip


def _prepared_track(run: Run, pool: Pool, p: int) -> ScaleTrack | None:
    """Return the track of the environments that a function keeps ready."""
    kept = pool.group.elastic.kept if pool.group.elastic is not None else None
    if kept is None or kept.scaling is None or p not in run.series.prepared:
        return None
    read = _Track(run, PREPARED, run.series.prepared[p], kept.scaling, called="prepared")
    return ScaleTrack(
        address=pool.address, members=pool.several, unit=PREPARED, by=kept.scaling.name,
        phases=read.rows(), events=[read.event(c) for c in run.changes.get(p, [])[:_MOST_EVENTS]],
    )  # fmt: skip


def _with_payers(model: LoadModel, run: Run, tracks: dict[int, ScaleTrack]) -> None:
    """Show a plan that apps run on with the app that needs most, whose instances it has."""
    most: dict[str, tuple[float, int]] = {}
    for p in tracks:
        payer = model.pools[p].group.payer
        if payer is not None:
            most[payer] = max(most.get(payer, (0.0, p)), (max(run.series.paid[p]), p))
    for payer, (_, p) in most.items():
        track = tracks[p]
        members = [*(track.members or [track.address]), payer]
        tracks[p] = track.model_copy(update={"members": members})


def tracks_of(model: LoadModel, run: Run) -> list[ScaleTrack]:
    """Return how every part that can scale did during a run."""
    groups: dict[int, ScaleTrack] = {}
    others: list[ScaleTrack | None] = []
    for p, pool in enumerate(model.pools):
        rule = pool.group.scaling
        if p in run.series.stands and rule is not None:
            groups[p] = _group_track(run, pool, p, rule)
        elif (found := _platform_track(run, pool, p, pool.several)) is not None:
            groups[p] = found
        others.append(_prepared_track(run, pool, p))
    _with_payers(model, run, groups)
    for address, stands in run.series.machines.items():
        read = _Track(run, "instances", stands)
        changes = run.machine_changes.get(address, [])[:_MOST_EVENTS]
        others.append(
            ScaleTrack(
                address=address, unit="instances", by="room for tasks", phases=read.rows(),
                events=[read.event(c) for c in changes],
            )
        )  # fmt: skip
    for s, station in enumerate(model.stations):
        others.append(_table_track(run, station, s, model.pools[station.pool]))
    return [*groups.values(), *(t for t in others if t is not None)]


def with_prices(tracks: Sequence[ScaleTrack], hourly: Mapping[str, Decimal]) -> list[ScaleTrack]:
    """Return the tracks with what each change adds to the cost of an hour.

    Args:
        tracks: The tracks.
        hourly: What one costs an hour, by address, for those with a price of their own.
    """
    out: list[ScaleTrack] = []
    for track in tracks:
        # What a function runs is priced by use. What it keeps ready has a price of its own.
        each = hourly.get(kept_key(track.address) if track.unit == PREPARED else track.address)
        each = None if track.unit in _THROUGHPUT.values() else each
        if each is None:
            out.append(track)
            continue
        events = [
            e
            if e.reason in ("failure", "back", "interrupt")
            else e.model_copy(
                update={"usd_per_hour": each * Decimal(repr(_round(e.after - e.before)))}
            )
            for e in track.events
        ]
        out.append(track.model_copy(update={"usd_per_hour": each, "events": events}))
    return out
