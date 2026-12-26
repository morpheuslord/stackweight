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
from stackweight.timeline.scaler import Change, Stand
from stackweight.timeline.scales import (
    Phase,
    ScaleEvent,
    ScaleReason,
    ScaleTrack,
    amount,
    figure,
    named,
    one_of,
    step_reached,
    unit_of,
)
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.simulate import Happening, Run

__all__ = ["tracks_of", "with_prices"]

_MOST_ROWS: Final = 288
_MOST_EVENTS: Final = 400
_SMALL: Final = 1e-6
_SWING: Final = 0.2
"""The share of its highest count by which a platform's own count has to turn to be told."""
_TOLD_APART: Final = 40
"""The steps in which the highest count of a part that changes in small ones is told."""
_READS: Final = {"db_read_per_s": "read units", "db_write_per_s": "write units"}
_REASONS: Final[Mapping[str, ScaleReason]] = {
    "plan": "plan",
    "forecast": "forecast",
    "work": "work",
    "idle": "idle",
    "room": "room",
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

    def failed(self, n: int) -> float:
        """Return the share of the instances that don't work at a step."""
        now, left = self.run.times[n], 1.0
        for event in self.outages:
            if event.start <= now < event.end:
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
            return (
                {
                    "plan": f"by the clock{label}",
                    "forecast": "ahead of the expected load",
                    "work": "work came in",
                    "idle": f"{one_of(self.unit)} not needed for a while"
                    if self.unit == "nodes"
                    else "nothing to do for a while",
                    "room": "pods had no place",
                    "interrupt": f"the provider took {some} back; new ones start",
                }[reason],
                None,
                None,
            )
        adds = change.after > change.before
        rule = self._rule(change)
        read = f"{named(change.why)} {amount(change.why, change.metric)}"
        target = step_reached(rule, change.metric, adds=adds) if rule is not None else None
        if target is None:
            return read, change.metric, None
        limit = amount(change.why, target)
        if amount(change.why, change.metric) == limit:  # it passed the limit by less than a digit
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
            back = self.stands[min(int(event.end / self.run.step_s), last)].ready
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
            if event.end <= self.run.times[-1]:
                out.append(
                    ScaleEvent(
                        at_s=_round(event.end), before=_round(back * event.capacity),
                        after=_round(back), reason="back", text="what failed works again",
                        done_s=_round(event.end),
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
    if elastic.kind == "function":
        # What is started for each request stays for the next ones, so whole environments count.
        count = _stepped([use * elastic.high for use in series.occupied[p]], 1.0)
    low = 0.0 if elastic.kind == "function" else elastic.low
    unit = unit_of(pool.group)
    read = _Track(run, unit, [Stand(low, elastic.high, c) for c in count])
    return ScaleTrack(
        address=pool.address, members=members, unit=unit, by="the platform",
        phases=read.rows(),
        events=_moves(run, count, elastic.high, "load", "follows the load by itself"),
    )  # fmt: skip


def _table_track(run: Run, station: Station, s: int, pool: Pool) -> ScaleTrack:
    """Return the track of a table's throughput, which its rule changes a little every minute."""
    rule, stands = station.autoscale, run.series.units[s]
    unit = _READS.get(station.dimension, "units")
    count = _stepped([stand.ready for stand in stands], 1.0)
    read = _Track(run, unit, [Stand(t.low, t.high, c) for t, c in zip(stands, count, strict=True)])
    high = max((stand.high for stand in stands), default=0.0)
    kept = f"throughput in use kept at {figure(rule.target)}%" if rule and rule.target else "rules"
    return ScaleTrack(
        address=pool.address, members=pool.several, unit=unit,
        by=rule.name if rule is not None else "", phases=read.rows(),
        events=_moves(run, count, high, "rule", kept),
    )  # fmt: skip


def tracks_of(model: LoadModel, run: Run) -> list[ScaleTrack]:
    """Return how every part that can scale did during a run."""
    out: list[ScaleTrack] = []
    for p, pool in enumerate(model.pools):
        rule = pool.group.scaling
        stands = run.series.stands.get(p)
        if stands is None or rule is None:
            found = _platform_track(run, pool, p, pool.several)
            if found is not None:
                out.append(found)
            continue
        outages = [h for h in run.happenings if p in h.pools and h.capacity < 1]
        read = _Track(run, unit_of(pool.group), stands, rule, outages)
        nodes = pool.group.type == NODE_POOL
        changes = run.node_changes.get(p, []) if nodes else run.changes.get(p, [])
        events = [read.event(c) for c in (*changes, *run.interrupted.get(p, ()))] + read.broken()
        events.sort(key=lambda e: e.at_s)
        out.append(
            ScaleTrack(
                address=pool.address, members=pool.several, unit=read.unit, by=rule.name,
                phases=read.rows(), events=events[:_MOST_EVENTS],
            )
        )  # fmt: skip
    for s, station in enumerate(model.stations):
        if s in run.series.units:
            out.append(_table_track(run, station, s, model.pools[station.pool]))
    return out


def with_prices(tracks: Sequence[ScaleTrack], hourly: Mapping[str, Decimal]) -> list[ScaleTrack]:
    """Return the tracks with what each change adds to the cost of an hour.

    Args:
        tracks: The tracks.
        hourly: What one costs an hour, by address, for those with a price of their own.
    """
    out: list[ScaleTrack] = []
    for track in tracks:
        each = hourly.get(track.address) if not track.unit.endswith(" units") else None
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
