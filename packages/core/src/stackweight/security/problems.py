"""Bring everything that comes from one cause together, and say what to do about it.

One rule that somebody opened by hand shows up many times: as a difference on the firewall, as one
on every machine behind it, as a scanner's finding and as an attacker's way. It is one problem with
one fix. What to do about it comes from four plain questions, each with an answer that is shown:
can the internet reach it, was that meant, does it hold data or give full rights, and was
everything read that the answer needs.
"""

from __future__ import annotations

import functools
import itertools
import operator
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from stackweight.access.model import PrivateWay
from stackweight.security.after import After, User
from stackweight.security.drift import ANYONE, HOLDS_DATA, Sides
from stackweight.security.evidence import moment
from stackweight.security.model import (
    ACTIONS,
    Accepted,
    AcceptedProblem,
    Action,
    Difference,
    DriftOrigin,
    MapFinding,
    MapPath,
    NotInCode,
    Running,
    SecurityProblem,
)
from stackweight.security.ports import NO_PORT, Ports
from stackweight.security.worth import Worth, carried, other_way

__all__ = ["counts", "problems", "without_accepted"]

type Spot = Running | NotInCode

_FOR_FEW: Final = Ports.read(
    "22, 23, 135, 445, 1433, 1521, 2375, 2379, 3306, 3389, 5432, 5439, 5900, 6379, 8086, "
    "9042, 9092, 9200, 11211, 27017"
)
"""Ports of administrators, databases and caches: nobody else should need one from outside."""

_PUBLIC: Final = frozenset({"publicly_accessible", "allow_nested_items_to_be_public"})
_INDEX: Final = re.compile(r"\[[^\]]*\]$")
_NOT_READ: Final = "not read"


@dataclass(slots=True)
class _Cause:
    """A problem while its lines are collected."""

    key: str
    differences: list[int] = field(default_factory=list)
    findings: list[int] = field(default_factory=list)
    paths: list[int] = field(default_factory=list)
    spots: dict[str, Spot] = field(default_factory=dict)


@dataclass(slots=True)
class _Read:
    """The map that the problems are made from."""

    sides: Sides
    running: Sequence[Running]
    beside: Sequence[NotInCode]
    differences: Sequence[Difference]
    findings: Sequence[MapFinding]
    paths: Sequence[MapPath]
    worth: Mapping[str, Worth]
    private: Sequence[PrivateWay]

    def spots(self) -> dict[str, Spot]:
        """Return what runs, by the running resource's id."""
        found: dict[str, Spot] = {r.id: r for r in self.running if r.id is not None}
        return found | {b.id: b for b in self.beside}


def problems(
    sides: Sides,
    running: Sequence[Running],
    beside: Sequence[NotInCode],
    differences: Sequence[Difference],
    findings: Sequence[MapFinding],
    paths: Sequence[MapPath],
    worth: Mapping[str, Worth],
    private: Sequence[PrivateWay],
) -> list[SecurityProblem]:
    """Return the problems of a map, the most pressing first.

    Args:
        sides: The code and the running cloud.
        running: What runs for each resource of the code.
        beside: What runs beside them and is not in the code.
        differences: Where the two differ.
        findings: What scanners said, each with whether it holds.
        paths: The ways an attacker could take.
        worth: What the estimate says about each resource.
        private: The ways in that are not open to the internet.
    """
    read = _Read(sides, running, beside, differences, findings, paths, worth, private)
    return _Grouping(read).all()


def without_accepted(
    found: Sequence[SecurityProblem], accepted: Iterable[Accepted], today: date
) -> tuple[list[SecurityProblem], list[AcceptedProblem]]:
    """Take out the problems that somebody leaves as they are, as long as that holds."""
    said = {a.key: a for a in accepted if a.until is None or a.until >= today}
    left, held = [], []
    for problem in found:
        one = said.get(problem.key)
        same = one is not None and one.title == problem.title
        if (
            one is None
            or not same
            or (ACTIONS.index(problem.action) < ACTIONS.index(one.action))
            or problem.action == "fine"
        ):
            left.append(problem)
        else:
            held.append(
                AcceptedProblem(
                    problem=problem, reason=one.reason, until=one.until, with_code=one.with_code
                )
            )
    return left, held


