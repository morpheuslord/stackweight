"""Kubernetes: Ingress, Gateway API, Istio, SMI, and the pods behind a Service.

- An Ingress takes the longest path that fits, an exact one before a prefix of the same length, and
  ``*.example.com`` stands for one label (https://kubernetes.io/docs/concepts/services-networking/
  ingress/, read on 2026-12-26). Objects that share a load balancer or a class are one to clients.
- ingress-nginx looks at a canary's header, then its cookie, then its weight out of 100
  (https://github.com/kubernetes/ingress-nginx, docs/user-guide/nginx-configuration/annotations.md).
- An HTTPRoute goes by an exact path, the longest prefix, a method, then the number of headers and
  of query parameters; a weight is 1 when none is given, and a Service without ready pods answers
  503 for its share, so nothing goes to the others (gateway-api, apis/v1/httproute_types.go).
- A VirtualService uses its first rule that fits; without a percentage all requests are mirrored
  (https://istio.io/latest/docs/reference/config/networking/virtual-service/).
- A Service gives every ready pod the same share, whichever workload started it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from stackweight.kubernetes.states import SERVES
from stackweight.load.balancers.model import (
    Balancer,
    Listener,
    Match,
    Pattern,
    PatternKind,
    Rule,
    Send,
)
from stackweight.load.balancers.naming import Names, blocks, number, strings

__all__ = ["cluster_balancers"]

_NGINX: Final = "nginx.ingress.kubernetes.io/"
_ALB: Final = "alb.ingress.kubernetes.io/"
_ROUTES: Final = "kubernetes_http_route"
_MESH: Final = "kubernetes_virtual_service"
_SPLIT: Final = "kubernetes_traffic_split"
_SUBSETS: Final = "kubernetes_destination_rule"
_WORKLOADS: Final = "kubernetes_"
_MOST_SPLITS: Final = 4


class _Cluster:
    """The Services of a stack by name, and what stands behind each."""

    def __init__(self, names: Names) -> None:
        self.names = names
        self.services = {self.called(a): a for a in names.of_type("kubernetes_service")}
        self.gateways = {self.called(a): a for a in names.of_type("kubernetes_gateway")}
        self.splits: dict[str, str] = {}
        for address in names.of_type(_SPLIT):
            space, _ = self.called(address)
            root = self.service(names.text(address, "service"), space)
            if root is not None:
                self.splits[root] = address
        self.subsets: dict[str, Mapping[str, Any]] = {}
        for address in names.of_type(_SUBSETS):
            space, _ = self.called(address)
            host = self.service(names.text(address, "host"), space)
            found = names.get(address, "subsets")
            if host is not None and isinstance(found, Mapping):
                self.subsets[host] = found

    def called(self, address: str) -> tuple[str, str]:
        """Return an object's namespace and name."""
        space = self.names.text(address, "namespace") or "default"
        return space, self.names.text(address, "name") or address.rpartition(".")[2]

    def service(self, host: str, space: str) -> str | None:
        """Return the Service that a name such as ``cart`` or ``cart.shop.svc`` stands for."""
        parts = host.removesuffix(".cluster.local").removesuffix(".svc").split(".")
        key = (parts[1], parts[0]) if len(parts) == 2 else (space, parts[0])
        return self.services.get(key) if len(parts) <= 2 else None

    def sends(
        self,
        host: str,
        space: str,
        weight: float = 1.0,
        subset: str = "",
        *,
        splits: bool = True,
    ) -> list[Send]:
        """Return the workloads behind a Service, which share by their number of pods."""
        address = self.service(host, space)
        if address is None:
            return [Send((), weight, through=f"Service {host}")]
        if splits and address in self.splits:
            return [Send((self.splits[address],), weight, through=address)]
        found = self.names.across(address, "selector")
        outside = self.names.across(address, "external_name")
        if not found and outside:
            found = self.names.across(outside[0], "selector")
        key = address
        if subset:
            key = f"{address} subset {subset}"
            labels = self.subsets.get(address, {}).get(subset)
            if not isinstance(labels, Mapping):
                return [Send((), weight, through=key)]
            found = [a for a in found if self._has(a, labels)]
        if not found:
            return [Send((), weight, through=key)]
        several = len(found) > 1
        return [
            Send(
                (a,), weight, through=address, counted=several, key=f"{key} {a}" if several else key
            )
            for a in found
        ]

    def _has(self, address: str, labels: Mapping[str, Any]) -> bool:
        own = self.names.get(address, "pod_labels")
        return isinstance(own, Mapping) and all(own.get(k) == v for k, v in labels.items())

    def front(self, address: str) -> str:
        """Return the load balancer that a cloud makes for an entry, when it does."""
        served = strings(self.names.get(address, SERVES))
        found = [s for s in served if not self.names.type_of(s).startswith(_WORKLOADS)]
        return found[0] if found else ""

    def notes(self, sends: Iterable[Send]) -> tuple[str, ...]:
        """Say what a release does for a while, which no steady load shows."""
        out: list[str] = []
        releases = {
            (*self.called(a)[:1], self.names.text(a, "target")): a
            for a in self.names.of_type("kubernetes_canary")
        }
        for send in sends:
            for address in send.to:
                steps = self.names.get(address, "release_steps")
                by = address
                if not steps and (canary := releases.get(self.called(address))) is not None:
                    steps, by = self.names.get(canary, "release_steps"), canary
                if isinstance(steps, list) and steps:
                    shares = ", ".join(f"{number(s, 0):g}%" for s in steps[:6])
                    out.append(
                        f"while {by} releases a version, its new pods get {shares} of these "
                        "requests; without a release it is one group"
                    )
        return tuple(dict.fromkeys(out))


