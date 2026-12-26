"""Write answers into a load file."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.define.clusters import cluster_answers
from stackweight.define.model import NOTHING, Rate, read_number, read_rate
from stackweight.define.origins import ALL, PEOPLE, SCHEDULE, Origin
from stackweight.define.parts import Worker
from stackweight.define.phrases import unique
from stackweight.define.plan import Plan, cron_runs
from stackweight.define.recipes import ASSUMED, IDLE, request_steps, size_of_work
from stackweight.define.text import LoadText, flow_text
from stackweight.load.definitions import compile_definitions
from stackweight.load.schema import PEAK_FACTOR_DRIVER
from stackweight.units import HOURS_PER_MONTH, Every

__all__ = ["HEADER", "Written", "write_load"]

_MOST_URLS: Final = 3
HEADER: Final = """\
# What the users of this system do, and what each thing they do sets off.
# "stackweight define" adds what is new; everything here is yours to change.
version: 1
"""


@dataclass(frozen=True, slots=True)
class Written:
    """The load file with the answers in it.

    Attributes:
        text: The whole file.
        added: The workers it now covers, with the action each one does.
        assumed: The actions with figures nobody gave.
        clusters: What was said about clusters, by folder, named as in ``--cluster``.
        follow: The action to show: the one that sets off what was added last.
        changed: Whether the text is another than before.
    """

    text: str
    added: tuple[tuple[Worker, str], ...] = ()
    assumed: tuple[str, ...] = ()
    clusters: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    follow: str | None = None
    changed: bool = False


class _Writer:
    """Collects what one set of answers adds, and puts it into the file in as few steps."""

    def __init__(self, plan: Plan, answers: Mapping[str, str]) -> None:
        self.plan = plan
        self.given = plan.complete(answers)
        self.file = LoadText(plan.text if plan.text is not None else HEADER)
        self.names = plan.names(self.given)
        self.ordered = plan.reach.ordered
        self.origins = {w.key: plan.origin(w, self.given) for w in self.ordered}
        self.taken = set(self.file.data.get("drivers") or {})
        self.drivers: dict[str, dict[str, Any]] = {}
        self.then: dict[str, list[dict[str, Any]]] = {}

    def write(self) -> Written:
        """Return the file with the answers."""
        if self.plan.again:
            self._numbers()
        people = self._people()
        for worker in self.ordered:
            self._hand_over(worker, self.origins[worker.key])
        actions = [self._action(w, people) for w in self.ordered]
        if self.drivers:
            lines = [f"{name}: {flow_text(d)}" for name, d in self.drivers.items()]
            self.file.add_all(("drivers",), self.drivers, lines)
        for name, entries in self.then.items():  # the new ones were taken with their actions
            for entry in entries:
                self.file.append(("actions", name, "then"), entry)
        if actions:
            gap = [""] if self.file.data.get("actions") else []
            text = [line for _, _, lines in actions for line in ("", *lines)][1:]
            self.file.add_all(("actions",), {n: b for n, b, _ in actions}, [*gap, *text])
        self._stored()
        compile_definitions(self.file.text)
        return Written(
            text=self.file.text,
            added=tuple((w, self.names[w.key]) for w in self.ordered),
            assumed=tuple(self.names[k] for k, o in self.origins.items() if o.value != NOTHING),
            clusters=cluster_answers(self.plan.parts.stack, self.given),
            follow=self._to_follow(),
            changed=self.file.text != (self.plan.text or ""),
        )

    def _numbers(self) -> None:
        """Put the numbers that were asked for again in their places."""
        if self.plan.defs is None:
            return
        doc = self.plan.defs.doc
        for name, driver in doc.drivers.items():
            value = read_number(self.given[name])
            if value != driver.value:
                self.file.set(("drivers", name, "value"), value)
        for source, action in doc.actions.items():
            for i, then in enumerate(action.then):
                value = read_number(self.given[f"{source}.then.{i}"])
                if math.isclose(value, then.times * then.share, rel_tol=1e-5):
                    continue
                # Below 1 is the share it follows for; from 1 on, how many follow each.
                self._follows(source, i, "share", min(value, 1.0))
                self._follows(source, i, "times", max(value, 1.0))

    def _follows(self, source: str, index: int, name: str, value: float) -> None:
        """Set one figure of a hand-over; a figure of 1 is left out unless it is there."""
        at = ("actions", source, "then", index)
        entry = self.file.data["actions"][source]["then"][index]
        if name not in entry:
            if value != 1:
                self.file.add(at, name, value)
        elif entry[name] != value:
            self.file.set((*at, name), value)

    def _driver(self, name: str, value: dict[str, Any]) -> str:
        chosen = unique(name, self.taken)
        self.taken.add(chosen)
        self.drivers[chosen] = value
        return chosen

    def _people(self) -> str:
        """Add the drivers that count people, when they are asked for; return their name."""
        if self.plan.people is not None:
            return self.plan.people
        if "users" not in self.given:
            return "users"
        count = read_number(self.given["users"])
        name = self._driver("users", {"kind": "count", "value": count, "unit": "users"})
        if PEAK_FACTOR_DRIVER not in self.taken:
            peak = read_number(self.given["peak_factor"])
            self._driver(PEAK_FACTOR_DRIVER, {"kind": "count", "value": peak})
        return name

    def _hand_over(self, worker: Worker, origin: Origin) -> None:
        """Note which actions set a worker off, unless the code already shows just that."""
        if not origin.handed:
            return
        times = read_number(self.given[f"{worker.key}.times"])
        for source in origin.handed:
            often = times * self.plan.reach.usual(source) if origin.value == ALL else times
            if source.inferred and source.amount == often:
                continue
            entry: dict[str, Any] = {"action": self.names[worker.key]}
            if often < 1:
                entry["share"] = often
            elif often != 1:
                entry["times"] = often
            if source.through is not None:
                entry["through"] = source.through.target
            else:
                entry["wait"] = True
            self.then.setdefault(self.names.get(source.value, source.value), []).append(entry)

    def _action(self, worker: Worker, people: str) -> tuple[str, dict[str, Any], list[str]]:
        """Return a worker's action: its name, what it says and the same as lines of text."""
        name, origin = self.names[worker.key], self.origins[worker.key]
        rate = self._rate(worker, origin, people)
        asked = origin.value == PEOPLE and origin.through is None
        if origin.value == NOTHING:
            steps: list[dict[str, Any]] = [{"do": "compute", "time": "1ms"}]
        else:
            steps = request_steps(
                self.plan.uses(worker, self.given),
                asked=asked,
                handed=[s for d in worker.deliveries for s in d.way[-1:]],
            )
            steps = [s for s in steps if not _handed_on(s, worker.key, self.origins.values())]
        lines = [f"# {IDLE if origin.value == NOTHING else ASSUMED}", f"{name}:"]
        body: dict[str, Any] = {}
        if rate is not None:
            body["rate"] = rate
            lines.append(f"  rate: {json.dumps(rate)}")
        # Work that a user waits for has a reply; the rest runs by itself.
        request = size_of_work(worker) if asked else {}
        hints = [f"    # {line}" for line in _by_url(worker)] if asked else []
        if not asked:
            body["runs_on"] = worker.target
            lines.append(f"  runs_on: {flow_text(worker.target)}")
        body["request"] = request | {"steps": steps}
        lines += ["  request:", *hints]
        lines += [f"    {k}: {flow_text(v)}" for k, v in request.items()]
        lines += ["    steps:", *(f"      - {flow_text(s)}" for s in steps)]
        if then := self.then.pop(name, None):
            body["then"] = then
            lines += ["  then:", *(f"    - {flow_text(t)}" for t in then)]
        return name, body, lines

    def _rate(self, worker: Worker, origin: Origin, people: str) -> str | None:
        """Add the driver that says how often a worker is used, and return the rate."""
        if origin.value == NOTHING:
            return "0"
        if origin.value == PEOPLE:
            often = read_rate(self.given[f"{worker.key}.per_user"])
            value = {"kind": "rate", "value": often.value, "per": people, "every": often.every}
            driver = self._driver(f"{worker.key}_requests_per_user", value)
            return f"drivers.{driver} * drivers.{people}"
        if origin.value == SCHEDULE and not origin.inferred:
            known = cron_runs(worker)
            often = _plain_rate(known) if known else read_rate(self.given[f"{worker.key}.runs"])
            value = {"kind": "rate", "value": often.value, "every": often.every}
            return f"drivers.{self._driver(f'{worker.key}_runs', value)}"
        return None

    def _stored(self) -> None:
        """Add how much is kept where, for what was answered."""
        stores = {f"{s.key}.stored": s for s in self.plan.parts.stores}
        for question in self.plan.stores_asked(self.given):
            if value := self.given.get(question.key):
                figures = {"stored_bytes": value.replace(" ", "")}
                target = stores[question.key].target
                self.file.append(("usage",), {"target": target, "figures": figures})

    def _to_follow(self) -> str | None:
        """Return the action that sets off the most telling of what was added."""
        busy = [w.key for w in self.ordered if self.origins[w.key].value != NOTHING]
        if not busy:
            return next(iter(self.plan.reach.old_actions), None)
        key = next((k for k in reversed(busy) if self.origins[k].handed), busy[0])
        seen: set[str] = set()
        while key in self.origins and key not in seen and self.origins[key].handed:
            seen.add(key)
            key = self.origins[key].handed[0].value
        return str(self.names.get(key, key))