class _Grouping:
    def __init__(self, read: _Read) -> None:
        self.read = read
        self.spots = read.spots()
        self.causes: dict[str, _Cause] = {}
        self.fronts = {r.id: r for r in read.sides.live.resources}
        self.by_id = {a: i for i, a in read.sides.matches.by_id.items()}

    def all(self) -> list[SecurityProblem]:
        """Return every problem."""
        for n, one in enumerate(self.read.differences):
            self._difference(n, one)
        self._reached()
        for n, finding in enumerate(self.read.findings):
            self._finding(n, finding)
        for n, path in enumerate(self.read.paths):
            self._path(n, path)
        self._not_known()
        words = _Words(self.read)
        out = [words.problem(c) for c in self.causes.values()]
        return sorted(out, key=lambda p: (ACTIONS.index(p.action), not p.sure, p.title))

    def _cause(self, key: str) -> _Cause:
        return self.causes.setdefault(key, _Cause(key))

    # -- which cause a line belongs to -----------------------------------------------------------

    def _difference(self, n: int, one: Difference) -> None:
        cause = self._cause(self._key(one))
        cause.differences.append(n)
        spot = self.spots.get(one.id or "")
        if spot is not None and one.kind in ("exposed", "changed", "not_in_code"):
            cause.spots[one.id or ""] = spot

    def _key(self, one: Difference) -> str:
        where = one.address or one.id or ""
        if one.kind in ("opened", "closed"):
            return f"firewall:{where}"
        if one.kind == "exposed" or (one.kind == "changed" and one.setting in _PUBLIC):
            return self._opening(one.id or "") or f"open:{where}"
        if one.kind == "changed" and one.setting == "policy":
            return f"rights:{where}"
        if one.kind == "changed":
            same = f"{_INDEX.sub('', where)}:{one.setting}:{one.running}"
            return f"setting:{same}"
        return f"{one.kind}:{where}"

    def _opening(self, identifier: str) -> str | None:
        """Return the firewall that was opened by hand and that a resource is reached through."""
        spot, live = self.spots.get(identifier), self.fronts.get(identifier)
        if spot is None or live is None or spot.internet != "yes":
            return None
        ports = Ports.read(spot.ports or "all")
        for one in self.read.differences:
            behind = one.kind == "opened" and one.id in (live.groups or ())
            if behind and _is_address(one) and Ports.read(one.ports or "all") & ports:
                return f"firewall:{one.address}"
        return None

    def _reached(self) -> None:
        """Add what is open, to the rule that opened it or as a problem of its own."""
        for identifier, spot in self.spots.items():
            if spot.internet != "yes":
                continue
            opening = self._opening(identifier)
            if opening is not None:
                self._cause(opening).spots[identifier] = spot
            elif isinstance(spot, Running) and self._too_open(spot):
                self._cause(f"open:{spot.address}").spots[identifier] = spot

    def _too_open(self, spot: Running) -> bool:
        """Whether what the code opens itself is worth a look: a port for few, on stored data."""
        type_ = self.read.sides.reader.graph.resources[spot.address].type
        return type_ in HOLDS_DATA and bool(Ports.read(spot.ports or "0") & _FOR_FEW)

    def _finding(self, n: int, one: MapFinding) -> None:
        if one.verdict == "refuted":
            return
        identifier = self._id_of(one)
        about_reach = one.verdict in ("holds", "unsettled")
        if about_reach and identifier is not None:
            key = self._of_spot(identifier)
            if key is not None:
                self._cause(key).findings.append(n)
                return
        if one.address is None and identifier not in self.spots:
            return  # about something else in the account
        self._cause(f"finding:{one.code or one.title}").findings.append(n)

    def _id_of(self, one: MapFinding) -> str | None:
        if one.address is not None:
            return self.by_id.get(one.address)
        return next((b.id for b in self.read.beside if b.name == one.name), None)

    def _of_spot(self, identifier: str) -> str | None:
        """Return the cause that a resource is reached by."""
        for key, cause in self.causes.items():
            if identifier in cause.spots and key.startswith(("firewall:", "open:")):
                return key
        rights = f"rights:{self.read.sides.matches.by_id.get(identifier)}"
        if rights in self.causes:
            return rights
        spot = self.spots.get(identifier)
        if spot is None or isinstance(spot, NotInCode):
            return f"not_in_code:{identifier}" if spot is not None else None
        return f"open:{spot.address}" if spot.internet == "yes" else None

    def _path(self, n: int, path: MapPath) -> None:
        """Put a way with what opened its start, and with the rights that it ends in."""
        if path.verdict == "refuted":
            return
        keys = []
        for step in path.steps:
            identifier = self.by_id.get(step.address or "")
            key = self._of_spot(identifier) if identifier is not None else None
            rights = f"rights:{step.address}"
            keys += [k for k in (key, rights if rights in self.causes else None) if k]
        for key in dict.fromkeys(keys):
            self._cause(key).paths.append(n)

    def _not_known(self) -> None:
        for spot in self.read.running:
            if spot.internet == "unknown" and spot.state == "running" and spot.gates:
                self._cause(f"unknown:{spot.because}").spots[spot.id or ""] = spot