def cluster_balancers(names: Names) -> list[Balancer]:
    """Return every way into the workloads of a cluster."""
    cluster = _Cluster(names)
    return [
        *_ingresses(cluster),
        *_gateways(cluster),
        *_virtual_services(cluster),
        *_splits(cluster),
        *_services(cluster),
    ]


# Ingress -------------------------------------------------------------------------------------


def _host(text: str) -> Pattern:
    return Pattern(text.lower(), "label" if text.startswith("*.") else "exact")


def _ingress_path(rule: Mapping[str, Any]) -> tuple[Pattern, ...]:
    path = rule.get("path")
    if not isinstance(path, str) or path in ("", "/"):
        return () if rule.get("path_type") != "Exact" else (Pattern("/"),)
    if rule.get("path_type") == "Exact":
        return (Pattern(path),)
    if "*" in path:  # an ALB's or a Google load balancer's own way
        return (Pattern(path, "glob"),)
    if any(c in path for c in "()[]|$^"):
        return (Pattern(path, "regex"),)
    return (Pattern(path, "segments"),)


def _notes_of(names: Names, address: str) -> Mapping[str, Any]:
    found = names.get(address, "annotations")
    return found if isinstance(found, Mapping) else {}


def _is_canary(names: Names, address: str) -> bool:
    return str(_notes_of(names, address).get(f"{_NGINX}canary")).lower() == "true"


def _ingresses(cluster: _Cluster) -> list[Balancer]:
    names = cluster.names
    groups: dict[str, list[str]] = {}
    for address in names.of_type("kubernetes_ingress"):
        shared = cluster.front(address) or f"class {names.text(address, 'ingress_class')}"
        groups.setdefault(shared, []).append(address)
    out: list[Balancer] = []
    for shared, found in groups.items():
        found.sort(key=lambda a: (_is_canary(names, a), a))
        canaries: dict[tuple[object, object], tuple[str, Mapping[str, Any]]] = {}
        plain: list[tuple[str, Mapping[str, Any]]] = []
        for address in found:
            is_canary = _is_canary(names, address)
            for rule in names.blocks(address, "rules"):
                if is_canary:
                    canaries.setdefault((rule.get("host"), rule.get("path")), (address, rule))
                else:
                    plain.append((address, rule))
        rules: list[tuple[tuple[object, ...], Rule]] = []
        for address, rule in plain:
            canary = canaries.get((rule.get("host"), rule.get("path")))
            rules += _ingress_rules(cluster, address, rule, canary)
        rules.sort(key=lambda item: item[0])
        works = "" if shared.startswith("class ") else shared
        made = tuple(r for _, r in rules)
        internal = str(_notes_of(names, found[0]).get(f"{_ALB}scheme")) == "internal"
        listeners = (Listener(443, "HTTPS", made, found[0]), Listener(80, "HTTP", made, found[0]))
        for n, address in enumerate(found):
            # Each of them may be named in a definition; the first one is the way in.
            out.append(Balancer(address, "Ingress", listeners, works=works, internal=internal,
                                hidden=n > 0))  # fmt: skip
    return out


