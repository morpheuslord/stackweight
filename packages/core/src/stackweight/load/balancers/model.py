"""Balancers of every platform in one shape: listeners, rules in order, and where they send.

Every reader sorts the rules the way its platform does (by number, or the most specific first), so
the first rule that matches is the one that is used.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Literal

__all__ = [
    "Balancer",
    "Listener",
    "Match",
    "Pattern",
    "PatternKind",
    "Pick",
    "Rule",
    "Send",
    "Way",
    "live_shares",
]

type PatternKind = Literal[
    "exact", "prefix", "glob", "anycase", "label", "segments", "template", "regex"
]


@lru_cache(maxsize=4096)
def _glob(text: str) -> re.Pattern[str]:
    pieces = (".*" if c == "*" else "." if c == "?" else re.escape(c) for c in text)
    return re.compile("".join(pieces), re.DOTALL)


@lru_cache(maxsize=1024)
def _template(text: str) -> tuple[tuple[str, ...], bool]:
    """Split ``/items/{id}/{proxy+}`` into its segments, and say whether the last takes many."""
    parts = tuple(p for p in text.strip("/").split("/") if p)
    greedy = bool(parts) and (
        parts[-1] in ("**", "*") or parts[-1].endswith(("+}", "=**}", ":.*}"))
    )
    return parts, greedy


@dataclass(frozen=True, slots=True)
class Pattern:
    """What a part of a request must look like.

    Attributes:
        text: The pattern as its platform writes it.
        kind: ``exact``; ``prefix``: starts with it; ``segments``: starts with it, up to a ``/``
            (Kubernetes' ``Prefix``); ``glob``: ``*`` and ``?`` stand for any characters;
            ``anycase``: the same whatever the capitals; ``label``: ``*.`` stands for one label;
            ``template``: ``{name}`` stands for one segment, a last ``{name+}`` for the rest;
            ``regex``: a regular expression, which is not run and so matches nothing for sure.
    """

    text: str
    kind: PatternKind = "exact"

    def fits(self, value: str) -> bool:
        """Whether ``value`` looks like this."""
        if self.kind == "exact":
            return value == self.text
        if self.kind == "prefix":
            return value.startswith(self.text)
        if self.kind == "segments":
            stem = self.text.rstrip("/")
            return value == stem or value.startswith(stem + "/") or not stem
        if self.kind == "glob":
            return _glob(self.text).fullmatch(value) is not None
        if self.kind == "anycase":
            return _glob(self.text.lower()).fullmatch(value.lower()) is not None
        if self.kind == "label":
            return value.partition(".")[2] == self.text.removeprefix("*.")
        if self.kind == "template":
            return self._fits_template(value)
        return False

    def _fits_template(self, value: str) -> bool:
        parts, greedy = _template(self.text)
        given = [p for p in value.strip("/").split("/") if p]
        fixed = parts[:-1] if greedy else parts
        if len(given) < len(fixed) + (1 if greedy else 0) or (
            not greedy and len(given) != len(fixed)
        ):
            return False
        return all(
            p in (g, "*") or (p.startswith("{") and p.endswith("}"))
            for p, g in zip(fixed, given, strict=False)
        )

    @property
    def example(self) -> str:
        """A value that fits, for the urls that are suggested."""
        if self.kind == "template":
            parts, _ = _template(self.text)
            named = (re.sub(r"^\{(\w+).*\}$|^\*+$", r"\1", p) or "x" for p in parts)
            return "/" + "/".join(named)
        if self.kind in ("glob", "anycase"):
            return self.text.replace("*", "").replace("?", "x") or "/"
        return self.text


@dataclass(frozen=True, slots=True)
class Match:
    """Conditions that must all hold; a part without patterns takes everything.

    Attributes:
        hosts: Host names, one of which must fit.
        paths: Paths, one of which must fit.
        methods: Methods, in capitals.
        headers: Header names in small letters, with the values one of which must fit; none for
            a header that only has to be there.
        query: The same of the query string.
        sources: Client networks. A definition doesn't say where a caller is, so the rule is
            not used.
    """

    hosts: tuple[Pattern, ...] = ()
    paths: tuple[Pattern, ...] = ()
    methods: tuple[str, ...] = ()
    headers: tuple[tuple[str, tuple[Pattern, ...]], ...] = ()
    query: tuple[tuple[str, tuple[Pattern, ...]], ...] = ()
    sources: tuple[str, ...] = ()

    @property
    def unreadable(self) -> str:
        """The regular expression in it, which can't be followed; empty when there is none."""
        parts = (*self.hosts, *self.paths, *(p for _, v in (*self.headers, *self.query) for p in v))
        return next((p.text for p in parts if p.kind == "regex"), "")


@dataclass(frozen=True, slots=True)
class Send:
    """One of the places a rule sends requests to.

    Attributes:
        to: The addresses of the resources that take turns there: servers, a scaling group, a
            workload, or the next balancer.
        weight: Its share, relative to the others.
        rank: Which are used first; higher ones only when all lower ones are down.
        through: What they are registered with: a target group, a backend service, a Service.
        counted: The share grows with the number of instances, because one list holds the
            instances of several groups and each instance gets as much as any other.
        key: What tells it from the others; ``through`` when that is enough.
        prefix: What is put before the path on the way there.
        count: The instances there are at the start, where the share is ``counted``.
    """

    to: tuple[str, ...]
    weight: float = 1.0
    rank: int = 0
    through: str = ""
    counted: bool = False
    key: str = ""
    prefix: str = ""
    count: float = 1.0


@dataclass(frozen=True, slots=True)
class Rule:
    """What happens to the requests that match.

    Attributes:
        matches: Conditions, one set of which must hold; none for every request.
        sends: Where they go.
        source: The resource that says so.
        label: Which rule of it, in words.
        answers: What the balancer answers by itself, when the request reaches nobody.
        mirrors: Places that get a copy, with ``weight`` as the share of requests copied.
        fails_over: Whether the share of a place without a healthy instance goes to the others.
        methods_over: The methods for which it does; every method when none are named.
        notices: Seconds until callers go elsewhere when a place fails, where the rule's own checks
            and the callers' name caches decide it; None when the group's health check does.
        unread: Why it can't be followed, when it can't.
        notes: What to tell about it.
    """

    matches: tuple[Match, ...] = ()
    sends: tuple[Send, ...] = ()
    source: str = ""
    label: str = ""
    answers: str = ""
    mirrors: tuple[Send, ...] = ()
    fails_over: bool = False
    methods_over: tuple[str, ...] = ()
    notices: float | None = None
    unread: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Listener:
    """A port that takes requests, and its rules in the order they are looked at."""

    port: int = 0
    protocol: str = ""
    rules: tuple[Rule, ...] = ()
    source: str = ""


@dataclass(frozen=True, slots=True)
class Balancer:
    """Something that hands requests on.

    Attributes:
        address: The resource.
        kind: What it is, in words.
        listeners: Its listeners.
        names: Host names that lead to it.
        carries: Whether requests pass through it; a DNS record only tells where to go.
        works: The resource that does the work and has the price, when that is another one.
        internal: Whether only the network it is in can reach it.
        hidden: Whether only requests that name it get there, as from inside a cluster.
        prefixes: What the path may start with that its rules leave out, such as a stage.
    """

    address: str
    kind: str
    listeners: tuple[Listener, ...] = ()
    names: tuple[Pattern, ...] = ()
    carries: bool = True
    works: str = ""
    internal: bool = False
    hidden: bool = False
    prefixes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Pick:
    """One choice on a way, as it was at the start.

    Attributes:
        key: What was picked, unique among the picks of that choice.
        weight: Its weight.
        rank: As in :class:`Send`.
        counted: As in :class:`Send`.
        fails_over: As in :class:`Rule`.
        notices: As in :class:`Rule`.
    """

    key: str
    weight: float
    rank: int = 0
    counted: bool = False
    fails_over: bool = False
    notices: float | None = None


@dataclass(frozen=True, slots=True)
class Way:
    """One way requests take, from the outermost balancer to the group that handles them.

    Attributes:
        path: What they pass, outermost first.
        at: The addresses that handle them; none when the code registers nothing there.
        share: The part of the requests that goes this way.
        picks: The choices that made it, one per level.
        rules: What sent them on, as ``(resource, words)``, outermost first.
        mirror: They are copies that nobody waits for.
        answered: What the last balancer answers instead of a group.
        missing: Where the requests should go, when nothing in the code is there.
        begins: For copies, what makes them.
        count: The instances of the group at the start.
    """

    path: tuple[str, ...]
    at: tuple[str, ...]
    share: float
    picks: tuple[Pick, ...] = ()
    rules: tuple[tuple[str, str], ...] = ()
    mirror: bool = False
    answered: str = ""
    missing: str = ""
    begins: str = ""
    count: float = 1.0


_LEVELS: Final = 32


def live_shares(
    ways: Sequence[Sequence[Pick]], alive: Sequence[bool], counts: Sequence[float]
) -> list[float]:
    """Return the part of the requests that goes each way right now.

    Args:
        ways: The picks of each way, outermost first.
        alive: Whether the group at the end of a way has an instance that works.
        counts: The instances that group has.
    """
    out = [0.0] * len(ways)

    def divide(members: list[int], level: int, share: float) -> None:
        if share <= 0 or level > _LEVELS:
            return
        ending = [i for i in members if len(ways[i]) <= level]
        if ending:  # nothing is left to choose
            for i in ending:
                out[i] = share / len(ending)
            return
        branches: dict[str, list[int]] = {}
        for i in members:
            branches.setdefault(ways[i][level].key, []).append(i)
        picks = {key: ways[inside[0]][level] for key, inside in branches.items()}
        weights = {
            key: pick.weight * (sum(counts[i] for i in branches[key]) if pick.counted else 1.0)
            for key, pick in picks.items()
        }
        chosen = _chosen(picks, weights, {k: any(alive[i] for i in b) for k, b in branches.items()})
        total = sum(chosen.values())
        for key, weight in chosen.items():
            divide(branches[key], level + 1, share * weight / total)

    if ways:
        divide(list(range(len(ways))), 0, 1.0)
    return out


def _chosen(
    picks: dict[str, Pick], weights: dict[str, float], alive: dict[str, bool]
) -> dict[str, float]:
    """Return the weights of the picks that get requests now."""
    fails_over = any(p.fails_over for p in picks.values())
    living = [k for k in picks if alive[k]] if fails_over else []
    if any(p.counted for p in picks.values()):  # one list: whoever is down leaves it
        living = [k for k in picks if alive[k]]
    usable = living or list(picks)
    weighted = [k for k in usable if weights[k] > 0]
    if weighted:
        first = min(picks[k].rank for k in weighted)
        return {k: weights[k] for k in weighted if picks[k].rank == first}
    # A place with weight 0 takes over when all the others are down, where there is a failover.
    if fails_over and living and any(w > 0 for w in weights.values()):
        return dict.fromkeys(usable, 1.0)
    return {k: w for k, w in weights.items() if w > 0} or dict.fromkeys(picks, 1.0)