class _Words:
    """Say what each problem is, how sure that is, and what to do."""

    def __init__(self, read: _Read) -> None:
        self.read = read
        self.live = {r.id: r for r in read.sides.live.resources}
        self.after = After(read.sides)

    def problem(self, cause: _Cause) -> SecurityProblem:
        """Return a cause in words."""
        lines = [self.read.differences[n] for n in cause.differences]
        kind = cause.key.partition(":")[0]
        made = {
            "firewall": self._firewall,
            "open": self._open,
            "rights": self._rights,
            "setting": self._setting,
            "missing": self._missing,
            "not_in_code": self._beside,
            "finding": self._finding,
            "unknown": self._unknown,
        }[kind](cause, lines)
        made = self._weighed(made, cause, lines)
        named = [s.address for s in cause.spots.values() if isinstance(s, Running)]
        named += [d.address for d in lines if d.address is not None]
        named += [a for n in cause.findings if (a := self.read.findings[n].address) is not None]
        others = [s.name for s in cause.spots.values() if isinstance(s, NotInCode)]
        origins: set[DriftOrigin] = {d.origin for d in lines if d.origin is not None}
        logs = self.read.sides.logs.logs
        people = {d.by for d in lines}
        alerts = [a for a in (logs.alerts if logs is not None else ()) if people & {*a.by}]
        raised = [f'GVA raises an alert about the same person: "{a.title}".' for a in alerts[:2]]
        return made.model_copy(
            update={
                "why": [*made.why, *_told_by_logs(cause, lines), *raised],
                "key": cause.key[:512],
                "origin": None if not origins else origins.pop() if len(origins) == 1 else "both",
                "resources": sorted(set(named)),
                "names": sorted(set(others)),
                "differences": cause.differences,
                "findings": cause.findings,
                "paths": cause.paths,
            }
        )

    def _weighed(
        self, made: SecurityProblem, cause: _Cause, lines: Sequence[Difference]
    ) -> SecurityProblem:
        """Add who uses the door, what it carries, and the other way in."""
        spots = [s for s in cause.spots.values() if isinstance(s, Running) and s.internet == "yes"]
        if not spots or cause.key.startswith(("setting:", "finding:")):
            return made
        names = [s.address for s in spots]
        why = [t for t in (carried(names, self.read.worth),) if t]
        action = made.action
        if action in ("soon", "look") and self._was_used(cause, lines):
            action = "now" if action == "soon" else "soon"
            why.append("Somebody on the internet has used it already, so it is more pressing.")
        way = other_way(names, self.read.private)
        fix = f"{made.fix} {way}" if way is not None and made.fix else made.fix
        return made.model_copy(update={"why": [*made.why, *why], "action": action, "fix": fix})

    def _was_used(self, cause: _Cause, lines: Sequence[Difference]) -> bool:
        """Whether a log saw somebody come in on a port that should not be open.

        Traffic on a port that the code opens for everybody is what the port is for, and says
        nothing. So only the ports count that were opened besides the code, and those for few.
        """
        rules = [d.ports or "all" for d in lines if d.kind == "opened" and _is_address(d)]
        for identifier, spot in cause.spots.items():
            if spot.internet != "yes":
                continue
            wrong = functools.reduce(operator.or_, map(Ports.read, rules), NO_PORT)
            wrong = (wrong or _FOR_FEW) & Ports.read(spot.ports or "0")
            if self.read.sides.logs.came_in(identifier, wrong):
                return True
        return False

    # -- what is open ----------------------------------------------------------------------------

    def _firewall(self, cause: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        opened = [d for d in lines if d.kind == "opened"]
        if not opened:
            return _made(
                "fine" if all(d.origin == "not_applied" for d in lines) else "look",
                f"{lines[0].address} lets in less than the code says.",
                [d.message for d in lines],
                "Apply the code." if lines[0].origin != "by_hand" else "Apply the code again.",
            )
        address = opened[0].address or ""
        lost = [d for d in lines if d.kind == "closed" and d.origin != "not_applied"]
        less = f"It no longer lets in {_all_of([d.in_code or '' for d in lost])}." if lost else None
        made = _with_users(self._opened(cause, address, opened), self.after.without(opened))
        if less is None:
            return made
        action: Action = "look" if made.action == "fine" else made.action
        return made.model_copy(update={"action": action, "why": [*made.why, less]})

    def _opened(self, cause: _Cause, address: str, opened: Sequence[Difference]) -> SecurityProblem:
        wide = [d for d in opened if _is_address(d) and d.source in ANYONE]
        rules = _all_of([d.running or "" for d in opened])
        fix = f"Take the rule for {rules} out of {address}."
        if any(d.origin == "not_applied" for d in opened):
            fix = f"Apply the code, which no longer lets in {rules}."
        if cause.spots:
            title = _is_open(cause.spots.values())
            why = [f"{address} lets in {rules}, and the code does not.", *self._why(cause)]
            return _made("now" if self._weighs(cause) else "soon", title, why, fix)
        behind = [s for a in opened[0].affects if (s := self._running(a)) is not None]
        if not wide:
            stored = any(self._holds_data(s) for s in behind)
            title = f"{address} lets in {rules}, and the code does not."
            why = [f"{_all_of([_name(s) for s in behind])} is behind it."] if behind else []
            if not stored:
                fix = f"{fix[:-1]}, or put it in the code."
            return _made("soon" if stored else "look", title, why, fix)
        title = f"{address} lets in {rules}, and the code does not."
        unread = [s for s in behind if s.internet == "unknown"]
        if unread:
            missing = list(dict.fromkeys(s.because or _NOT_READ for s in unread))
            why = [f"{_all_of([_name(s) for s in unread])} is behind it."]
            return _made("look", title, why, fix, missing=missing)
        if not behind:
            return _made("fine", title, ["Nothing of this code is behind it."], fix)
        reasons = _by_reason(behind)
        why = [f"Only this keeps {names} closed: {because}." for because, names in reasons.items()]
        return _made("fine", title, why, fix)

    def _open(self, cause: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        spots = list(cause.spots.values())
        if not spots:
            texts = [d.message for d in lines]
            return _made("look", texts[0], texts[1:], "Apply the code again.")
        first = spots[0]
        if first.internet != "yes":
            closed = f"{_name(first)} is not reached as it is: {first.because}."
            sure = first.internet == "no"
            missing = [] if sure else [first.because or _NOT_READ]
            action: Action = "fine" if sure else "look"
            fix = _put_back(lines)
            return _made(action, lines[0].message, [closed] if sure else [], fix, missing=missing)
        meant = isinstance(first, Running) and not any(d.kind == "exposed" for d in lines)
        why = self._why(cause)
        if meant:
            why.append("The code lets everyone in, on a port that is meant for few.")
            fix = "Let in only the addresses that need it, in the code."
            return _made("soon", _is_open(spots), why, fix)
        return _made(
            "now" if self._weighs(cause) else "soon", _is_open(spots), why, _put_back(lines)
        )

    def _why(self, cause: _Cause) -> list[str]:
        out = []
        stores = [_name(s) for s in cause.spots.values() if self._holds_data(s)]
        if stores:
            out.append(f"{_all_of(stores)} holds data.")
        for path in self._ways(cause):
            end = path.steps[-1]
            if len(path.steps) > 1 and end.address not in {_name(s) for s in cause.spots.values()}:
                out.append(f"From there an attacker gets to {end.address or end.name}.")
        return list(dict.fromkeys(out))

    def _ways(self, cause: _Cause) -> list[MapPath]:
        return [self.read.paths[n] for n in cause.paths]

    def _weighs(self, cause: _Cause) -> bool:
        """Whether the cause is about stored data, or leads to rights over everything."""
        if any(self._holds_data(s) for s in cause.spots.values()):
            return True
        return any(_ends_in_admin(p) for p in self._ways(cause))

    def _holds_data(self, spot: Spot) -> bool:
        if isinstance(spot, NotInCode):
            return spot.type in HOLDS_DATA
        return self.read.sides.reader.graph.resources[spot.address].type in HOLDS_DATA

    def _running(self, address: str) -> Running | None:
        return next((r for r in self.read.running if r.address == address), None)

    # -- everything else -------------------------------------------------------------------------

    def _rights(self, cause: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        first = lines[0]
        live = self.live.get(first.id or "")
        everything = live is not None and live.admin
        reached = [p for p in self._ways(cause) if p.verdict == "holds"]
        names = _all_of([d.running or "" for d in lines])
        many = "policies" if len(lines) > 1 else "policy"
        title = f"{first.address} has the {many} {names}, which the code does not have."
        why = ["With it, the role may do everything."] if everything else []
        why += [
            f"The internet gets to it through {_through(p, first.address)}." for p in reached[:1]
        ]
        action: Action = (
            "now" if everything and reached else "soon" if everything or reached else "look"
        )
        fix = f"Take the {many} {names} off the role."
        if not everything:
            fix = f"{fix[:-1]}, or put it in the code."
        return _made(action, title, why, fix)

    def _setting(self, _: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        first = lines[0]
        where = _all_of([d.address or "" for d in lines])
        verb = "runs" if len(lines) == 1 else "run"
        title = (
            f"{where} {verb} with {first.setting} {first.running}. The code says {first.in_code}."
        )
        if all(d.origin == "not_applied" for d in lines):
            return _made("fine", title, ["It only waits for the code to be applied."], "Apply it.")
        matters = any(d.severity in ("critical", "high") for d in lines)
        fix = f"Apply the code again, or write {first.running} in the code."
        return _made("soon" if matters else "look", title, [], fix)

    def _missing(self, _: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        waits = lines[0].origin == "not_applied"
        fix = "Apply the code, or take it out of the code."
        title = f"{lines[0].address} is in the code and does not run."
        return _made("fine" if waits else "look", title, [], fix)

    def _beside(self, cause: _Cause, lines: Sequence[Difference]) -> SecurityProblem:
        spots = [s for s in cause.spots.values() if isinstance(s, NotInCode)]
        fix = "Delete it when nobody needs it, or put it in the code."
        if not spots:
            return _made("look", lines[0].message, [], fix)
        spot = spots[0]
        title = f"{spot.name} ({spot.type}) runs beside this code and is not in it."
        why = [f"It is connected to {_all_of(spot.beside)}."]
        if spot.internet == "yes":
            why.insert(0, _is_open([spot]))
            return _made("now" if self._weighs(cause) else "soon", title, why, fix)
        if spot.internet == "unknown" and spot.because:
            return _made("look", title, why, fix, missing=[spot.because])
        return _made("look", title, why, fix)

    def _finding(self, cause: _Cause, _: Sequence[Difference]) -> SecurityProblem:
        held = [self.read.findings[n] for n in cause.findings]
        first = held[0]
        where = _all_of([f.address or f.name or "" for f in held])
        title = first.title if len({f.title for f in held}) == 1 else f"{first.title}, and others"
        severe = any(f.severity in ("critical", "high") for f in held)
        is_open = any(
            (r := self._running(f.address or "")) is not None and r.internet == "yes" for f in held
        )
        says = "say" if " and " in first.tool else "says"
        why = [f"{first.tool} {says} so of {where}."]
        if is_open:
            why.append("The internet reaches it.")
        holds = all(f.verdict == "holds" for f in held)
        missing = list(dict.fromkeys(f.why for f in held if f.why))
        if not holds and not missing:
            missing = ["nothing here checked it"]
        action: Action = "soon" if severe and (is_open or holds) else "look"
        return _made(action, title, why, first.advice, missing=missing)

    def _unknown(self, cause: _Cause, _: Sequence[Difference]) -> SecurityProblem:
        spots = list(cause.spots.values())
        names = _all_of([_name(s) for s in spots])
        why = (
            [f"{_all_of(d)} holds data."]
            if (d := [_name(s) for s in spots if self._holds_data(s)])
            else []
        )
        title = f"Nobody knows whether the internet reaches {names}."
        because = spots[0].because or _NOT_READ
        fix = "Give the role that reads the account the right to list it, and read it again."
        return _made("look", title, why, fix, missing=[because])


# -- words ---------------------------------------------------------------------------------------


def _told_by_logs(cause: _Cause, lines: Sequence[Difference]) -> list[str]:
    """Say who made the change, and whether anybody outside used what is open."""
    done = {f"{d.by} did it on {moment(d.at)}, says CloudTrail." for d in lines if d.by and d.at}
    used = [
        s.used
        for s in cause.spots.values()
        if isinstance(s, Running) and s.internet == "yes" and s.used
        if not cause.key.startswith("setting:")
    ]
    return [*sorted(done), *used]


def _made(
    action: Action,
    title: str,
    why: Iterable[str],
    fix: str | None,
    *,
    missing: Sequence[str] = (),
) -> SecurityProblem:
    return SecurityProblem(
        key="",
        action=action,
        title=title,
        sure=not missing,
        missing=list(missing),
        why=list(why),
        fix=fix,
    )


def _with_users(made: SecurityProblem, users: Sequence[User]) -> SecurityProblem:
    """Return a problem that says who of the stack the fix takes the way in from."""
    losing: dict[tuple[str, str, bool], list[User]] = {}
    for user in users:
        if user.lost:
            losing.setdefault((user.target, user.lost.text(), user.sure), []).append(user)
    if not losing:
        names = _all_of([u.address for u in users]) if users else None
        keeps = f"{names} still {_verb(users, 'gets', 'get')} in." if names else None
        return made.model_copy(update={"keeps": keeps})
    out = []
    for (target, ports, sure), held in losing.items():
        names = _all_of([u.address for u in held])
        on = f"on {'ports' if any(c in ports for c in ',-') else 'port'} {ports}"
        if ports == "all":
            on = "on every port"
        if sure:
            gets = _verb(held, "gets", "get")
            out.append(f"{names} {gets} to {target} {on} only because of this rule.")
        else:
            out.append(f"{names} may need this rule to get to {target} {on}.")
    first = [u for u in users if u.lost and u.sure]
    fix = made.fix
    if first and fix is not None:
        names = _all_of([u.address for u in first])
        back = "Put back the code's rule" if all(u.ruled for u in first) else "Add a rule"
        fix = f"{back} for {names} first. Then {fix[0].lower()}{fix[1:]}"
    return made.model_copy(update={"breaks": out, "fix": fix})


def _verb(users: Sequence[User], one: str, several: str) -> str:
    return one if len({u.address for u in users}) == 1 else several


def _name(spot: Spot) -> str:
    return spot.address if isinstance(spot, Running) else spot.name


def _all_of(names: Sequence[str]) -> str:
    """Return names as people list them; members of one resource are counted."""
    shown = list(dict.fromkeys(names))
    same = Counter(_INDEX.sub("", n) for n in shown)
    out = []
    for name in shown:
        base = _INDEX.sub("", name)
        word = f"{base} ({same[base]} of them)" if same[base] > 1 else name
        if word not in out:
            out.append(word)
    if len(out) > 4:
        out = [*out[:3], f"{len(out) - 3} more"]
    return ", ".join(out[:-1]) + (" and " if len(out) > 1 else "") + out[-1]


def _is_open(spots: Iterable[Spot]) -> str:
    held = list(spots)
    ports = Ports.read(held[0].ports) if held[0].ports else None
    for spot in held[1:]:
        ports = ports | Ports.read(spot.ports) if ports is not None and spot.ports else None
    on = ""
    if ports is not None:
        shown = ports.text()
        many = any(c in shown for c in ",-")
        on = " on every port" if shown == "all" else f" on {'ports' if many else 'port'} {shown}"
    names = _all_of([_name(s) for s in held])
    return f"{names} {'is' if len(held) == 1 else 'are'} open to the internet{on}."


def _is_address(one: Difference) -> bool:
    return "/" in (one.source or "") and not (one.source or "").startswith("arn:")


def _ends_in_admin(path: MapPath) -> bool:
    return "admin" in path.target.lower() or "administrator" in path.steps[-1].name.lower()


def _through(path: MapPath, role: str | None) -> str:
    """Return what an attacker takes over before getting to a role."""
    before = itertools.takewhile(lambda s: s.address != role, path.steps[1:])
    names = [s.address or s.name for s in before if ".aws_security_group." not in f".{s.address}"]
    return _all_of(names) if names else "a way that starts outside"


def _by_reason(spots: Iterable[Spot]) -> dict[str, str]:
    found: dict[str, list[str]] = {}
    for spot in spots:
        found.setdefault(spot.because or "it is closed", []).append(_name(spot))
    return {because: _all_of(names) for because, names in found.items()}


def _put_back(lines: Sequence[Difference]) -> str:
    settings = [d for d in lines if d.kind == "changed"]
    if settings:
        said = " and ".join(f"{d.setting} back to {d.in_code}" for d in settings)
        return f"Set {said}, or apply the code again."
    return "Apply the code again: it closes this."


def counts(found: Iterable[SecurityProblem]) -> Mapping[Action, int]:
    """Return how many problems there are for each thing to do."""
    held = Counter(p.action for p in found)
    return {a: held[a] for a in ACTIONS if held[a]}
