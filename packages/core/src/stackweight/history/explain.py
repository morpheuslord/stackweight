"""Why two versions of a system cost and hold different amounts.

:func:`explain` starts from the earlier version and applies one cause at a time, measuring the
whole system after each. What each cause added is the difference between two whole systems, so
the steps add up to the difference between the totals to the last digit. First comes what no
one edited: a cost this release prices for the first time, the provider's prices, the load
definition. Then each edit in the code, with what moved because of it.

The same edits are walked in the same order whichever version comes first, so with the same
prices and load on both sides a comparison read backwards has the same steps with the other
sign.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Final, Literal

from stackweight.history.capacity import capacity_of, members_of, users_of
from stackweight.history.definition_diff import (
    changed_units,
    only_unit,
    said_load,
    scenario_changes,
    take_unit,
    unit_title,
    yaml_changes,
)
from stackweight.history.describe import Writer, own_addresses
from stackweight.history.edits import Both, Edit, EditKind, dependencies, find_edits
from stackweight.history.life import resource_history
from stackweight.history.measure import (
    Meter,
    State,
    costs_differ,
    limits_differ,
    lost_prices,
    minus,
    moves_between,
    state_of,
    total,
)
from stackweight.history.model import (
    AttributeChange,
    Capacity,
    Change,
    ChangeSide,
    DeploymentChange,
    LoadFix,
    LoadScene,
    Move,
    ResourceChange,
    Step,
)
from stackweight.history.plain import few, whole_users
from stackweight.history.scaling import scaling_changes
from stackweight.history.system import live_stack, short_names
from stackweight.history.version import Leg, Version
from stackweight.history.words import FRAMEWORK_NAMES, labels_of, money
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.rename import (
    address_renamer,
    compile_data,
    definition_data,
    rename_targets,
)
from stackweight.load.schema import DefinitionError
from stackweight.models.parsed_stack import Framework, ParsedStack
from stackweight.pricing.missing import MissingPrices
from stackweight.scenario.model import Scenario
from stackweight.timeline.names import base_of

__all__ = ["MOST_EDITS", "Version", "explain", "resource_history"]

MOST_EDITS: Final = 40
"""Edits priced one by one; more are grouped by module and deployment."""
_MOST_LOAD_KEYS: Final = 8
_MOST_FREE: Final = 12
"""Edits of things that cost nothing looked at one by one, when they do move something."""
ZERO: Final = Decimal(0)

PRICING: Final = "Discounts, commitments or credits changed"

type ProgressFn = Callable[[int, int], None]


def explain(
    before: Version,
    after: Version,
    *,
    same_inputs: bool = False,
    progress: ProgressFn | None = None,
) -> Change:
    """Return everything that differs between two versions, and why the total moved.

    Args:
        before: The version compared from.
        after: The version compared to.
        same_inputs: Price both sides with the later version's prices, load and scenario, so
            only edits in the code are left.
        progress: Called with ``(systems priced, systems in all)``.

    Raises:
        ScenarioError: When a scenario does not fit its own stack.
    """
    return _Explainer(before, after, same_inputs, progress).run()


def _same_scenario(a: Scenario, b: Scenario) -> bool:
    skip = {"name", "version", "is_baseline"}
    return a.model_dump(exclude=skip) == b.model_dump(exclude=skip)


def _fitting(scenario: Scenario, addresses: set[str], services: set[str]) -> Scenario:
    """Leave out what a scenario says about resources this system does not have."""
    bases = {a.rpartition("[")[0] for a in addresses if a.endswith("]")}

    def fits(address: str) -> bool:
        plain = address.partition("#")[0]
        return (
            plain in addresses
            or plain in bases
            or (plain.endswith("]") and plain.rpartition("[")[0] in bases)
            or plain in services
            or plain.startswith(("added.", "outside."))
        )

    if all(fits(a) for a in (*scenario.overrides, *scenario.toggles, *scenario.attribute_fills)):
        return scenario
    return scenario.model_copy(
        update={
            "overrides": {a: v for a, v in scenario.overrides.items() if fits(a)},
            "toggles": {a: v for a, v in scenario.toggles.items() if fits(a)},
            "attribute_fills": {a: v for a, v in scenario.attribute_fills.items() if fits(a)},
        }
    )


def _renamed_scenario(scenario: Scenario, names: Mapping[str, str]) -> Scenario:
    if not (scenario.overrides or scenario.toggles or scenario.attribute_fills):
        return scenario
    rename = address_renamer(names)
    return scenario.model_copy(
        update={
            "overrides": {rename(a): v for a, v in scenario.overrides.items()},
            "toggles": {rename(a): v for a, v in scenario.toggles.items()},
            "attribute_fills": {rename(a): v for a, v in scenario.attribute_fills.items()},
        }
    )


def _renamed_state(state: State, names: Mapping[str, str]) -> State:
    """Return a stored state under the later version's addresses."""
    changed = {a: b for a, b in names.items() if a != b}
    if not changed:
        return state
    rename = address_renamer(changed)
    return replace(
        state,
        costs={rename(a): v for a, v in state.costs.items()},
        lines={(rename(a), c): v for (a, c), v in state.lines.items()},
        unpriced={rename(a): v for a, v in state.unpriced.items()},
        partly=frozenset(rename(a) for a in state.partly),
        limits={
            (rename(a), limit): v.model_copy(
                update={"address": rename(a), "members": [rename(m) for m in v.members]}
            )
            for (a, limit), v in state.limits.items()
        },
    )


