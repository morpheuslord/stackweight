"""What to ask about a system, and the load file its answers come to.

:class:`Plan` compares what works in a system (:mod:`stackweight.define.parts`) with what its
load file says. It asks only about what neither the scan nor the file answers, and
:func:`stackweight.define.writer.write_load` adds just that to the file.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any, Final

from stackweight.define.clusters import cluster_questions
from stackweight.define.model import (
    NOTHING,
    Choice,
    Question,
    short_number,
)
from stackweight.define.origins import ALL, PEOPLE, SCHEDULE, Origin, Reach
from stackweight.define.parts import Parts, Use, Worker, parts_of
from stackweight.define.phrases import how_often, one_of, unique
from stackweight.errors import StackweightError
from stackweight.history.capacity import people_driver
from stackweight.history.system import short_names
from stackweight.history.words import join
from stackweight.kubernetes.schedule import runs_per_month
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.rename import rename_targets
from stackweight.load.schema import PEAK_FACTOR_DRIVER
from stackweight.load.targets import resolve_target
from stackweight.load.targets_schema import SelectorDef
from stackweight.models.parsed_stack import ParsedStack

__all__ = ["Plan", "cron_runs", "gaps"]

_USERS: Final = "1,000"
_PEAK: Final = "3"
_REQUESTS: Final = "50"
_ASKED_STORES: Final = 12
_KEEPS: Final = frozenset(
    {"aws_s3_bucket", "azurerm_storage_account", "google_storage_bucket", "cloudflare_r2_bucket"}
    | {"aws_dynamodb_table", "aws_rds_cluster"}
)
"""Types that charge for what is stored and whose code never says how much that is."""
_TARGETS: Final = frozenset({"to", "at", "runs_on", "via", "through", "target", "replicate_to"})


class Plan:
    """The questions about one system and one load file.

    Args:
        parts: The system.
        text: The load file, or ``None`` for a system without one.
        again: Ask for every number in the file again, with the one it has as the suggestion.

    Raises:
        DefinitionError: The load file has errors.
        LoadTextError: It cannot be read as a list of settings.
    """

    def __init__(self, parts: Parts, text: str | None = None, *, again: bool = False) -> None:
        """Compare the system with the file."""
        self.parts = parts
        self.text = text if text is not None and text.strip() else None
        self.again = again and self.text is not None
        self.defs: CompiledDefinitions | None = None
        if self.text is not None:
            self.defs = rename_targets(compile_definitions(self.text), short_names(parts.stack))
        self.named = self._named()
        self.new = tuple(w for w in parts.workers if not w.members & self.named)
        self.people = people_driver(self.defs.doc) if self.defs is not None else None
        self.reach = Reach(parts, self.defs, self.named, self.new)

    # -- what the file has -------------------------------------------------------------------

    def _named(self) -> frozenset[str]:
        """Return every address the load file names."""
        if self.defs is None:
            return frozenset()
        data = json.loads(self.defs.doc.model_dump_json(exclude_unset=True))
        found: set[str] = set()
        seen: set[str] = set()
        for target in _targets(data):
            key = json.dumps(target, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            chosen = SelectorDef.model_validate(target) if isinstance(target, dict) else target
            found.update(resolve_target(chosen, self.parts.graph.resources))
            if isinstance(target, str):
                found.add(target)
        return frozenset(found)

    # -- the questions -----------------------------------------------------------------------

    def questions(self, answers: Mapping[str, str]) -> list[Question]:
        """Return every question that applies, given what was answered so far.

        An answer may bring up further questions, so ask again after each one.
        """
        out = list(cluster_questions(self.parts.stack, answers))
        if self.again:
            out += self._numbers_again()
        workers = [q for w in self.reach.ordered for q in self._about(w, answers)]
        needs_people = any(q.key.endswith(".per_user") for q in workers)
        if self.text is None or (needs_people and self.people is None):
            out += _about_people()
        out += workers
        out += self.stores_asked(answers)
        return out

    def gaps(self) -> list[str]:
        """Return what is still to fill in, in a few words each: ``how busy feed is``."""
        found = [q.gap for q in self.questions({}) if q.gap and not q.settled]
        return list(dict.fromkeys([*found, *(f"how busy {w.label} is" for w in self.new)]))

    def origin(self, worker: Worker, answers: Mapping[str, str]) -> Origin:
        """Return how work reaches a new worker, as answered or as is likeliest."""
        origins, _ = self.reach.origins[worker.key]
        chosen = answers.get(f"{worker.key}.from", origins[0].value)
        return next((o for o in origins if o.value == chosen), origins[0])

    def _about(self, worker: Worker, answers: Mapping[str, str]) -> Iterator[Question]:
        gap = f"how busy {worker.label} is"
        origins, settled = self.reach.origins[worker.key]
        if not (settled and origins[0].value == PEOPLE):
            yield Question(
                f"{worker.key}.from",
                f"How does work reach {worker.label}?",
                "Its load, and what it costs per use, follow from what sets it off.",
                "choice",
                origins[0].value,
                tuple(Choice(o.value, o.say) for o in origins),
                gap,
                settled=settled,
            )
        origin = self.origin(worker, answers)
        yield from self._how_often(worker, origin, gap)
        if origin.value != NOTHING and not worker.uses:
            yield from self._what_it_uses(worker)

    def _how_often(self, worker: Worker, origin: Origin, gap: str) -> Iterator[Question]:
        names = self.parts.names
        label = worker.label
        if origin.value == PEOPLE:
            yield Question(
                f"{worker.key}.per_user",
                f"How many requests does each person send to {label} in a day?",
                "It is multiplied with the number of people. Your own access log has the figure: "
                "requests in a day divided by the people who came that day.",
                "rate",
                _REQUESTS,
                gap=gap,
            )
        elif origin.value == SCHEDULE and not origin.inferred:
            known = cron_runs(worker)
            if known is None:
                yield Question(
                    f"{worker.key}.runs",
                    f"How often does {label} run?",
                    "Each run puts its load on what it uses, and a function is paid by the run.",
                    "rate",
                    "every hour",
                    gap=gap,
                )
        elif origin.handed:
            each, suggestion = f"piece of work on {_carriers(origin)}", "1"
            if origin.value != ALL:
                each = one_of(self.reach.action_of(origin.value), names)
                suggestion = short_number(self.reach.usual(origin))
            yield Question(
                f"{worker.key}.times",
                f"How many times does {label} run for each {each}?",
                "One thing a user does often makes several pieces of work: three sizes of a "
                "photo, a message to each of 25 followers. Below 1 means only some do, such as "
                "0.1 for one in ten.",
                "number",
                suggestion,
                gap=gap,
            )

    def _what_it_uses(self, worker: Worker) -> Iterator[Question]:
        near = [s for s in self.parts.stores if s.kind in ("database", "cache", "bucket")]
        near.sort(key=lambda s: s.deployment != worker.deployment)
        if not near:
            return
        own = [
            s.key
            for s in near
            if s.deployment == worker.deployment
            and s.kind in ("database", "cache")
            and not worker.function
            and not worker.support
        ]
        yield Question(
            f"{worker.key}.uses",
            f"What does {worker.label} use?",
            "The code does not say: no setting names a database and no role allows one. What it "
            "uses gets its load. Give names or numbers with commas between them, or nothing.",
            "several",
            ", ".join(own) or NOTHING,
            tuple(Choice(s.key, s.label) for s in near[:_ASKED_STORES]),
            f"what {worker.label} uses",
        )

    def stores_asked(self, answers: Mapping[str, str]) -> Iterator[Question]:
        """Yield a question for each store whose size nobody has given yet."""
        used = {u.store.key for w in self.new for u in self.uses(w, answers)}
        resources = self.parts.graph.resources
        for store in self.parts.stores:
            keeps = any(resources[a].type in _KEEPS for a in store.members)
            if not keeps or store.members & self.named:
                continue
            if self.text is not None and store.key not in used:
                continue
            each = " each" if len(store.members) > 1 else ""
            yield Question(
                f"{store.key}.stored",
                f"How much is kept in {store.label}{each} now, such as 200GB?",
                "Storage is charged by the gigabyte, and code never says how much there is. "
                "Without an answer the price leaves it out and says so.",
                "size",
                None,
                gap=f"how much {store.label} holds",
                optional=True,
            )

    def _numbers_again(self) -> Iterator[Question]:
        if self.defs is None:
            return
        asked_first = {self.people: 0, PEAK_FACTOR_DRIVER: 1}
        for name, driver in self.defs.doc.drivers.items():
            first = asked_first.get(name)
            known = _about_people()[first] if first is not None else None
            every = f" in a {driver.every}" if driver.every else ""
            yield Question(
                name,
                known.ask
                if known is not None
                else f"{name.replace('_', ' ').capitalize()}{every}?",
                (known.why if known is not None else driver.description)
                or "A number of the load file that others are worked out from.",
                "number",
                short_number(driver.value),
            )
        for source, action in self.defs.doc.actions.items():
            for i, then in enumerate(action.then):
                yield Question(
                    f"{source}.then.{i}",
                    how_often(then.action, source, self.parts.names),
                    "It decides how much of the load goes on from there. Below 1 means only some "
                    "do, such as 0.1 for one in ten.",
                    "number",
                    short_number(then.times * then.share),
                )

    # -- what the load file is written from ------------------------------------------------------

    def names(self, answers: Mapping[str, str]) -> dict[str, str]:
        """Return the action each new worker gets, by the worker's key."""
        taken = set(self.defs.doc.actions) if self.defs is not None else set()
        out: dict[str, str] = {}
        for worker in self.new:
            verb = "use" if self.origin(worker, answers).value == PEOPLE else "run"
            name = unique(f"{verb}_{worker.key}", taken)
            taken.add(name)
            out[worker.key] = name
        return out

    def uses(self, worker: Worker, answers: Mapping[str, str]) -> tuple[Use, ...]:
        """Return what a worker uses: what the code shows, or what was answered."""
        if worker.uses:
            return worker.uses
        asked = next(iter(self._what_it_uses(worker)), None)
        if asked is None or self.origin(worker, answers).value == NOTHING:
            return ()
        given = answers.get(asked.key, asked.suggestion or "")
        keys = {part.strip() for part in given.split(",")}
        return tuple(
            Use(s, reads=True, writes=s.kind != "bucket" or not worker.open)
            for s in self.parts.stores
            if s.key in keys
        )

    def complete(self, answers: Mapping[str, str]) -> dict[str, str]:
        """Return the answers with the suggestion for every question that has none."""
        given = dict(answers)
        while missing := [q for q in self.questions(given) if q.key not in given]:
            given |= {q.key: q.suggestion or "" for q in missing}
        return given


