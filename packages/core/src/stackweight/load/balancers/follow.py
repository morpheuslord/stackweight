"""Take a request through the balancers of a stack, to the groups that handle it.

A request starts at the record or the balancer that its host name leads to. Without a host, or
when the code doesn't say who has that name, it starts at a balancer that nothing else in the code
sends requests to. When several could be meant, none is picked: the result says which there are.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from stackweight.load.balancers.model import (
    Balancer,
    Listener,
    Match,
    Pattern,
    Pick,
    Rule,
    Send,
    Way,
    live_shares,
)
from stackweight.load.balancers.request_line import RequestLine

__all__ = ["Followed", "Ways", "follow", "urls_of"]

_MOST_HOPS: Final = 8
_MOST_WAYS: Final = 64
_MOST_NAMED: Final = 4
_SECURE: Final = frozenset({"HTTPS", "TLS", "SSL", "H2"})
_REDIRECT: Final = "a redirect"

type Ways = tuple[Way, ...]


@dataclass(frozen=True, slots=True)
class Followed:
    """Where a request goes.

    Attributes:
        ways: Every way with its share; the shares of those that are no copies add up to 1.
        problem: Why there is no way, when there is none.
        notes: What to tell about the ways.
        specific: Whether some rule on the way names this request, not just every request.
    """

    ways: Ways = ()
    problem: str = ""
    notes: tuple[str, ...] = ()
    specific: bool = False


@dataclass(slots=True)
class _Walk:
    """What is found on the way from one entry."""

    balancers: Mapping[str, Balancer]
    ways: list[Way] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problem: str = ""
    specific: bool = False

    def visit(self, address: str, request: RequestLine, so_far: Way) -> None:
        """Follow the request from the balancer at ``address`` on."""
        balancer = self.balancers[address]
        if len(so_far.rules) >= _MOST_HOPS or len(self.ways) >= _MOST_WAYS:
            self.problem = self.problem or f"requests go round in circles at {address}"
            return
        here = balancer.works or address
        if balancer.carries and here not in so_far.path:
            so_far = replace(so_far, path=(*so_far.path, here))
        rule = self._rule(balancer, request)
        if rule is None:
            self.problem = self.problem or f"no rule of {address} takes {_said(request)}"
            return
        if rule.unread:
            self.problem = self.problem or f"{rule.source} ({rule.label}): {rule.unread}"
            return
        self.specific = self.specific or any(_names_it(m, request) for m in rule.matches)
        self.notes += rule.notes
        so_far = replace(so_far, rules=(*so_far.rules, (rule.source, rule.label)))
        if rule.answers:
            self.ways.append(replace(so_far, at=(here,), answered=rule.answers))
            return
        over = rule.fails_over and (not rule.methods_over or request.method in rule.methods_over)
        for send in rule.sends:
            pick = Pick(
                send.key or send.through or "+".join(send.to),
                send.weight,
                send.rank,
                send.counted,
                over,
                rule.notices,
            )
            self._send(send, request, replace(so_far, picks=(*so_far.picks, pick)))
        for copy in rule.mirrors:
            begins = here if balancer.carries else ""
            self._send(
                copy,
                request,
                replace(
                    so_far,
                    mirror=True,
                    share=so_far.share * copy.weight,
                    begins=begins,
                    picks=(*so_far.picks, Pick(f"copy to {copy.through or copy.to}", 1.0)),
                ),
            )

    def _send(self, send: Send, request: RequestLine, way: Way) -> None:
        if not send.to:
            self.ways.append(replace(way, missing=send.through))
            return
        if send.prefix:
            request = replace(request, path=send.prefix.rstrip("/") + request.path)
        if way.path:  # a balancer opens a connection of its own, at a port of its choice
            request = replace(request, port=0, scheme="")
        if len(send.to) == 1 and send.to[0] in self.balancers:
            self.visit(send.to[0], request, way)
        else:
            self.ways.append(replace(way, at=send.to, count=send.count))

    def _rule(self, balancer: Balancer, request: RequestLine) -> Rule | None:
        """Return the rule that takes the request at the listener it comes to."""
        found: Rule | None = None
        for listener in _ordered(balancer.listeners, request):
            rule = self._first(listener, balancer, request)
            if rule is None:
                continue
            if rule.answers != _REDIRECT or request.port:
                return rule
            found = found or rule  # browsers follow it to the secure listener
        return found

    def _first(self, listener: Listener, balancer: Balancer, request: RequestLine) -> Rule | None:
        for shorter in _shortened(request, balancer.prefixes):
            for rule in listener.rules:
                if not rule.matches:
                    return rule
                for match in rule.matches:
                    if fits(match, shorter):
                        return _clear(listener, rule, match, shorter)
                    self._tell(rule, match, shorter)
        return None

    def _tell(self, rule: Rule, match: Match, request: RequestLine) -> None:
        """Say when a rule may take the request but nothing says whether it does."""
        where = f"{rule.source} ({rule.label})"
        if match.unreadable and fits(_without_regex(match), request):
            said = (
                f"{where} matches {match.unreadable!r}, a regular expression, and was passed over"
            )
            self.notes.append(said)
        elif match.sources and fits(replace(match, sources=()), request):
            self.notes.append(f"{where} is only for {', '.join(match.sources)} and was passed over")


def _clear(listener: Listener, rule: Rule, match: Match, request: RequestLine) -> Rule:
    """Return the rule, or one that can't be followed when other hosts have the same path."""
    if request.host or not match.hosts:
        return rule
    hosts = {p.text: None for p in match.hosts}
    for other in listener.rules:
        for one in other.matches:
            if other is not rule and one.hosts and fits(one, request) and other.sends != rule.sends:
                hosts |= {p.text: None for p in one.hosts}
    if len(hosts) == len(match.hosts):
        return rule
    names = ", ".join(sorted(hosts)[:_MOST_NAMED])
    why = f"{names} each have a rule for {request.path}; give the host name in the url"
    return replace(rule, unread=why)