class _Explainer:
    """One comparison. The systems it prices all use the later version's addresses."""

    def __init__(
        self, before: Version, after: Version, same_inputs: bool, progress: ProgressFn | None
    ) -> None:
        self.old, self.new = before, after
        self.same = same_inputs
        self.progress = progress
        self.both = Both.of(live_stack(before.stack), live_stack(after.stack))
        self.renames = {a: b for a, b in self.both.names.items() if a != b}
        self.after_live = live_stack(after.stack)
        self.meter = Meter(after.evaluator)
        self.done, self.todo = 0, 4
        side_before, side_after = self.both.before.resources, self.both.after.resources
        everything = {**side_before, **side_after}
        self.labels = labels_of(everything.values())
        self.grouped = False
        self.legs: list[Leg] = []

    # -- measuring -----------------------------------------------------------------------------

    def _tick(self) -> None:
        self.done += 1
        if self.progress is not None:
            self.progress(min(self.done, self.todo), self.todo)

    def _measure(
        self,
        stack: ParsedStack,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        meter: Meter | None = None,
    ) -> State:
        services = (
            {f"service.{n}" for n in definitions.doc.services} if definitions is not None else set()
        )
        fitted = _fitting(scenario, {r.address for r in stack.resources}, services)
        found = (meter or self.meter).measure(stack, fitted, definitions)
        self._tick()
        return found

    # -- the walk ------------------------------------------------------------------------------

    def run(self) -> Change:
        """Walk from the earlier version to the later one and describe the way."""
        start = self.both.with_applied(set())
        scenario, definitions = self._start_inputs()
        if self.same:
            first = self._measure(start, scenario, definitions)
            here = first
        else:
            first, here = self._not_code(start, scenario, definitions)
        end_defs, literal = self._end_definitions(definitions)
        if not self.same:
            here, definitions = self._load_legs(start, here, scenario, definitions, end_defs)
        target = self.new.scenario
        end = self._measure(self.after_live, target, end_defs)
        self._edit_legs(here, end, target, end_defs)
        last = end
        if literal is not None:
            last = self._measure(self.after_live, target, literal)
            if costs_differ(end, last) or limits_differ(end, last):
                title = "The load definition names addresses that are gone"
                why = (
                    "Resources have other addresses now, and the definition still has the old ones"
                )
                self.legs.append(Leg("load", end, last, title=title, why=why))
        if not self.same and self.new.evaluation is not None:
            stored = state_of(self.new.evaluation, last.peak, last.resources)
            self._priced_leg(last, stored)
            last = stored
        return self._describe(first, last)

    def _start_inputs(self) -> tuple[Scenario, CompiledDefinitions | None]:
        if self.same:
            defs = self.new.definitions
            mapped = self._mapped(defs) if self._says_same(defs) else defs
            return self.new.scenario, mapped
        scenario = _renamed_scenario(self.old.scenario, self.renames)
        return scenario, self._mapped(self.old.definitions)

    def _mapped(self, definitions: CompiledDefinitions | None) -> CompiledDefinitions | None:
        if definitions is None or not self.renames:
            return definitions
        # A load definition may leave the deployment out, which only the earlier system can tell.
        short = short_names(self.old.stack) if len(self.old.stack.deployments) > 1 else {}
        written = {s: self.renames[full] for s, full in short.items() if full in self.renames}
        return rename_targets(definitions, written | self.renames)

    def _says_same(self, definitions: CompiledDefinitions | None) -> bool:
        old = self.old.definitions
        return definitions is not None and old is not None and old.source == definitions.source

    def _end_definitions(
        self, start: CompiledDefinitions | None
    ) -> tuple[CompiledDefinitions | None, CompiledDefinitions | None]:
        """Return the later definition to walk with, and as it is written when that differs.

        A definition nobody edited still names the earlier addresses. The walk reads it with
        the new names, so each edit is priced under the load it had; what the stale names lose
        is a step of its own at the end.
        """
        defs = self.new.definitions
        if not self._says_same(defs) or start is defs or start is None or defs is None:
            return defs, None
        if definition_data(start) == definition_data(defs) and start.doc == defs.doc:
            return defs, None
        return start, defs

    def _not_code(
        self, start: ParsedStack, scenario: Scenario, definitions: CompiledDefinitions | None
    ) -> tuple[State, State]:
        """Apply what changed around the code: this release's own prices, then the provider's."""
        same_prices = self.old.evaluator is self.new.evaluator
        meter = self.meter if same_prices else Meter(self.old.evaluator)
        here = self._measure(start, scenario, definitions, meter)
        first = here
        if self.old.evaluation is not None:
            stored = state_of(self.old.evaluation, here.peak, here.resources)
            first = _renamed_state(stored, self.renames)
            self._priced_leg(first, here)
        if same_prices:
            return first, here
        there = self._measure(start, scenario, definitions)
        if costs_differ(here, there):
            self.legs.append(Leg("price", here, there))
        return first, there

    def _priced_leg(self, before: State, after: State) -> None:
        if costs_differ(before, after):
            self.legs.append(Leg("priced", before, after))

    # -- load ----------------------------------------------------------------------------------

    def _load_legs(
        self,
        start: ParsedStack,
        here: State,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        target: CompiledDefinitions | None,
    ) -> tuple[State, CompiledDefinitions | None]:
        """Apply new discounts, changed keys of the load definition, then other settings."""
        if scenario.pricing != self.new.scenario.pricing:
            agreed = scenario.model_copy(update={"pricing": self.new.scenario.pricing})
            there = self._measure(start, agreed, definitions)
            changes = scenario_changes(scenario, agreed)
            leg = Leg("price", here, there, title=PRICING, why=said_load(changes),
                      attributes=changes)  # fmt: skip
            self.legs.append(leg)
            here, scenario = there, agreed
        for title, why, step, changes in self._load_changes(definitions, target):
            there = self._measure(start, scenario, step)
            leg = Leg("load", here, there, title=title, why=why, attributes=changes)
            self.legs.append(leg)
            here, definitions = there, step
        if not _same_scenario(scenario, self.new.scenario):
            there = self._measure(start, self.new.scenario, definitions)
            changes = scenario_changes(scenario, self.new.scenario)
            why = said_load(changes) or "The scenario has other settings"
            leg = Leg("load", here, there, title="Scenario", why=why, attributes=changes)
            self.legs.append(leg)
            here = there
        return here, definitions

    def _load_changes(
        self, start: CompiledDefinitions | None, end: CompiledDefinitions | None
    ) -> Sequence[tuple[str, str, CompiledDefinitions | None, list[AttributeChange]]]:
        if start is end or (start is not None and end is not None and start.doc == end.doc):
            return []
        if start is None or end is None:
            title = "Load definition added" if start is None else "Load definition removed"
            return [(title, title, end, [])]
        a, b = definition_data(start), definition_data(end)
        units = changed_units(a, b)
        whole = yaml_changes(a, b)
        one = [("Load definition", said_load(whole), end, whole)]
        if len(units) <= 1 or len(units) > _MOST_LOAD_KEYS:
            return one
        out = []
        for i, unit in enumerate(units):
            changes = yaml_changes(only_unit(a, unit), only_unit(b, unit))
            take_unit(a, b, unit)
            try:
                compiled = end if i == len(units) - 1 else compile_data(a)
            except DefinitionError:
                return one  # two keys that only fit together
            why = said_load(changes)
            out.append((unit_title(unit, changes), why, compiled, changes))
        return out

    # -- edits ---------------------------------------------------------------------------------

    def _edit_legs(
        self,
        start: State,
        end: State,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
    ) -> None:
        catalog = self.new.evaluator.catalog

        # The parts of which some limit takes another amount than before, each member by name.
        refilled = {
            name
            for limit_key in start.limits.keys() | end.limits.keys()
            if (old.capacity if (old := start.limits.get(limit_key)) else None)
            != (new.capacity if (new := end.limits.get(limit_key)) else None)
            for limit in (old, new)
            if limit is not None
            for name in (limit.address, *limit.members)
        }

        def moved(address: str) -> bool:
            return start.costs.get(address, ZERO) != end.costs.get(address, ZERO) or any(
                at in (address, address.rpartition("[")[0]) for at in refilled
            )

        edits = find_edits(self.both, catalog, moved, _teams(start, end))
        if not edits:
            if costs_differ(start, end) or limits_differ(start, end):
                self.legs.append(Leg("edit", start, end, title="Written differently"))
            return
        # Which end the walk starts from depends on the two systems only, not on which of them
        # was asked for first; so a comparison and its reverse visit the same systems.
        flip = _heavier(start, end, self.old.stack, self.new.stack)
        groups = self._ordered(edits, start, end, flip)
        self.todo = self.done + len(groups)
        states = [end if flip else start]
        applied: set[str] = set()
        everything = {a for e in edits for a in e.addresses}
        done: list[list[Edit]] = []

        def walk(group: list[Edit], known: State | None) -> None:
            nonlocal applied
            here = applied | {a for e in group for a in e.addresses}
            if known is None:
                chosen = everything - here if flip else here
                known = self._measure(self.both.with_applied(chosen), scenario, definitions)
            if not self.grouped and 1 < len(group) <= _MOST_FREE and _differ(states[-1], known):
                # One of these free things decides what others cost, so they are told apart.
                order = [group[i] for i in self._order(group, [ZERO] * len(group), flip)]
                self.todo += len(order) - 1
                for edit in order[:-1]:
                    walk([edit], None)
                group = order[-1:]
            applied = here
            states.append(known)
            done.append(group)

        for group in groups[:-1]:
            walk(group, None)
        walk(groups[-1], start if flip else end)
        legs = [Leg("edit", states[i], states[i + 1], edits=group) for i, group in enumerate(done)]
        if flip:
            legs = [replace(g, before=g.after, after=g.before) for g in reversed(legs)]
        self.legs.extend(legs)

    def _ordered(self, edits: list[Edit], start: State, end: State, flip: bool) -> list[list[Edit]]:
        """Return the edits in the order they are applied, some of them together."""

        def size(edit: Edit) -> Decimal:
            return abs(
                minus(
                    total(end.costs.get(a, ZERO) for a in self._with_derived(edit, end)),
                    total(start.costs.get(a, ZERO) for a in self._with_derived(edit, start)),
                )
            )

        def quiet(edit: Edit) -> bool:
            known = {*start.costs, *end.costs, *start.unpriced, *end.unpriced}
            return (
                not any(a in known for s in (start, end) for a in self._with_derived(edit, s))
                and edit.resource.type not in _STEERS
            )

        free = [e for e in edits if quiet(e)]
        rest = [e for e in edits if not quiet(e)]
        if len(rest) + min(len(free), 1) > MOST_EDITS:
            self.grouped = True
            return self._in_groups(edits)
        ordered = [[rest[i]] for i in self._order(rest, [size(e) for e in rest], flip)]
        if not free:
            return ordered
        gone = [e for e in free if (e.kind == "remove") != flip]
        come = [e for e in free if (e.kind == "remove") == flip]
        return [*([come] if come else []), *ordered, *([gone] if gone else [])]

    def _order(self, edits: list[Edit], sizes: list[Decimal], flip: bool) -> list[int]:
        """Order by what needs what, the largest first among those that are free to go."""
        first: dict[int, set[int]] = {i: set() for i in range(len(edits))}
        for a, b in dependencies(self.both, edits):
            if flip:
                a, b = b, a  # walked the other way, what was last is first
            first[b].add(a)
        names = [_neutral_name(e, self.both) for e in edits]
        rank = sorted(range(len(edits)), key=lambda i: (-sizes[i], names[i]))
        out: list[int] = []
        left = set(rank)
        while left:
            ready = [i for i in rank if i in left and not first[i] & left]
            chosen = ready[0] if ready else next(i for i in rank if i in left)
            out.append(chosen)
            left.discard(chosen)
        return out

    def _in_groups(self, edits: list[Edit]) -> list[list[Edit]]:
        """Put many edits together by deployment and module, or by kind of resource."""

        def module(edit: Edit) -> tuple[str, str]:
            address = edit.resource.address
            head, found, rest = address.partition("module.")
            name = head + found + rest.partition(".")[0] if found else ""
            return edit.resource.deployment or "", name or edit.resource.type

        def deployment(edit: Edit) -> tuple[str, str]:
            return edit.resource.deployment or "", ""

        for key in (module, deployment):
            groups: dict[tuple[str, str], list[Edit]] = {}
            for edit in edits:
                groups.setdefault(key(edit), []).append(edit)
            if len(groups) <= MOST_EDITS:
                break
        return [groups[k] for k in sorted(groups)]

    def _with_derived(self, edit: Edit, state: State) -> set[str]:
        return own_addresses(edit.addresses, state)

    # -- describing ----------------------------------------------------------------------------

    def _describe(self, first: State, last: State) -> Change:
        users = self._users()
        bare = frozenset(first.unpriced) | frozenset(last.unpriced)
        writer = Writer(self.labels, users, grouped=self.grouped, bare=bare)
        for leg in self.legs:
            writer.leg(leg)
        delta = minus(last.total, first.total)
        without = {a.partition("#")[0] for a, _ in lost_prices(first, last)}
        lost = [self.labels.get(a, a) for a in sorted(without)]
        unknown = self._not_known(first, last, without)
        resources = self._resources(first, last, writer.on)
        deployments = self._deployments(first, last)
        scene = self._scene(first, last, writer.fixes, users)
        differ, renamed = sum(r.status != "same" for r in resources), self.both.matching.renamed
        return Change(
            before=_side(first, self.old.stack),
            after=_side(last, self.new.stack),
            delta_usd=delta,
            same_inputs=self.same,
            steps=writer.steps,
            resources=resources,
            deployments=deployments,
            scenes=[scene] if scene is not None else [],
            scaling=scaling_changes(
                first.scaling(),
                last.scaling(),
                self.labels,
                (
                    frozenset(self.both.before.resources),
                    frozenset(self.both.after.resources),
                ),
            ),
            match=Move(
                matched=len(self.both.matching.pairs),
                renamed=renamed,
                only_before=len(self.both.matching.removed),
                only_after=len(self.both.matching.added),
            ),
            summary=_summary(writer.steps, scene, deployments, lost, unknown, differ, renamed),
            lost_price=lost,
            not_known=unknown,
            missing_prices=self._missing_prices(first, last),
            grouped=self.grouped,
        )

    def _not_known(self, first: State, last: State, lost: Collection[str]) -> list[str]:
        """Name what differs and has no price, so that the difference lacks it.

        What is priced but for a part, such as a server whose log volume nobody gave, is named only
        when that part is all that differs.
        """
        edited = {a for leg in self.legs for e in leg.edits for a in e.addresses}
        old, new = (s.unpriced.keys() - s.partly for s in (first, last))
        found = (old ^ new) | (edited & (old | new))
        if not found and not minus(last.total, first.total):
            found = {address for address, _ in first.gaps.keys() ^ last.gaps.keys()}
        found = {a.partition("#")[0] for a in found}
        names = [self.labels.get(a, a) for a in sorted(found - set(lost))]
        return list(dict.fromkeys([*names, *(x for x in last.left_out if x not in first.left_out)]))

    def _missing_prices(self, first: State, last: State) -> list[MissingPrices]:
        """Return the services without prices of either side, the later side's count first."""
        found: dict[tuple[str, str | None], MissingPrices] = {}
        for state, version in ((last, self.new), (first, self.old)):
            reasons = [
                (state.resources[a].provider, why)
                for (a, _), why in state.gaps.items()
                if a in state.resources
            ]
            for item in version.evaluator.missing_prices(reasons):
                found.setdefault((item.provider, item.service), item)
        return list(found.values())

    def _users(self) -> tuple[float | None, float | None]:
        new = users_of(self.new.definitions, self.new.scenario.load_inputs)
        if self.same:
            return new, new
        return users_of(self.old.definitions, self.old.scenario.load_inputs), new

    def _scene(
        self,
        first: State,
        last: State,
        fixes: list[LoadFix],
        users: tuple[float | None, float | None],
    ) -> LoadScene | None:
        if first.load is None and last.load is None:
            return None
        old = self.new if self.same else self.old
        return LoadScene(
            name=self.new.scenario.name,
            before=_capacity(first, old, users[0], self.labels),
            after=_capacity(last, self.new, users[1], self.labels),
            fixes=fixes,
            day=_day_of(self.new, last.peak) or _day_of(old, first.peak),
        )

    def _resources(
        self, first: State, last: State, by_address: Mapping[str, list[str]]
    ) -> list[ResourceChange]:
        """Return every resource whose cost, settings or address differ.

        The largest difference comes first. A resource that only has another address now is
        ``same``: without it, nobody could follow the resource from one version to the next.
        """
        back = {b: a for a, b in self.both.names.items()}
        edited = {a: e for leg in self.legs for e in leg.edits for a in e.addresses}
        moved = moves_between(first, last)
        catalog = self.new.evaluator.catalog
        out: list[ResourceChange] = []
        for address in sorted(self.both.addresses | moved.keys()):
            old = self.both.before.resources.get(address)
            new = self.both.after.resources.get(address)
            resource = new or old or last.resources.get(address) or first.resources.get(address)
            if resource is None:
                continue  # an account-wide charge; its steps say what it is
            edit = edited.get(address)
            earlier = back.get(address, address)
            status: Literal["added", "removed", "changed", "follows", "same"]
            if edit is not None and edit.kind != "change":
                status = "added" if edit.kind == "add" else "removed"
            elif edit is not None:
                status = "changed"
            elif address in moved or address in by_address:
                status = "follows"
            elif earlier != address and old is not None and new is not None:
                status = "same"
            else:
                continue
            settings: list[AttributeChange] = []
            if edit is not None and old is not None and new is not None:
                many = len(edit.addresses) > 1 and address not in self.both.crossed
                settings = self.both.changes(address, catalog) if many else edit.attributes
            out.append(
                ResourceChange(
                    address=address,
                    before_address=earlier if earlier != address and old is not None else None,
                    label=self.labels.get(address, address),
                    type=resource.type,
                    provider=resource.provider,
                    deployment=resource.deployment,
                    status=status,
                    before_usd=_cost(first, address, there=old is not None or new is None),
                    after_usd=_cost(last, address, there=new is not None or old is None),
                    attributes=settings,
                    steps=by_address.get(address, []),
                )
            )
        out.sort(key=lambda r: (-abs(minus(r.after_usd or ZERO, r.before_usd or ZERO)), r.address))
        return out

    def _deployments(self, first: State, last: State) -> list[DeploymentChange]:
        sides = (
            {d.name: d for d in self.old.stack.deployments},
            {d.name: d for d in self.new.stack.deployments},
        )
        kinds = {r.deployment for leg in self.legs for e in leg.edits for r in (e.resource,)}
        out = []
        for name in dict.fromkeys((*sides[1], *sides[0])):
            old, new = sides[0].get(name), sides[1].get(name)
            before = _sum_of(first, name, alone=len(sides[0]) == 1) if old is not None else None
            after = _sum_of(last, name, alone=len(sides[1]) == 1) if new is not None else None
            status: Literal["added", "removed", "changed", "same"]
            if old is None:
                status = "added"
            elif new is None:
                status = "removed"
            else:
                changed = before != after or old.framework != new.framework or name in kinds
                status = "changed" if changed else "same"
            out.append(
                DeploymentChange(
                    name=name,
                    status=status,
                    framework_before=old.framework if old is not None else None,
                    framework_after=new.framework if new is not None else None,
                    before_usd=before,
                    after_usd=after,
                )
            )
        return out


