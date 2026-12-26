"""Google Cloud's load balancers: forwarding rule, proxy, URL map, backend service, backends.

From the URL maps overview (https://docs.cloud.google.com/load-balancing/docs/url-map-concepts,
read on 2026-12-26): a host has one host rule, and one that has none goes to the default service;
of path rules an exact one wins, then the longest; route rules are looked at in the order of their
priority. From the backend services overview (https://docs.cloud.google.com/load-balancing/docs/
backend-service): backends of one service share by their target capacity, which the capacity
scaler changes, and "new requests are distributed by overfilling proportionally" once all are
full. Backends without a healthy instance leave that list. No page says that a share of
``weighted_backend_services`` moves to another service when all of its backends fail, so it stays.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.load.balancers.model import Balancer, Listener, Match, Pattern, Rule, Send
from stackweight.load.balancers.naming import Names, blocks, first, number, strings

__all__ = ["forwarding_rules", "services"]

_RULES: Final = ("google_compute_global_forwarding_rule", "google_compute_forwarding_rule")
_PROXIES: Final = tuple(
    f"google_compute_{region}target_{kind}_proxy"
    for region in ("", "region_")
    for kind in ("http", "https", "tcp", "ssl", "grpc")
)
_MAPS: Final = ("google_compute_url_map", "google_compute_region_url_map")
_SERVICES: Final = ("google_compute_backend_service", "google_compute_region_backend_service")
_BUCKETS: Final = ("google_compute_backend_bucket",)
_GROUPS: Final = (
    "google_compute_instance_group_manager", "google_compute_region_instance_group_manager",
    "google_compute_instance_group",
)  # fmt: skip
_ENDPOINTS: Final = (
    "google_compute_region_network_endpoint_group", "google_compute_network_endpoint_group",
    "google_compute_global_network_endpoint_group",
)  # fmt: skip
_SERVERLESS: Final = (
    ("cloud_run", "service", ("google_cloud_run_v2_service", "google_cloud_run_service")),
    ("cloud_function", "function", ("google_cloudfunctions2_function",
                                    "google_cloudfunctions_function")),
    ("app_engine", "service", ("google_app_engine_standard_app_version",
                               "google_app_engine_flexible_app_version")),
)  # fmt: skip


def forwarding_rules(names: Names) -> list[Balancer]:
    """Return a balancer for each forwarding rule that leads to something."""
    out: list[Balancer] = []
    for address in names.of_type(*_RULES):
        port = next(iter(strings(names.get(address, "port_range"))), "")
        ports = strings(names.get(address, "ports"))
        number_ = int(number((port or (ports[0] if ports else "")).partition("-")[0], 0))
        rules, protocol = _behind(names, address)
        if rules:
            internal = names.text(address, "load_balancing_scheme").upper().startswith("INTERNAL")
            listener = Listener(number_, protocol, tuple(rules), address)
            hosts = tuple(
                Pattern(p.text, p.kind)
                for r in rules
                for m in r.matches
                for p in m.hosts
                if p.text != "*"
            )
            out.append(
                Balancer(address, "Google Cloud load balancer", (listener,), hosts,
                         internal=internal)
            )  # fmt: skip
    return out


def _behind(names: Names, address: str) -> tuple[list[Rule], str]:
    direct = names.one(address, "backend_service", *_SERVICES)
    if direct is not None:
        return [Rule((), (_service(names, direct),), direct, "backend service")], "TCP"
    proxy = names.one(address, "target", *_PROXIES)
    if proxy is None:
        return [], ""
    secure = "https" in names.type_of(proxy) or "ssl" in names.type_of(proxy)
    protocol = "HTTPS" if secure else "HTTP"
    plain = names.one(proxy, "backend_service", *_SERVICES)
    if plain is not None:
        return [Rule((), (_service(names, plain),), plain, "backend service")], "TCP"
    url_map = names.one(proxy, "url_map", *_MAPS)
    return (_map(names, url_map) if url_map else []), protocol


def _map(names: Names, address: str) -> list[Rule]:
    matchers = {str(m.get("name")): m for m in names.blocks(address, "path_matcher")}
    out: list[Rule] = []
    hosts = names.blocks(address, "host_rule")
    # A host written out in full before one with a wildcard.
    hosts.sort(key=lambda h: any("*" in host for host in strings(h.get("hosts"))))
    for host in hosts:
        patterns = tuple(Pattern(h.lower(), "glob") for h in strings(host.get("hosts")))
        matcher = matchers.get(str(host.get("path_matcher")))
        if matcher is not None:
            out += _matcher(names, address, matcher, patterns)
    top = {
        "service": names.get(address, "default_service"),
        "route_action": names.get(address, "default_route_action"),
        "url_redirect": names.get(address, "default_url_redirect"),
    }
    out.append(_action(names, address, top, (), "default service", "default_service"))
    return out


def _matcher(
    names: Names, address: str, matcher: Mapping[str, Any], hosts: tuple[Pattern, ...]
) -> list[Rule]:
    named = str(matcher.get("name"))
    found: list[tuple[tuple[int, int], Rule]] = []
    for rule in blocks(matcher, "path_rule"):
        for path in strings(rule.get("paths")):
            whole = not path.endswith("*")
            pattern = Pattern(path if whole else path[:-1], "exact" if whole else "prefix")
            match = Match(hosts, (pattern,))
            label = f"{named}: path {path}"
            made = _action(names, address, rule, (match,), label, "path_matcher")
            found.append(((0 if whole else 1, -len(path)), made))
    found.sort(key=lambda item: item[0])
    out = [rule for _, rule in found]
    routes = blocks(matcher, "route_rules")
    for rule in sorted(routes, key=lambda r: number(r.get("priority"), 0)):
        matches = tuple(_route_match(m, hosts) for m in blocks(rule, "match_rules"))
        label = f"{named}: priority {number(rule.get('priority'), 0):g}"
        out.append(_action(names, address, rule, matches or (Match(hosts),), label, "path_matcher"))
    default = {
        "service": matcher.get("default_service"),
        "route_action": matcher.get("default_route_action"),
        "url_redirect": matcher.get("default_url_redirect"),
    }
    label = f"{named}: default service"
    out.append(_action(names, address, default, (Match(hosts),), label, "path_matcher"))
    return out


def _route_match(block: Mapping[str, Any], hosts: tuple[Pattern, ...]) -> Match:
    paths: list[Pattern] = []
    for name, kind in (
        ("prefix_match", "prefix"), ("full_path_match", "exact"),
        ("path_template_match", "template"), ("regex_match", "regex"),
    ):  # fmt: skip
        value = block.get(name)
        if isinstance(value, str) and value:
            paths.append(Pattern(value, kind))  # type: ignore[arg-type]
    headers = tuple(_header(h) for h in blocks(block, "header_matches"))
    query = tuple(
        (str(q.get("name")), _values(q)) for q in blocks(block, "query_parameter_matches")
    )
    return Match(hosts, tuple(paths), headers=headers, query=query)


def _values(block: Mapping[str, Any]) -> tuple[Pattern, ...]:
    out: list[Pattern] = []
    for name, kind in (("exact_match", "exact"), ("prefix_match", "prefix"),
                       ("regex_match", "regex")):  # fmt: skip
        value = block.get(name)
        if isinstance(value, str) and value:
            out.append(Pattern(value, kind))  # type: ignore[arg-type]
    if isinstance(suffix := block.get("suffix_match"), str) and suffix:
        out.append(Pattern("*" + suffix, "glob"))
    return tuple(out)


def _header(block: Mapping[str, Any]) -> tuple[str, tuple[Pattern, ...]]:
    return str(block.get("header_name")).lower(), _values(block)


def _action(
    names: Names,
    address: str,
    block: Mapping[str, Any],
    matches: tuple[Match, ...],
    label: str,
    setting: str,
) -> Rule:
    if blocks(block.get("url_redirect")):
        return Rule(matches, source=address, label=label, answers="a redirect")
    action = first(block.get("route_action"))
    weighted = blocks(action, "weighted_backend_services")
    listed = [
        (_one(names, b.get("backend_service")), number(b.get("weight"), 0.0)) for b in weighted
    ]
    mirrors: list[Send] = []
    for copy in blocks(action, "request_mirror_policy"):
        to = _one(names, copy.get("backend_service"))
        percent = number(copy.get("mirror_percent"), 100.0)
        if to is not None:
            send = _service(names, to)
            mirrors.append(Send(send.to, percent / 100, through=to))
    single = _one(names, block.get("service"))
    if not listed and single is None:
        linked = names.used(address, *_SERVICES, *_BUCKETS, attribute=setting)
        single = linked[0] if len(linked) == 1 else None
    if not listed:
        listed = [(single, 1.0)]
    if any(service is None for service, _ in listed):
        return Rule(matches, source=address, label=label,
                    unread="the backend service it uses is not in the code")  # fmt: skip
    sends = tuple(_service(names, s, weight) for s, weight in listed if s is not None)
    return Rule(matches, sends, address, label, mirrors=tuple(mirrors))


def _one(names: Names, value: object) -> str | None:
    found = names.named(value, *_SERVICES, *_BUCKETS)
    return found[0] if found else None


def _service(names: Names, address: str, weight: float = 1.0) -> Send:
    """Return a backend service as a place of its own, whose rule divides among its backends."""
    if names.type_of(address) in _BUCKETS:
        bucket = names.one(address, "bucket_name", "google_storage_bucket")
        return Send((bucket,) if bucket else (), weight, through=address)
    return Send((address,), weight, through=address)


def services(names: Names) -> list[Balancer]:
    """Return the backend services, each with one rule that divides requests among its backends."""
    out: list[Balancer] = []
    for address in names.of_type(*_SERVICES):
        sends: list[Send] = []
        regions: set[str] = set()
        for n, backend in enumerate(names.blocks(address, "backend")):
            to = _members(names, backend.get("group"))
            scaler = number(backend.get("capacity_scaler"), 1.0)
            each = number(backend.get("max_rate_per_instance"), 0.0) or number(
                backend.get("max_connections_per_instance"), 0.0
            )
            whole = number(backend.get("max_rate"), 0.0) or number(
                backend.get("max_connections"), 0.0
            )
            regions |= {r for a in to if (r := names.region_of(a)) is not None}
            sends.append(
                Send(
                    tuple(to),
                    scaler * (each or whole or 1.0),
                    1 if backend.get("failover") is True else 0,
                    through=address,
                    counted=not whole or bool(each),
                    key=f"{address} {to[0] if to else n}",
                )
            )
        if len(sends) == 1:
            only = sends[0]
            sends = [Send(only.to, through=address, key=only.key)]
        notes = (
            f"{address} sends callers to the nearest region, which the code doesn't say; they are "
            "divided by capacity",
        )
        rule = Rule((), tuple(sends) or (Send((), through=address),), address, "backends",
                    fails_over=len(sends) > 1,
                    notes=notes if len(regions) > 1 else ())  # fmt: skip
        out.append(Balancer(address, "backend service", (Listener(rules=(rule,)),), carries=False))
    return out


def _members(names: Names, value: object) -> list[str]:
    """Return the group of instances, or the serverless service, that a backend stands for."""
    found = names.named(value, *_GROUPS, *_ENDPOINTS)
    if not found:
        return []
    address = found[0]
    if names.type_of(address) not in _ENDPOINTS:
        if names.type_of(address) == "google_compute_instance_group":
            servers = names.named(names.get(address, "instances"), "google_compute_instance")
            return servers or names.used(address, "google_compute_instance") or [address]
        return [address]
    for block, name, types in _SERVERLESS:
        inside = first(names.get(address, block))
        service = names.named(inside.get(name), *types) or names.used(address, *types)
        if inside and service:
            return service[:1]
    members = [
        server
        for endpoint in names.users(address, "google_compute_network_endpoint")
        for server in names.used(endpoint, "google_compute_instance")
    ]
    return members