def _ingress_rules(
    cluster: _Cluster,
    address: str,
    rule: Mapping[str, Any],
    canary: tuple[str, Mapping[str, Any]] | None,
) -> list[tuple[tuple[object, ...], Rule]]:
    names = cluster.names
    space, _ = cluster.called(address)
    host, path = rule.get("host"), rule.get("path")
    hosts: tuple[Pattern, ...] = (_host(host),) if isinstance(host, str) else ()
    paths = _ingress_path(rule)
    order = (
        not hosts,
        bool(hosts) and hosts[0].kind == "label",
        -len(str(path or "")),
        rule.get("path_type") != "Exact",
    )
    match = Match(hosts, paths)
    label = f"{host or 'any host'}{path or '/'}"
    annotations = _notes_of(names, address)
    service = str(rule.get("service") or "")
    action = annotations.get(f"{_ALB}actions.{service}")
    if rule.get("port") == "use-annotation" and isinstance(action, str):
        return [(order, _annotated(cluster, address, match, label, action))]
    sends = cluster.sends(service, space)
    mirrors: tuple[Send, ...] = ()
    copy = annotations.get(f"{_NGINX}mirror-target")
    notes = list(cluster.notes(sends))
    if isinstance(copy, str) and copy:
        named = copy.partition("://")[2].partition("/")[0].partition(":")[0].partition("$")[0]
        target = cluster.sends(named, space)
        mirrors = tuple(Send(s.to, 1.0, through=s.through) for s in target[:1])
        if not target[0].to:
            notes.append(f"{address} copies requests to {named or copy}, which is not in the code")
            mirrors = ()
    if canary is None:
        plain = (match,) if hosts or paths else ()
        return [((*order, 1), Rule(plain, tuple(sends), address, label, mirrors=mirrors,
                                   notes=tuple(notes)))]  # fmt: skip
    where, other = canary
    own = _notes_of(names, where)
    new = cluster.sends(str(other.get("service") or ""), cluster.called(where)[0])
    out: list[tuple[tuple[object, ...], Rule]] = []
    header = own.get(f"{_NGINX}canary-by-header")
    if isinstance(header, str) and header:
        value = own.get(f"{_NGINX}canary-by-header-value")
        pattern = own.get(f"{_NGINX}canary-by-header-pattern")
        wanted = Pattern(str(value or "always"))
        if not value and pattern:
            wanted = Pattern(str(pattern), "regex")
        chosen = Match(hosts, paths, headers=((header.lower(), (wanted,)),))
        out.append(((*order, 0), Rule((chosen,), tuple(new), where, f"{label}, canary header")))
        if not value and not pattern:
            never = Match(hosts, paths, headers=((header.lower(), (Pattern("never"),)),))
            out.append(((*order, 0), Rule((never,), tuple(sends), address, label)))
    if own.get(f"{_NGINX}canary-by-cookie"):
        notes.append(f"{where} also goes by a cookie, which a url doesn't say")
    whole = number(own.get(f"{_NGINX}canary-weight-total"), 100.0) or 100.0
    weight = min(number(own.get(f"{_NGINX}canary-weight"), 0.0), whole)
    if weight > 0:
        sends = [_scaled(s, whole - weight) for s in sends] + [_scaled(s, weight) for s in new]
        label, address = f"{label}, canary weight {weight:g}", where
    plain = (match,) if hosts or paths else ()
    made = Rule(plain, tuple(sends), address, label, mirrors=mirrors, notes=tuple(notes))
    out.append(((*order, 1), made))
    return out


def _scaled(send: Send, weight: float) -> Send:
    return Send(send.to, weight * send.weight, send.rank, send.through, send.counted, send.key)


def _annotated(cluster: _Cluster, address: str, match: Match, label: str, text: str) -> Rule:
    """Read an action of the AWS load balancer controller, a JSON document in an annotation."""
    try:
        action = json.loads(text)
    except (ValueError, RecursionError):
        action = None
    if not isinstance(action, Mapping):
        return Rule((match,), source=address, label=label, unread="its action is no JSON")
    action = {str(k).lower(): v for k, v in action.items()}
    kind = str(action.get("type") or "forward").lower()
    if kind == "redirect":
        return Rule((match,), source=address, label=label, answers="a redirect")
    if kind == "fixed-response":
        return Rule((match,), source=address, label=label, answers="an answer of its own")
    space, _ = cluster.called(address)
    config = action.get("forwardconfig")
    listed = []
    if isinstance(config, Mapping):
        listed = blocks({str(k).lower(): v for k, v in config.items()}.get("targetgroups"))
    sends: list[Send] = []
    for block in listed:
        target = {str(k).lower(): v for k, v in block.items()}
        weight = number(target.get("weight"), 1.0)
        if isinstance(name := target.get("servicename"), str):
            sends += cluster.sends(name, space, weight)
        else:
            groups = cluster.names.named(target.get("targetgrouparn"), "aws_lb_target_group")
            sends.append(Send((), weight, through=groups[0] if groups else "a target group"))
    if not sends:
        why = "its action names no target group"
        return Rule((match,), source=address, label=label, unread=why)
    return Rule((match,), tuple(sends), address, label)


