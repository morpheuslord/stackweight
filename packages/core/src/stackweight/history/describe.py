"""Turning the legs of a comparison into steps and load fixes, in plain words."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any, Final

from stackweight.history.capacity import fix_of
from stackweight.history.definition_diff import said
from stackweight.history.edits import Edit
from stackweight.history.measure import (
    Line,
    LineKey,
    State,
    limits_differ,
    lost_prices,
    minus,
    moves_between,
    total,
)
from stackweight.history.model import LoadFix, Step, StepKind
from stackweight.history.version import Leg
from stackweight.history.words import (
    component_words,
    count_word,
    follow_title,
    join,
    money,
    noun_of,
    number,
    price_title,
    setting_words,
    size_of,
)
from stackweight.models.resource import Resource
from stackweight.timeline.names import base_of, group_words

__all__ = ["Writer", "own_addresses"]

_NOISE: Final = Decimal("0.005")
"""A knock-on effect under half a cent is shown together with the others."""
ZERO: Final = Decimal(0)


def own_addresses(addresses: Sequence[str], state: State) -> set[str]:
    """Return the addresses and the nodes derived from them (``x#standby``)."""
    own = set(addresses)
    return own | {a for a in (*state.costs, *state.unpriced) if a.partition("#")[0] in own}


class Writer:
    """Turns legs into steps and load fixes."""

    def __init__(
        self,
        labels: Mapping[str, str],
        users: tuple[float | None, float | None],
        *,
        grouped: bool,
        bare: frozenset[str] = frozenset(),
    ) -> None:
        """Write with ``labels``, for systems asked to hold ``users`` before and after.

        ``grouped`` says that a step may stand for many edits. ``bare`` are the addresses
        without a price in the first or the last system.
        """
        self.labels = labels
        self.users_before, self.users_after = users
        self.grouped = grouped
        self.bare = bare
        self.steps: list[Step] = []
        self.fixes: list[LoadFix] = []
        self.on: dict[str, list[str]] = {}

    def _step(self, on: Iterable[str] = (), **values: Any) -> Step:  # noqa: ANN401
        """Add a step; ``on`` names the resources it stands for when they are several."""
        step = Step(id=f"s{len(self.steps) + 1}", **values)
        self.steps.append(step)
        for address in on or ([step.address] if step.address is not None else []):
            self.on.setdefault(address, []).append(step.id)
        return step

    def _label(self, address: str) -> str:
        return self.labels.get(address) or self.labels.get(address.partition("#")[0], address)

    def leg(self, leg: Leg) -> None:
        """Describe one leg."""
        if leg.kind == "edit":
            self._edits(leg)
            return
        start = len(self.steps)
        moves = moves_between(leg.before, leg.after)
        if leg.kind == "load":
            self._loads(leg, moves)
        elif leg.title:
            self._step(
                [a for a, _ in _by_size(moves)],
                kind="price", address=None, label="discounts", title=leg.title, why=leg.why,
                usd=total(moves.values()), attributes=leg.attributes, count=max(len(moves), 1),
            )  # fmt: skip
        else:
            self._prices(leg, moves)
        if leg.kind == "load":
            step = self.steps[start].id if len(self.steps) > start else None
            self._fix(leg, step, leg.title, leg.why, total(moves.values()))

    def _fix(self, leg: Leg, step: str | None, title: str, why: str, usd: Decimal | None) -> None:
        users = (
            (self.users_before, self.users_after)
            if leg.kind == "load"
            else (self.users_after, self.users_after)
        )
        found = fix_of(leg.before, leg.after, users, self.labels, step, title, why, usd)
        if found is not None:
            self.fixes.append(found)

    def _resource(self, address: str, leg: Leg) -> Resource | None:
        for state in (leg.after, leg.before):
            found = state.resources.get(address)
            if found is not None:
                return found
        return None

    def _place(self, address: str, leg: Leg) -> dict[str, Any]:
        """Return the fields of a step that say where a resource is."""
        resource = self._resource(address, leg)
        if resource is None:
            return {"address": None, "label": _account_label(address, leg)}
        origin = resource.source_ref
        return {
            "address": address,
            "label": self._label(address),
            "deployment": resource.deployment,
            "file": origin.file if origin is not None else None,
            "line": origin.line if origin is not None else None,
        }

    def _loads(self, leg: Leg, moves: dict[str, Decimal]) -> None:
        if not moves:
            if leg.attributes or leg.title:
                self._step(
                    kind="load", address=None, label="load definition", title=leg.title,
                    why=leg.why, usd=ZERO, attributes=leg.attributes,
                )  # fmt: skip
            return
        big, small = _split_small(moves)
        for members, component, usd in self._alike(big, leg):
            place = self._places(members, leg)
            self._step(
                members,
                kind="load", title=self._moved(members, leg, component, usd), why=leg.why,
                usd=usd, attributes=leg.attributes, count=len(members), **place,
            )  # fmt: skip
        self._rest(small, "load", leg.why)

    def _alike(
        self, moves: Sequence[tuple[str, Decimal]], leg: Leg
    ) -> list[tuple[list[str], str, Decimal]]:
        """Put resources of one group whose cost moved for one reason together."""
        groups: dict[tuple[str, str, bool], list[tuple[str, Decimal]]] = {}
        for address, usd in moves:
            component = _main_component(leg.before, leg.after, address)
            base = address.partition("#")[0].partition("[")[0]
            groups.setdefault((base, component, usd > 0), []).append((address, usd))
        found = [
            ([a for a, _ in members], key[1], total(u for _, u in members))
            for key, members in groups.items()
        ]
        return sorted(found, key=lambda f: (-abs(f[2]), f[0]))

    def _places(self, addresses: list[str], leg: Leg) -> dict[str, Any]:
        """Return where one resource is, or what to call several alike."""
        place = self._place(addresses[0], leg)
        if len(addresses) > 1:
            place["label"] = self._several(addresses, leg)
        return place

    def _moved(self, addresses: list[str], leg: Leg, component: str, usd: Decimal) -> str:
        label = self._places(addresses, leg)["label"]
        many = len(addresses) > 1
        if _same_amount(leg, addresses, component):
            cost = "cost" if many else "costs"
            return f"{label} {cost} {'more' if usd > 0 else 'less'}"
        return follow_title(label, component, usd, many=many)

    def _several(self, addresses: Sequence[str], leg: Leg) -> str:
        resource = self._resource(addresses[0], leg)
        home = resource.deployment if resource is not None else None
        label = self._label(addresses[0])
        where = f" in {home}" if home and label.endswith(f" in {home}") else ""
        name = re.sub(r"[- ]\d+$", "", label.removesuffix(where))
        noun = noun_of(resource.type) if resource is not None else "resource"
        noun = "" if name.endswith((noun, noun + "s")) else f" {noun}"
        plural = "" if (name + noun).endswith("s") else "s"
        return f"{len(addresses)} {name}{noun}{plural}{where}"

    def _rest(
        self, small: list[tuple[str, Decimal]], kind: StepKind, why: str, cause: str | None = None
    ) -> None:
        if small:
            self._step(
                [a for a, _ in small],
                kind=kind, address=None, label="small changes",
                title="Changes of less than a cent", why=why,
                usd=total(u for _, u in small), caused_by=cause, count=len(small),
            )  # fmt: skip

    def _prices(self, leg: Leg, moves: dict[str, Decimal]) -> None:
        """Describe money that moved though the system did not, like changes together."""
        groups: dict[tuple[str, str, str], list[tuple[str, Decimal]]] = {}
        for address, usd in _by_size(moves):
            resource = self._resource(address, leg)
            component = _main_component(leg.before, leg.after, address)
            first = address in leg.before.unpriced and address not in leg.after.unpriced
            kind = "priced" if leg.kind == "priced" or first else "price"
            kind_of = resource.type if resource is not None else address
            groups.setdefault((kind, kind_of, component), []).append((address, usd))
        for (kind, kind_of, component), members in groups.items():
            address = members[0][0]
            usd = total(u for _, u in members)
            place = self._place(address, leg)
            many = len(members) > 1
            what = f"{count_word(len(members), noun_of(kind_of))}" if many else place["label"]
            if many:
                place |= {"label": what, "file": None, "line": None}
            else:
                what = place["label"]
            if kind == "priced":
                new = address in leg.before.unpriced
                title = (
                    f"{what} {'were' if many else 'was'} always there"
                    if new
                    else (f"{what} priced again")
                )
                why = (
                    "No price was known before, so the old total left it out"
                    if new
                    else "This release works out the cost more closely"
                )
            else:
                title = price_title(what, usd)
                why = _price_why(leg, address, component)
            on = [a for a, _ in members]
            self._step(on, kind=kind, title=title, why=why, usd=usd, count=len(members), **place)

    def _edits(self, leg: Leg) -> None:
        moves = moves_between(leg.before, leg.after)
        if len(leg.edits) > 1 or not leg.edits:
            self._together(leg, moves)
            return
        edit = leg.edits[0]
        own = own_addresses(edit.addresses, leg.before) | own_addresses(edit.addresses, leg.after)
        mine = total(moves.pop(a) for a in sorted(own & moves.keys()))
        unpriced = [
            a for a in own & self.bare if a in leg.after.unpriced or a in leg.before.unpriced
        ]
        usd = None if unpriced and not mine else mine
        title, why = self._edit_words(edit, leg, mine)
        place = self._place(edit.addresses[0], leg)
        if edit.attributes and edit.attributes[0].file is not None:
            place |= {"file": edit.attributes[0].file, "line": edit.attributes[0].line}
        if len({base_of(a) for a in edit.addresses}) > 1:
            place["label"] = self._names(edit, leg)
        step = self._step(
            edit.addresses,
            kind=edit.kind, title=title, why=why, usd=usd, attributes=edit.attributes,
            count=len(edit.addresses), lost_price=bool(self._lost(edit.addresses, leg)), **place,
        )  # fmt: skip
        self._follows(leg, moves, step)
        self._fix(leg, step.id, title, why, minus(leg.after.total, leg.before.total))

    def _names(self, edit: Edit, leg: Leg) -> str:
        """Return what to call the resources of an edit."""
        first = self._label(edit.addresses[0])
        if len(edit.addresses) <= 3:
            return join(self._label(a) for a in edit.addresses)
        if len({base_of(a) for a in edit.addresses}) > 3:
            return group_words(edit.addresses[0], edit.addresses, first)
        return self._several(edit.addresses, leg)

    def _edit_words(self, edit: Edit, leg: Leg, usd: Decimal) -> tuple[str, str]:
        label = self._names(edit, leg)
        if edit.kind != "change":
            done = "added" if edit.kind == "add" else "removed"
            state = leg.after if edit.kind == "add" else leg.before
            # Half way, a pod may have no node yet. Only what stays without a price is said.
            bare = [a for a in edit.addresses if a in state.unpriced and a in self.bare]
            reason = state.unpriced[bare[0]] if bare else None
            why = size_of(edit.resource)
            if reason is not None and not usd:
                why = f"{why}. No price for it: {reason.partition(': ')[2] or reason}"
            return f"{label} {done}", why
        changes = [(c.name, c.before, c.after) for c in edit.attributes]
        why = "; ".join(said(c) for c in edit.attributes[:3])
        if len(changes) > 3:
            why += f"; and {len(changes) - 3} more"
        if own := self._lost(edit.addresses, leg):
            gone = total(leg.before.lines[key].usd for key in own)
            why += (
                f". The new setting has no known price, so the {money(gone)} it cost is out of "
                "the total. That is not a saving"
            )
            return setting_words(label, changes, None), why
        if self._lost(edit.addresses, replace(leg, before=leg.after, after=leg.before)):
            why += ". The old setting had no known price, so not all of this is new"
            return setting_words(label, changes, None), why
        return setting_words(label, changes, usd or None), why

    def _lost(self, addresses: Sequence[str], leg: Leg) -> list[LineKey]:
        """Return the parts of these resources that lose their price for good with this leg."""
        return [
            (address, component)
            for address, component in lost_prices(leg.before, leg.after)
            if address.partition("#")[0] in addresses and address in self.bare
        ]

    def _follows(self, leg: Leg, moves: dict[str, Decimal], cause: Step) -> None:
        """Describe what moved on resources nobody edited, traffic of one kind together."""
        big, small = _split_small(moves)
        merged: dict[str, list[tuple[list[str], str, Decimal]]] = {}
        for found in self._alike(big, leg):
            title = self._moved(found[0], leg, found[1], found[2])
            merged.setdefault(title, []).append(found)
        for title, groups in merged.items():
            addresses = [a for members, _, _ in groups for a in members]
            component = groups[0][1]
            place = self._places(addresses, leg)
            if len(groups) > 1:
                place |= {"file": None, "line": None}
                place["label"] = join(self._places(g[0], leg)["label"] for g in groups[:3])
            self._step(
                addresses,
                kind="follow", title=title, why=_quantity_why(leg, addresses, component),
                usd=total(g[2] for g in groups), caused_by=cause.id, count=len(addresses), **place,
            )  # fmt: skip
        self._rest(small, "follow", f"Knock-on effects of: {cause.title}", cause.id)

    def _together(self, leg: Leg, moves: dict[str, Decimal]) -> None:
        """Describe several edits applied at once."""
        if not leg.edits:
            if moves:
                self._step(
                    kind="change", address=None, label="the code", title="Written differently",
                    why="The same resources, written another way", usd=total(moves.values()),
                )  # fmt: skip
            return
        limits = limits_differ(leg.before, leg.after)
        if not moves and not limits and not self.grouped:
            return  # free things that change nothing; they are listed among the resources
        kinds = {e.kind for e in leg.edits}
        kind: StepKind = kinds.pop() if len(kinds) == 1 else "change"
        addresses = [a for e in leg.edits for a in e.addresses]
        own = own_addresses(addresses, leg.before) | own_addresses(addresses, leg.after)
        mine = total(moves.pop(a) for a in sorted(own & moves.keys()))
        name = _group_name(leg.edits)
        done = {"add": "added", "remove": "removed", "change": "changed"}[kind]
        title = f"{name}: {count_word(len(addresses), 'resource')} {done}"
        named = join(sorted({self._label(e.addresses[0]) for e in leg.edits})[:4])
        place = {"address": None, "label": name, "deployment": leg.edits[0].resource.deployment}
        step = self._step(
            addresses,
            kind=kind, title=title, why=f"Among them {named}", usd=mine, count=len(addresses),
            lost_price=bool(self._lost(addresses, leg)), **place,
        )  # fmt: skip
        self._follows(leg, moves, step)
        self._fix(leg, step.id, title, step.why, minus(leg.after.total, leg.before.total))


def _group_name(edits: list[Edit]) -> str:
    first = edits[0].resource
    head, found, rest = first.address.partition("module.")
    del head
    if found:
        return f"module {rest.partition('.')[0]}"
    kinds = {e.resource.type for e in edits}
    if len(kinds) == 1:
        return noun_of(first.type)
    return first.deployment or "the code"


def _by_size(moves: Mapping[str, Decimal]) -> list[tuple[str, Decimal]]:
    return sorted(moves.items(), key=lambda m: (-abs(m[1]), m[0]))


def _split_small(
    moves: Mapping[str, Decimal],
) -> tuple[list[tuple[str, Decimal]], list[tuple[str, Decimal]]]:
    ordered = _by_size(moves)
    big = [m for m in ordered if abs(m[1]) >= _NOISE]
    small = [m for m in ordered if abs(m[1]) < _NOISE]
    return (big, small) if len(small) > 1 else (ordered, [])


def _component_moves(before: State, after: State, address: str) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for state, sign in ((before, -1), (after, 1)):
        for (where, component), line in state.lines.items():
            if where == address:
                out[component] = out.get(component, ZERO) + line.usd * sign
    return out


def _main_component(before: State, after: State, address: str) -> str:
    """Return the part of a resource's cost that moved most."""
    moves = _component_moves(before, after, address)
    return max(moves, key=lambda c: (abs(moves[c]), c)) if moves else ""


def _as_one(state: State, addresses: Sequence[str], component: str) -> Line | None:
    """Return one part of the cost of several resources as one line."""
    found = [x for a in addresses if (x := state.lines.get((a, component))) is not None]
    if not found:
        return None
    known = [x.quantity for x in found if x.quantity is not None]
    whole = total(known) if len(known) == len(found) else None
    return replace(found[0], usd=total(x.usd for x in found), quantity=whole)


def _same_amount(leg: Leg, addresses: Sequence[str], component: str) -> bool:
    """Whether as much is used as before, so that only the price of it is another one."""
    old = _as_one(leg.before, addresses, component)
    new = _as_one(leg.after, addresses, component)
    return (
        old is not None
        and new is not None
        and old.quantity is not None
        and old.quantity == new.quantity
        and old.unit_price != new.unit_price
    )


def _quantity_why(leg: Leg, addresses: Sequence[str], component: str) -> str:
    old = _as_one(leg.before, addresses, component)
    new = _as_one(leg.after, addresses, component)
    line = new or old
    if line is None:
        return ""
    words = component_words(component)
    before = old.quantity if old is not None else ZERO
    after = new.quantity if new is not None else ZERO
    if len(addresses) == 1 and _same_amount(leg, addresses, component):
        return _price_why(leg, addresses[0], component)
    if before is None or after is None or before == after:
        return f"{words}: {money(old.usd if old else ZERO)} to {money(new.usd if new else ZERO)}"
    unit = f" {line.unit}" if line.unit else ""
    return f"{words}: {number(before)} to {number(after)}{unit} a month"


def _price_why(leg: Leg, address: str, component: str) -> str:
    old, new = leg.before.lines.get((address, component)), leg.after.lines.get((address, component))
    words = component_words(component)
    a = old.unit_price if old is not None else None
    b = new.unit_price if new is not None else None
    if a is None or b is None or a == b:
        return f"{words} has another price in the newer price list"
    unit = (new or old).unit if (new or old) else ""  # type: ignore[union-attr]
    return f"{words}: ${a.normalize():f} to ${b.normalize():f} per {unit or 'unit'}"


def _account_label(address: str, leg: Leg) -> str:
    component = _main_component(leg.before, leg.after, address)
    for state in (leg.after, leg.before):
        line = state.lines.get((address, component))
        if line is not None and line.label:
            return line.label
    provider = address.partition(".")[2]
    return f"{provider.upper()} account" if provider else address