def _differ(before: State, after: State) -> bool:
    return costs_differ(before, after) or limits_differ(before, after)


_STEERS: Final = frozenset(
    {"aws_route", "aws_route_table", "aws_route_table_association", "aws_launch_template"}
    | {"aws_launch_configuration", "aws_ecs_task_definition", "google_compute_instance_template"}
)
"""Free resources that decide where traffic goes or what others cost, so an edit to one is
looked at by itself."""


def _teams(start: State, end: State) -> Callable[[EditKind, str], object]:
    """Return what tells the servers apart that share one job, on either side.

    Servers written one by one that share the work are one group, like those of one block with a
    count. The same change made to all of them is then one edit, applied to all at once: half way
    through, a group of unlike servers would show limits that neither version has.
    """
    old, new = (
        {member: u.address for u in state.limits.values() for member in members_of(u)}
        for state in (start, end)
    )

    def team(kind: EditKind, address: str) -> object:
        base = base_of(address)
        # A side without any limit of it says nothing: its size may not be known there.
        before, after = old.get(base), new.get(base)
        if kind != "change":
            return (after if kind == "add" else before) or base
        return (before, after) if before or after else base

    return team


def _heavier(start: State, end: State, before: ParsedStack, after: ParsedStack) -> bool:
    """Whether the walk goes from the later version to the earlier one.

    It looks at the two systems as they were written, so the answer turns round with them.
    """
    if start.total != end.total:
        return start.total > end.total
    old, new = ({r.address: r for r in side.resources} for side in (before, after))
    if len(old) != len(new):
        return len(old) > len(new)
    texts = [
        sorted(
            (repr(sorted((k, repr(v.value)) for k, v in r.attributes.items())), a)
            for a, r in side.items()
            if other.get(a) != r
        )
        for side, other in ((old, new), (new, old))
    ]
    return texts[0] > texts[1]