# Gateway API and meshes ----------------------------------------------------------------------


def _pattern(value: object) -> Pattern:
    kind, text = value if isinstance(value, list) and len(value) == 2 else ("exact", value)
    kinds: dict[str, PatternKind] = {"prefix": "prefix", "segments": "segments", "regex": "regex"}
    return Pattern(str(text), kinds.get(str(kind), "exact"))


def _pairs(value: object) -> tuple[tuple[str, tuple[Pattern, ...]], ...]:
    out: list[tuple[str, tuple[Pattern, ...]]] = []
    for item in value if isinstance(value, list) else ():
        if isinstance(item, list) and len(item) == 3:
            name, kind, text = item
            out.append((str(name).lower(), () if kind == "any" else (_pattern([kind, text]),)))
    return tuple(out)


def _match(block: Mapping[str, Any], hosts: tuple[Pattern, ...]) -> Match:
    path = block.get("path")
    method = block.get("method")
    own = (_pattern(block["host"]),) if block.get("host") else hosts
    # A prefix of the whole path takes every request.
    everything = isinstance(path, list) and path[0] in ("segments", "prefix") and path[1] == "/"
    return Match(
        own,
        () if path is None or everything else (_pattern(path),),
        (str(method).upper(),) if method else (),
        _pairs(block.get("headers")),
        _pairs(block.get("query")),
    )


def _rule(
    cluster: _Cluster,
    address: str,
    block: Mapping[str, Any],
    matches: tuple[Match, ...],
    label: str,
) -> Rule:
    space, _ = cluster.called(address)
    if answers := block.get("answers"):
        return Rule(matches, source=address, label=label, answers=str(answers))

    def places(blocks_: Sequence[Mapping[str, Any]], *, copies: bool) -> list[Send]:
        out: list[Send] = []
        for target in blocks_:
            where = str(target.get("namespace") or space)
            default = 100.0 if len(blocks_) == 1 and not copies else 1.0
            weight = number(target.get("percent"), 100.0) / 100 if copies else number(
                target.get("weight"), default
            )  # fmt: skip
            named, subset = str(target.get("service")), str(target.get("subset") or "")
            found = cluster.sends(named, where, weight, subset)
            out += found[:1] if copies else found
        return out

    sends = places(blocks(block.get("targets")), copies=False)
    mirrors = [s for s in places(blocks(block.get("mirrors")), copies=True) if s.to]
    if not sends:
        return Rule(matches, source=address, label=label, answers="an error: it names no backend")
    notes = cluster.notes(sends)
    return Rule(matches, tuple(sends), address, label, mirrors=tuple(mirrors), notes=notes)


def _precedence(match: Match) -> tuple[object, ...]:
    """Sort the matches of the Gateway API: the first in this order is the one that counts."""
    path = match.paths[0] if match.paths else Pattern("/", "segments")
    host = match.hosts[0] if match.hosts else None
    named = 0 if host is None else -len(host.text)
    return (
        host is None or "*" in host.text,
        named,
        path.kind != "exact",
        -len(path.text),
        not match.methods,
        -len(match.headers),
        -len(match.query),
    )


def _route_rules(cluster: _Cluster, address: str) -> list[tuple[tuple[object, ...], Rule]]:
    hosts = tuple(Pattern(h.lower(), "glob") for h in strings(cluster.names.get(address, "hosts")))
    out: list[tuple[tuple[object, ...], Rule]] = []
    for n, block in enumerate(cluster.names.blocks(address, "routes")):
        for one in blocks(block.get("matches")) or [{}]:
            for host in hosts or (None,):
                match = _match(one, (host,) if host is not None else ())
                matches = (match,) if match != Match() else ()
                label = f"rule {n + 1}" + (f", {match.paths[0].text}" if match.paths else "")
                rule = _rule(cluster, address, block, matches, label)
                out.append(((*_precedence(match), address, n), rule))
    return out