def _by_url(worker: Worker) -> list[str]:
    """Say which requests the balancers' rules send to a worker, to use instead of its name."""
    if not worker.urls:
        return []
    more = len(worker.urls) - _MOST_URLS
    shown = [*worker.urls[:_MOST_URLS], *([f"{more} more"] if more > 0 else [])]
    return [
        "The rules in the code send these here. To have them followed, write one as",
        "'url' in place of 'path' and 'at': " + ", ".join(shown),
    ]


def write_load(plan: Plan, answers: Mapping[str, str]) -> Written:
    """Return the load file with the answers; what was not answered gets its suggestion.

    Raises:
        LoadTextError: The file is written in a way that cannot be added to.
    """
    return _Writer(plan, answers).write()


def _handed_on(step: Mapping[str, Any], key: str, origins: Iterable[Origin]) -> bool:
    """Whether a step only puts work on something that a hand-over counts already."""
    if step["do"] not in ("queue_message", "push_notification"):
        return False
    return any(
        o.value == key and o.through is not None and o.through.target == step["to"]
        for origin in origins
        for o in origin.handed
    )


def _plain_rate(per_month: float) -> Rate:
    """Return runs in a month in the largest unit that makes a whole number of them."""
    units: tuple[tuple[Every, float], ...] = (
        ("month", 1.0),
        ("day", HOURS_PER_MONTH / 24),
        ("hour", HOURS_PER_MONTH),
    )
    for every, months in units:
        count = per_month / months
        if count >= 1 and abs(count - round(count)) < 1e-9:
            return Rate(float(round(count)), every)
    return Rate(per_month, "month")