def _neutral_name(edit: Edit, both: Both) -> str:
    """Return a name for an edit that is the same whichever version comes first."""
    back = {b: a for a, b in both.names.items() if a != b}
    first = edit.addresses[0]
    return min(first, back.get(first, first))


def _cost(state: State, address: str, *, there: bool) -> Decimal | None:
    if address in state.costs:
        return state.costs[address]
    return None if address in state.unpriced or not there else ZERO


def _side(state: State, stack: ParsedStack) -> ChangeSide:
    live = live_stack(stack)
    labels = labels_of(state.resources[a] for a in state.unpriced if a in state.resources)
    frameworks: list[Framework] = list(
        dict.fromkeys(d.framework for d in live.deployments)
    ) or list(live.frameworks)
    return ChangeSide(
        total_usd=state.total,
        coverage=state.coverage,
        resources=sum(r.mode == "managed" for r in live.resources),
        unpriced=[labels.get(a, a) for a in sorted(state.unpriced)],
        partly_priced=[labels.get(a, a) for a in sorted(state.partly)],
        left_out=list(state.left_out),
        frameworks=frameworks,
    )


def _sum_of(state: State, deployment: str, *, alone: bool) -> Decimal:
    """Return what one deployment costs; a system of one deployment is the whole of it."""
    if alone:
        return state.total
    out = []
    for address, usd in state.costs.items():
        resource = state.resources.get(address)
        if "#" in address and (resource is None or resource.deployment is None):
            resource = state.resources.get(address.partition("#")[0])  # a part, such as its nodes
        if resource is not None and resource.deployment == deployment:
            out.append(usd)
    return total(out)