def _gateways(cluster: _Cluster) -> list[Balancer]:
    names = cluster.names
    by_gateway: dict[str, list[str]] = {}
    meshed: list[str] = []
    for route in names.of_type(_ROUTES):
        space, _ = cluster.called(route)
        for parent in names.blocks(route, "parents"):
            where = str(parent.get("namespace") or space)
            if parent.get("kind") == "Service":
                service = cluster.service(str(parent.get("name")), where)
                if service is not None:
                    meshed.append(route)
                    by_gateway.setdefault(service, []).append(route)
                continue
            gateway = cluster.gateways.get((where, str(parent.get("name"))))
            if gateway is not None:
                by_gateway.setdefault(gateway, []).append(route)
    out: list[Balancer] = []
    for address, routes in by_gateway.items():
        rules = [r for route in dict.fromkeys(routes) for r in _route_rules(cluster, route)]
        rules.sort(key=lambda item: item[0])
        made = tuple(rule for _, rule in rules)
        if names.type_of(address) == "kubernetes_service":
            # Calls to a Service inside a mesh go by the routes that have it as their parent.
            listener = Listener(rules=made, source=address)
            out.append(Balancer(routes[0], "mesh route", (listener,), _known_as(cluster, address),
                                carries=False, hidden=True))  # fmt: skip
            continue
        ports = [
            (int(number(b.get("port"), 0)), str(b.get("protocol") or "").upper())
            for b in names.blocks(address, "listeners")
        ]
        listeners = tuple(
            Listener(p, protocol, made, address) for p, protocol in ports or [(0, "")]
        )
        out.append(Balancer(address, "Gateway", listeners, works=cluster.front(address)))
    return out


def _known_as(cluster: _Cluster, address: str) -> tuple[Pattern, ...]:
    space, name = cluster.called(address)
    return tuple(
        Pattern(n)
        for n in (
            name,
            f"{name}.{space}",
            f"{name}.{space}.svc",
            f"{name}.{space}.svc.cluster.local",
        )
    )


def _virtual_services(cluster: _Cluster) -> list[Balancer]:
    names = cluster.names
    entry = next(
        (
            a
            for a in names.of_type("kubernetes_service")
            if "istio" in cluster.called(a)[1] and "gateway" in cluster.called(a)[1]
        ),
        "",
    )
    out: list[Balancer] = []
    for address in names.of_type(_MESH):
        space, _ = cluster.called(address)
        outside = [g for g in strings(names.get(address, "gateways")) if g != "mesh"]
        hosts: list[Pattern] = []
        for host in strings(names.get(address, "hosts")):
            service = cluster.service(host, space)
            hosts += _known_as(cluster, service) if service else (Pattern(host.lower(), "glob"),)
        rules: list[Rule] = []
        for n, block in enumerate(names.blocks(address, "routes")):
            matches = tuple(_match(m, ()) for m in blocks(block.get("matches")))
            matches = () if Match() in matches else matches
            rules.append(_rule(cluster, address, block, matches, f"rule {n + 1}"))
        front = cluster.front(entry) if entry and outside else ""
        listener = Listener(rules=tuple(rules), source=address)
        out.append(
            Balancer(address, "VirtualService", (listener,), tuple(hosts), carries=bool(front),
                     works=front, hidden=not outside)
        )  # fmt: skip
    return out


def _splits(cluster: _Cluster) -> list[Balancer]:
    names = cluster.names
    out: list[Balancer] = []
    for root, address in cluster.splits.items():
        space, _ = cluster.called(address)
        sends = [
            send
            for block in names.blocks(address, "targets")
            for send in cluster.sends(
                str(block.get("service")), space, number(block.get("weight"), 0.0), splits=False
            )
        ]
        rule = Rule((), tuple(sends), address, "weights", notes=cluster.notes(sends))
        listener = Listener(rules=(rule,), source=address)
        out.append(Balancer(address, "traffic split", (listener,), _known_as(cluster, root),
                            carries=False, hidden=True))  # fmt: skip
    return out


def _services(cluster: _Cluster) -> list[Balancer]:
    names = cluster.names
    routed = {
        s
        for route in names.of_type(_ROUTES)
        for p in names.blocks(route, "parents")
        if p.get("kind") == "Service"
        and (s := cluster.service(str(p.get("name")), str(p.get("namespace")
                                  or cluster.called(route)[0]))) is not None
    }  # fmt: skip
    out: list[Balancer] = []
    for (space, name), address in cluster.services.items():
        if address in cluster.splits or address in routed:
            continue
        sends = cluster.sends(name, space)
        if not sends[0].to:
            continue
        works = cluster.front(address)
        rule = Rule((), tuple(sends), address, "its pods", notes=cluster.notes(sends))
        annotations = _notes_of(names, address)
        inside = any(
            ("internal" in k.lower() and str(v).lower() not in ("false", ""))
            or (k.endswith("load-balancer-scheme") and v == "internal")
            for k, v in annotations.items()
        )
        out.append(
            Balancer(address, "Service", (Listener(rules=(rule,), source=address),),
                     _known_as(cluster, address), carries=bool(works), works=works,
                     internal=inside, hidden=not works)
        )  # fmt: skip
    return out