def _names_it(match: Match, request: RequestLine) -> bool:
    """Whether a match is for this request and not for every one that comes."""
    everything = all(p.text.rstrip("*") in ("/", "") for p in match.paths)
    return bool(match.headers or match.query or match.methods or not everything) or bool(
        match.hosts and request.host
    )


def _without_regex(match: Match) -> Match:
    def plain(patterns: tuple[Pattern, ...]) -> tuple[Pattern, ...]:
        return () if any(p.kind == "regex" for p in patterns) else patterns

    return Match(plain(match.hosts), plain(match.paths), match.methods)


def _shortened(request: RequestLine, prefixes: Sequence[str]) -> list[RequestLine]:
    """Return the request, first without a stage or base path that its rules leave out."""
    out = [request]
    for prefix in prefixes:
        stem = "/" + prefix.strip("/")
        if request.path == stem or request.path.startswith(stem + "/"):
            out.insert(0, replace(request, path=request.path.removeprefix(stem) or "/"))
    return out


def _ordered(listeners: Sequence[Listener], request: RequestLine) -> list[Listener]:
    if request.port:
        same = [s for s in listeners if s.port == request.port]
        return same or [s for s in listeners if s.port == 0]
    return sorted(listeners, key=lambda s: (s.protocol not in _SECURE, s.port != 443, s.port))


def fits(match: Match, request: RequestLine) -> bool:
    """Whether every condition holds for the request, as far as the request says."""
    if match.sources:
        return False
    if match.methods and request.method not in match.methods and "*" not in match.methods:
        return False
    # Without a host in the request nothing is known about it, so a rule for one may be meant.
    if match.hosts and request.host and not any(p.fits(request.host) for p in match.hosts):
        return False
    if match.paths and not any(p.fits(request.path) for p in match.paths):
        return False
    for given, wanted in ((request.headers, match.headers), (request.query, match.query)):
        for name, patterns in wanted:
            values = list(given.values()) if name == "*" else [given[name]] if name in given else []
            if not any(not patterns or any(p.fits(v) for p in patterns) for v in values):
                return False
    return True


def _said(request: RequestLine) -> str:
    return f"{request.method} {request.host}{request.path}"


def _reached(balancers: Mapping[str, Balancer]) -> dict[str, set[str]]:
    """Return the balancers each balancer sends requests to."""
    return {
        address: {
            to
            for listener in balancer.listeners
            for rule in listener.rules
            for send in (*rule.sends, *rule.mirrors)
            for to in send.to
            if to in balancers and to != address
        }
        for address, balancer in balancers.items()
    }


def _outermost(balancers: Mapping[str, Balancer], among: Iterable[str]) -> list[str]:
    """Return those of ``among`` that no other of them leads to."""
    reached, chosen = _reached(balancers), list(among)
    inner: set[str] = set()
    for start in chosen:
        waiting, seen = [start], {start}
        while waiting:
            for to in reached[waiting.pop()] - seen:
                seen.add(to)
                waiting.append(to)
        inner |= seen - {start}
    # A circle has no outermost one; then all of them are.
    return [a for a in chosen if a not in inner] or chosen


def _entries(balancers: Mapping[str, Balancer], request: RequestLine) -> list[str]:
    """Return where a request may start."""
    useful = [a for a, b in balancers.items() if any(s.rules for s in b.listeners)]
    if request.host:
        called = [a for a in useful if any(p.fits(request.host) for p in balancers[a].names)]
        if called:
            return _outermost(balancers, called)
        having = [
            a
            for a in useful
            if not balancers[a].hidden
            and any(
                p.fits(request.host)
                for listener in balancers[a].listeners
                for rule in listener.rules
                for match in rule.matches
                for p in match.hosts
            )
        ]
        if having:
            return _outermost(balancers, having)
    return _outermost(balancers, [a for a in useful if not balancers[a].hidden])