def _profile(version: Version) -> list[float] | None:
    """Return the 24 hourly multipliers of average load, when somebody gave them."""
    doc = version.definitions.doc if version.definitions is not None else None
    given = version.scenario.load_inputs.time_profile
    profile = given or (doc.time_profile if doc is not None else None)
    return list(profile) if profile is not None else None


def _day_of(version: Version, peak: float) -> list[float]:
    return [hour / peak for hour in _profile(version) or []] if peak > 0 else []


def _capacity(
    state: State, version: Version, users: float | None, labels: Mapping[str, str]
) -> Capacity:
    return capacity_of(state, users, _profile(version), labels)


def _summary(
    steps: list[Step],
    scene: LoadScene | None,
    deployments: list[DeploymentChange],
    lost: Sequence[str],
    unknown: Sequence[str],
    differ: int,
    renamed: int,
) -> str:
    """Return a few sentences: the largest rise and saving, and what the system holds now.

    ``differ`` counts the resources that are not the same. Those that cost nothing and change
    nothing else have no step. ``renamed`` counts those that only have another address.
    """
    out = [
        f"{d.name} is written in {FRAMEWORK_NAMES[d.framework_after]} now, "
        f"not in {FRAMEWORK_NAMES[d.framework_before]}."
        for d in deployments
        if d.framework_before is not None
        and d.framework_after is not None
        and d.framework_before != d.framework_after
    ]
    quiet = not steps and not unknown
    if quiet and differ:
        what = "1 resource differs" if differ == 1 else f"{differ} resources differ"
        out.append(f"{what}, at the same price.")
    elif quiet and renamed and not out:
        what = "1 resource" if renamed == 1 else f"{renamed} resources"
        return f"Nothing differs but the address of {what}."
    elif quiet:
        return " ".join([*out, "Nothing else differs." if out else _NOTHING])
    code = [s for s in steps if s.kind in ("add", "remove", "change") and s.usd]
    pool = [s for s in code or [s for s in steps if s.usd] if not s.lost_price]
    rises = [s for s in pool if s.usd is not None and s.usd > 0]
    savings = [s for s in pool if s.usd is not None and s.usd < 0]
    if rises:
        most = max(rises, key=lambda s: s.usd or ZERO)
        out.append(f"The largest rise is {most.label} ({money(most.usd, signed=True)}).")
    if savings:
        most = min(savings, key=lambda s: s.usd or ZERO)
        out.append(f"The largest saving is {most.label} ({money(most.usd, signed=True)}).")
    if lost:
        what = "has no known price" if len(lost) == 1 else "have no known price"
        out.append(f"{few(lost)} {what} any more, so the new total leaves out what they cost.")
    if unknown:
        what = "has no known price" if len(unknown) == 1 else "have no known price"
        moved = rises or savings or lost
        so = "the difference leaves out" if moved else "nobody can say"
        out.append(f"{few(unknown)} {what}, so {so} what that costs.")
    elif not rises and not savings and not lost and not quiet:
        out.append("The price is the same.")
    first = [s for s in steps if s.kind == "priced" and s.usd]
    if first:
        out.append(
            f"{money(total(s.usd for s in first if s.usd is not None))} of the difference is not "
            "new spending: this release prices it for the first time."
        )
    if scene is not None:
        held = scene.before.holds_users, scene.after.holds_users
        if held[0] is not None and held[1] is not None:
            was, now = whole_users(held[0]), whole_users(held[1])
            if was != now:
                way = "up" if now > was else "down"
                out.append(f"The system now holds up to {now:,} users, {way} from {was:,}.")
    return " ".join(out)


_NOTHING: Final = "Nothing differs between these two versions."