def gaps(stack: ParsedStack, text: str | None) -> list[str]:
    """Return what is to fill in about a system: ``["how busy feed is"]``.

    Args:
        stack: The whole system.
        text: Its load file, or ``None`` without one.
    """
    try:
        return Plan(parts_of(stack), text).gaps()
    except StackweightError:
        return ["what the load says, because it has an error"]


def _carriers(origin: Origin) -> str:
    return join(dict.fromkeys(p.through.label for p in origin.parts if p.through is not None))


def _targets(value: object, key: str = "") -> Iterator[Any]:
    """Yield every target in a definition's data."""
    if isinstance(value, dict):
        if key in _TARGETS and "type" in value and "op" not in value:
            yield value
            return
        for name, inner in value.items():
            yield from _targets(inner, name)
    elif isinstance(value, list):
        for inner in value:
            yield from _targets(inner, "to" if key == "path" else key)
    elif isinstance(value, str) and (key in _TARGETS or key == "resource"):
        yield value


def cron_runs(worker: Worker) -> float | None:
    """Return the runs a month of a job that carries its own schedule, when it can be read."""
    schedules = [d.schedule for d in worker.deliveries if d.schedule and not d.pushed]
    return runs_per_month(schedules[0]) if schedules else None


def _about_people() -> list[Question]:
    return [
        Question(
            "users",
            "How many people use it?",
            "Everything else is counted for each of them, and the price and the limits are worked "
            "out for this many. You can look at any other number later.",
            "number",
            _USERS,
            gap="how many people use it",
        ),
        Question(
            "peak_factor",
            "How many times busier than average is the busiest hour?",
            "Limits are reached at the busiest time, while the price follows the average. Two to "
            "four is usual when most users are in one part of the world.",
            "number",
            _PEAK,
            gap="how busy the busiest hour is",
        ),
    ]