def _from(balancers: Mapping[str, Balancer], entry: str, request: RequestLine) -> Followed:
    walk = _Walk(balancers)
    walk.visit(entry, request, Way((), (), 1.0))
    if walk.problem or not walk.ways:
        return Followed(problem=walk.problem or f"{entry} sends it nowhere",
                        specific=walk.specific)  # fmt: skip
    asked = [w for w in walk.ways if not w.mirror]
    shares = live_shares([w.picks for w in asked], [True] * len(asked), [w.count for w in asked])
    ways = [replace(w, share=s) for w, s in zip(asked, shares, strict=True)]
    ways += [w for w in walk.ways if w.mirror]
    return Followed(tuple(ways), notes=tuple(dict.fromkeys(walk.notes)), specific=walk.specific)


def follow(
    balancers: Sequence[Balancer], request: RequestLine, starts: Sequence[str] = ()
) -> Followed:
    """Return the ways a request takes.

    Args:
        balancers: What :func:`~stackweight.load.balancers.read.read_balancers` found.
        request: The request.
        starts: Balancers it comes in at, when the definition says so.
    """
    own = {b.address: b for b in balancers}
    if starts:
        entries = [a for a in starts if a in own]
        entries = entries or [a for a, b in own.items() if b.works in starts and not b.hidden]
        if not entries:
            return Followed(problem=f"the code gives no rules for {', '.join(starts)}")
    else:
        entries = _entries(own, request)
    if not entries:
        return Followed(problem="the code has no load balancer or route that takes requests")
    found = {entry: _from(own, entry, request) for entry in entries}
    good = {a: f for a, f in found.items() if f.ways}
    if not good:
        return next(iter(found.values()))
    for better in (
        {a: f for a, f in good.items() if f.specific},
        {a: f for a, f in good.items() if not own[a].internal},
        {a: f for a, f in good.items() if any(w.at and not w.answered for w in f.ways)},
    ):
        if better:
            good = {a: f for a, f in good.items() if a in better}
    if len(good) > 1:
        listed = sorted(good)
        more = f" and {len(listed) - _MOST_NAMED} more" if len(listed) > _MOST_NAMED else ""
        problem = (
            f"{_said(request)} may come in at {', '.join(listed[:_MOST_NAMED])}{more}; "
            "give a host name in the url, or the balancer in 'path'"
        )
        return Followed(problem=problem)
    entry, result = next(iter(good.items()))
    if request.host and not _knows(own[entry], request.host) and not starts:
        note = f"nothing in the code is called {request.host}; {entry} is the only way in"
        result = replace(result, notes=(note, *result.notes))
    return result


def _knows(balancer: Balancer, host: str) -> bool:
    if any(p.fits(host) for p in balancer.names):
        return True
    return any(
        p.fits(host)
        for listener in balancer.listeners
        for rule in listener.rules
        for match in rule.matches
        for p in match.hosts
    )


def urls_of(balancers: Sequence[Balancer]) -> list[tuple[str, str]]:
    """Return requests that the rules name, each with the balancer that takes it.

    They are examples: ``/api/*`` gives ``GET /api/``. One that no rule takes is left out.
    """
    own = {b.address: b for b in balancers}
    out: dict[str, str] = {}
    for address in _entries(own, RequestLine()):
        called = [n.text for n in own[address].names if "*" not in n.text and "." in n.text]
        host = next((n for n in called if not n.endswith((".svc", ".svc.cluster.local"))), "")
        for match in _matches(own, address):
            for url in _examples(match, host):
                if taken := _taken(balancers, url, address):
                    out.setdefault(taken, address)
    return list(out.items())


def _matches(own: Mapping[str, Balancer], entry: str) -> Iterable[Match]:
    """Yield the conditions of every rule that requests from ``entry`` on may meet."""
    waiting, seen = [entry], {entry}
    while waiting:
        rules = [r for listener in own[waiting.pop(0)].listeners for r in listener.rules]
        for rule in rules:
            if not (rule.answers or rule.unread):
                yield from rule.matches or (Match(),)
            following = {to for send in rule.sends for to in send.to if to in own} - seen
            seen |= following
            waiting += sorted(following)


def _taken(balancers: Sequence[Balancer], url: str, address: str) -> str:
    """Return the url with the scheme that a listener serves, or nothing when none does."""
    for text in (url, url.replace("https://", "http://")):
        found = follow(balancers, RequestLine.read(text), [address])
        if any(not w.answered for w in found.ways):
            return text
    return ""


def _examples(match: Match, host: str) -> list[str]:
    if match.sources or match.headers or match.query or match.unreadable:
        return []
    methods = match.methods[:2] or ("GET",)
    paths = [p.example for p in match.paths] or ["/"]
    hosts = [p.text for p in match.hosts if "*" not in p.text] or [host]
    return [
        f"{'GET' if m == '*' else m} {f'https://{h}' if h else ''}/{p.removeprefix('/')}"
        for m in methods
        for h in hosts
        for p in paths
    ]
