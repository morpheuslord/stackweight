"""What stands before the load balancers of AWS: Route 53, CloudFront, Global Accelerator, APIs.

Read on 2026-12-26:

- Route 53 picks a record by its weight and picks again while the record is not healthy; when none
  is, all count as healthy (https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/
  health-checks-how-route-53-chooses-records.html). A record without a health check always is.
- CloudFront looks at its behaviours in order, the default one last. An origin group gets every
  request at its first origin, and only GET, HEAD and OPTIONS go on to the second one
  (https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/
  high_availability_origin_failover.html).
- An HTTP API takes the most specific route: a full match, then a greedy path variable, then
  ``$default`` (https://docs.aws.amazon.com/apigateway/latest/developerguide/
  http-api-develop-routes.html).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from stackweight.load.balancers.model import Balancer, Listener, Match, Pattern, Rule, Send
from stackweight.load.balancers.naming import Names, blocks, first, noticed, number, strings

__all__ = ["accelerators", "apis", "distributions", "records"]

_ALIASED: Final = (
    "aws_lb", "aws_elb", "aws_cloudfront_distribution", "aws_apigatewayv2_api",
    "aws_api_gateway_rest_api", "aws_globalaccelerator_accelerator", "aws_s3_bucket",
    "aws_lambda_function", "aws_apprunner_service",
)  # fmt: skip
_DOMAINS: Final = ("aws_apigatewayv2_domain_name", "aws_api_gateway_domain_name")
_ADDRESS_RECORDS: Final = frozenset({"A", "AAAA", "CNAME", "HTTPS", ""})
_NEAREST: Final = ("latency_routing_policy", "geolocation_routing_policy",
                   "geoproximity_routing_policy")  # fmt: skip
# Checks every 30 seconds and three failures in a row, where the code says nothing (the defaults of
# the Terraform provider and of Global Accelerator); an alias to a balancer is kept 60 seconds.
_EVERY: Final = 30.0
_FAILS: Final = 3.0
_ALIAS_KEPT: Final = 60.0
_CLOUDFRONT_OVER: Final = ("GET", "HEAD", "OPTIONS")


def _front(names: Names, value: object, address: str = "", attribute: str = "") -> list[str]:
    """Return the resource that a host name or an alias leads to."""
    found = names.named(value, *_ALIASED)
    for domain in names.named(value, *_DOMAINS):
        found += _mapped(names, domain)
    if not found and attribute:
        found = names.used(address, *_ALIASED, attribute=attribute)
        for domain in names.used(address, *_DOMAINS, attribute=attribute):
            found += _mapped(names, domain)
    # A bucket's website or its access point, a function's url or alias: what they belong to.
    for other in names.in_text(value) if not found else ():
        found += names.used(other, *_ALIASED)
    return list(dict.fromkeys(found))[:1]


def _mapped(names: Names, domain: str) -> list[str]:
    out: list[str] = []
    for mapping in names.of_type("aws_apigatewayv2_api_mapping"):
        if names.one(mapping, "domain_name", *_DOMAINS) == domain:
            out += names.named(names.get(mapping, "api_id"), "aws_apigatewayv2_api")
    for mapping in names.of_type("aws_api_gateway_base_path_mapping"):
        if names.one(mapping, "domain_name", *_DOMAINS) == domain:
            api = names.one(mapping, "api_id", "aws_api_gateway_rest_api") or names.one(
                mapping, "rest_api_id", "aws_api_gateway_rest_api"
            )
            out += [api] if api else []
    return out


# Route 53 ------------------------------------------------------------------------------------


def records(names: Names) -> list[Balancer]:
    """Return a balancer for each name that Route 53 answers with something of the stack."""
    groups: dict[str, list[str]] = {}
    for address in names.of_type("aws_route53_record"):
        if names.text(address, "type").upper() in _ADDRESS_RECORDS:
            called = _record_name(names, address)
            if called:
                groups.setdefault(called, []).append(address)
    out: list[Balancer] = []
    for called, found in sorted(groups.items()):
        # The records for IPv6 beside those for IPv4 say the same thing again.
        plain = [a for a in found if names.text(a, "type").upper() != "AAAA"] or found
        rule = _record_rule(names, sorted(plain))
        if any(send.to for send in rule.sends):
            pattern = Pattern(called, "glob" if "*" in called else "exact")
            listener = Listener(rules=(rule,), source=plain[0])
            out.append(Balancer(plain[0], "DNS record", (listener,), (pattern,), carries=False))
    return out


def _record_name(names: Names, address: str) -> str:
    called = names.text(address, "name").rstrip(".").lower()
    if "${" in called:
        return ""
    zone = names.one(address, "zone_id", "aws_route53_zone") or names.one(
        address, "zone_name", "aws_route53_zone"
    )
    domain = (names.text(zone, "name") if zone else names.text(address, "zone")).rstrip(".").lower()
    if domain and "${" not in domain and not (called == domain or called.endswith("." + domain)):
        return f"{called}.{domain}" if called and called != "@" else domain
    return called


def _servers(names: Names, address: str) -> list[str]:
    """Return the servers whose own addresses a record lists; callers pick any of them."""
    listed = names.named(names.get(address, "records"), "aws_instance", "aws_eip")
    found = listed or names.used(address, "aws_instance", "aws_eip", attribute="records")
    out: list[str] = []
    for one in found:
        if names.type_of(one) == "aws_eip":
            server = names.one(one, "instance", "aws_instance")
            out += [server] if server else []
        else:
            out.append(one)
    return list(dict.fromkeys(out))


def _record_rule(names: Names, group: Sequence[str]) -> Rule:
    sends: list[Send] = []
    notes: list[str] = []
    healthy: list[bool] = []
    late: list[float] = []
    for address in group:
        alias = first(names.get(address, "alias"))
        value = alias.get("name") or next(iter(strings(names.get(address, "records"))), None)
        attribute = "alias" if alias else "records"
        to = tuple(_front(names, value, address, attribute) or _servers(names, address))
        weighted = first(names.get(address, "weighted_routing_policy"))
        weight = number(weighted.get("weight", names.get(address, "weight")), 1.0)
        role = str(first(names.get(address, "failover_routing_policy")).get("type") or "").upper()
        rank = 1 if role == "SECONDARY" else 0
        sends.append(Send(to, weight, rank, through=address))
        checked = names.get(address, "health_check_id") is not None
        check = names.one(address, "health_check_id", "aws_route53_health_check")
        if check is not None:
            every = number(names.get(check, "request_interval"), _EVERY)
            fails = number(names.get(check, "failure_threshold"), _FAILS)
            late.append(noticed(every, fails, number(names.get(address, "ttl"), _ALIAS_KEPT)))
        healthy.append(checked or alias.get("evaluate_target_health") is True)
        nearest = next((n for n in _NEAREST if blocks(names.get(address, n))), None)
        if nearest is not None and len(group) > 1 and not notes:
            notes.append(
                f"{address} answers callers by where they are, which the code doesn't say; "
                "they are divided evenly"
            )
    said = "records" if len(group) > 1 else "record"
    return Rule(
        sends=tuple(sends),
        source=group[0],
        label=said,
        fails_over=len(group) > 1 and any(healthy),
        notices=max(late, default=None),
        notes=tuple(notes),
    )


# CloudFront ----------------------------------------------------------------------------------


def distributions(names: Names) -> list[Balancer]:
    """Return the CloudFront distributions, with a rule for each behaviour."""
    out: list[Balancer] = []
    for address in names.of_type("aws_cloudfront_distribution"):
        origins = {
            str(o.get("origin_id") or o.get("id")): o for o in names.blocks(address, "origin")
        }
        groups = {str(g.get("origin_id")): g for g in names.blocks(address, "origin_group")}
        rules = [
            _behaviour(names, address, block, origins, groups)
            for block in (
                names.blocks(address, "ordered_cache_behavior")
                or names.blocks(address, "cache_behaviors")  # as Ansible writes them
            )
        ]
        default = first(names.get(address, "default_cache_behavior"))
        if default:
            rules.append(_behaviour(names, address, default, origins, groups))
        aliases = tuple(
            Pattern(a.lower(), "glob")
            for a in strings(names.get(address, "aliases"))
            if "${" not in a
        )
        listener = Listener(0, "HTTPS", tuple(rules), address)
        out.append(Balancer(address, "CloudFront", (listener,), aliases))
    return out


def _behaviour(
    names: Names,
    address: str,
    block: Mapping[str, Any],
    origins: Mapping[str, Mapping[str, Any]],
    groups: Mapping[str, Mapping[str, Any]],
) -> Rule:
    path = block.get("path_pattern")
    matches: tuple[Match, ...] = ()
    label = "default behaviour"
    if isinstance(path, str):
        matches = (Match(paths=(Pattern("/" + path.lstrip("/"), "glob"),)),)
        label = f"behaviour {path}"
    wanted = str(block.get("target_origin_id"))
    group = groups.get(wanted)
    listed = [str(m.get("origin_id")) for m in blocks(group, "member")] if group else [wanted]
    sends: list[Send] = []
    for rank, name in enumerate(listed):
        origin = origins.get(name)
        if origin is None and len(origins) == 1:
            origin = next(iter(origins.values()))
        domain = origin.get("domain_name") if origin is not None else None
        prefix = str(origin.get("origin_path") or "") if origin is not None else ""
        to = _front(names, domain) or _by_host(names, domain)
        said = domain if isinstance(domain, str) and "${" not in domain else f"origin {name}"
        sends.append(Send(tuple(to), 1.0, rank, through=said, key=name, prefix=prefix))
    return Rule(
        matches,
        tuple(sends),
        address,
        label,
        fails_over=len(sends) > 1,
        notices=0.0,  # each request tries the first origin, then the second
        methods_over=_CLOUDFRONT_OVER,
    )


def _by_host(names: Names, host: object) -> list[str]:
    """Return the record of the stack that answers for an origin's host name."""
    if not isinstance(host, str) or "${" in host:
        return []
    for address in names.of_type("aws_route53_record"):
        if _record_name(names, address) == host.lower().rstrip("."):
            alias = first(names.get(address, "alias"))
            value = alias.get("name") or next(iter(strings(names.get(address, "records"))), None)
            return _front(names, value, address, "alias" if alias else "records")
    return []


# Global Accelerator --------------------------------------------------------------------------


def accelerators(names: Names) -> list[Balancer]:
    """Return the accelerators, whose endpoint groups share by dial and endpoints by weight."""
    listeners = names.by_owner(
        ("aws_globalaccelerator_listener",), "accelerator_arn", "aws_globalaccelerator_accelerator"
    )
    groups = names.by_owner(
        ("aws_globalaccelerator_endpoint_group",), "listener_arn", "aws_globalaccelerator_listener"
    )
    out: list[Balancer] = []
    for address in names.of_type("aws_globalaccelerator_accelerator"):
        made: list[Listener] = []
        for listener in listeners.get(address, []):
            sends: list[Send] = []
            late: list[float] = []
            inside = groups.get(listener, [])
            for group in inside:
                dial = number(names.get(group, "traffic_dial_percentage"), 100.0)
                points = [
                    (names.in_text(p.get("endpoint_id"))[:1], number(p.get("weight"), 128.0))
                    for p in names.blocks(group, "endpoint_configuration")
                ]
                total = sum(w for _, w in points) or 1.0
                checks = number(names.get(group, "health_check_interval_seconds"), _EVERY)
                late.append(noticed(checks, number(names.get(group, "threshold_count"), _FAILS)))
                sends += [
                    Send(tuple(to), dial * w / total, through=group, key=f"{group} {n}")
                    for n, (to, w) in enumerate(points)
                ]
            notes = (
                f"{address} sends callers to the nearest region, which the code doesn't say; "
                "they are divided by the traffic dials",
            )
            rule = Rule(sends=tuple(sends), source=listener, label="endpoint groups",
                        fails_over=True, notices=max(late, default=None),
                        notes=notes if len(inside) > 1 else ())  # fmt: skip
            ports = first(names.get(listener, "port_range"))
            made.append(Listener(int(number(ports.get("from_port"), 0)), "TCP", (rule,), listener))
        out.append(Balancer(address, "Global Accelerator", tuple(made)))
    return out


# API Gateway ---------------------------------------------------------------------------------

_INTEGRATED: Final = re.compile(r"functions/(?P<arn>.+?)/invocations")
_ANY: Final = "x-amazon-apigateway-any-method"
_VERBS: Final = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})


def apis(names: Names) -> list[Balancer]:
    """Return the HTTP, WebSocket and REST APIs of API Gateway, with a rule for each route."""
    out: list[Balancer] = []
    routes = names.by_owner(("aws_apigatewayv2_route",), "api_id", "aws_apigatewayv2_api")
    stages = names.by_owner(("aws_apigatewayv2_stage",), "api_id", "aws_apigatewayv2_api")
    for address in names.of_type("aws_apigatewayv2_api"):
        rules = [_route(names, r) for r in routes.get(address, [])]
        rules += _document(names, address)
        quick = names.get(address, "target")
        if quick is not None:
            to = tuple(_integration(names, quick, address, "target"))
            key = str(names.get(address, "route_key") or "$default")
            rules.append(Rule(_route_match(key), (Send(to, through=address),), address, key))
        called = [names.text(s, "name") for s in stages.get(address, [])]
        prefixes = tuple(s for s in called if s and s != "$default" and "${" not in s)
        out.append(_api(names, address, rules, prefixes, "API Gateway"))
    out += _rest(names)
    return out


def _api(
    names: Names, address: str, rules: Sequence[Rule], prefixes: tuple[str, ...], kind: str
) -> Balancer:
    hosts: list[str] = []
    bases: list[str] = []
    for mapping in (
        *names.of_type("aws_apigatewayv2_api_mapping"),
        *names.of_type("aws_api_gateway_base_path_mapping"),
    ):
        if address not in names.used(mapping, names.type_of(address)):
            continue
        for domain in names.used(mapping, *_DOMAINS):
            hosts += [names.text(domain, "domain_name").lower()]
        base = names.text(mapping, "api_mapping_key") or names.text(mapping, "base_path")
        bases += [base] if base and "${" not in base else []
    listener = Listener(443, "HTTPS", tuple(sorted(rules, key=_specific)), address)
    patterns = tuple(Pattern(h, "glob") for h in hosts if h and "${" not in h)
    return Balancer(address, kind, (listener,), patterns, prefixes=(*bases, *prefixes))


def _specific(rule: Rule) -> tuple[object, ...]:
    """Sort full paths before ones with variables, greedy ones after them, the default last."""
    if not rule.matches:
        return (3, 0, 0, "")
    match = rule.matches[0]
    path = match.paths[0].text if match.paths else ""
    greedy = path.rstrip("/").endswith("+}")
    parts = [p for p in path.split("/") if p]
    fixed = [0 if p.startswith("{") else -1 for p in parts]
    return (2 if greedy else 1 if "{" in path else 0, tuple(fixed), not match.methods, path)


def _route_match(key: str) -> tuple[Match, ...]:
    method, _, path = key.partition(" ")
    if not path:  # $default, or a WebSocket route such as sendmessage
        return ()
    methods = () if method.upper() == "ANY" else (method.upper(),)
    return (Match(paths=(Pattern(path, "template"),), methods=methods),)


def _route(names: Names, address: str) -> Rule:
    key = names.text(address, "route_key")
    if key and " " not in key and key != "$default":
        why = "it is chosen by what a WebSocket message says"
        return Rule((Match(paths=(Pattern(key),)),), source=address, label=key, unread=why)
    integration = names.named(names.get(address, "target"), "aws_apigatewayv2_integration")
    integration = integration or names.used(
        address, "aws_apigatewayv2_integration", attribute="target"
    )
    if not integration:
        why = "the integration it uses is not in the code"
        return Rule(_route_match(key), source=address, label=key, unread=why)
    kind = names.text(integration[0], "integration_type").upper()
    if kind == "MOCK":
        return Rule(_route_match(key), source=address, label=key, answers="an answer of its own")
    uri = names.get(integration[0], "integration_uri")
    to = tuple(_integration(names, uri, integration[0], "integration_uri"))
    return Rule(_route_match(key), (Send(to, through=integration[0]),), address, key)


def _integration(names: Names, uri: object, address: str, attribute: str) -> list[str]:
    """Return what an integration calls: a function, or a load balancer by its listener."""
    found = names.in_text(uri) or names.used(address, attribute=attribute)
    out: list[str] = []
    for one in found:
        kind = names.type_of(one)
        if kind == "aws_lb_listener":
            out += names.used(one, "aws_lb", attribute="load_balancer_arn")
        elif kind == "aws_lambda_alias":
            out += names.used(one, "aws_lambda_function")
        elif kind in _ALIASED or kind.startswith(("aws_sqs", "aws_sfn", "aws_dynamodb", "aws_kin")):
            out.append(one)
    if not out and isinstance(uri, str) and (inside := _INTEGRATED.search(uri)) is not None:
        out = names.named(inside["arn"].rpartition(":")[2], "aws_lambda_function")
    return list(dict.fromkeys(out))[:1]


def _document(names: Names, address: str) -> list[Rule]:
    """Return the routes of an OpenAPI document."""
    out: list[Rule] = []
    paths = names.document(address, "body").get("paths")
    for path, operations in paths.items() if isinstance(paths, Mapping) else ():
        for verb, operation in operations.items() if isinstance(operations, Mapping) else ():
            if verb.lower() not in _VERBS and verb != _ANY:
                continue
            found = first(operation, "x-amazon-apigateway-integration")
            method = "ANY" if verb == _ANY else verb.upper()
            key = f"{method} {path}"
            if path in ("$default", "/$default"):
                key = "$default"
            if str(found.get("type")).lower() == "mock":
                out.append(Rule(_route_match(key), source=address, label=key,
                                answers="an answer of its own"))  # fmt: skip
                continue
            to = tuple(_integration(names, found.get("uri"), address, ""))
            out.append(Rule(_route_match(key), (Send(to, through=key),), address, key))
    return out


def _rest(names: Names) -> list[Balancer]:
    kind = "aws_api_gateway_rest_api"
    resources = names.by_owner(("aws_api_gateway_resource",), "rest_api_id", kind)
    methods = names.by_owner(("aws_api_gateway_method",), "rest_api_id", kind)
    calls = names.by_owner(("aws_api_gateway_integration",), "rest_api_id", kind)
    stages = names.by_owner(("aws_api_gateway_stage",), "rest_api_id", kind)
    out: list[Balancer] = []
    for address in names.of_type(kind):
        paths = {r: _rest_path(names, r, address) for r in resources.get(address, [])}

        def place(one: str, paths: Mapping[str, str] = paths) -> tuple[str, str]:
            inside = names.used(one, "aws_api_gateway_resource", attribute="resource_id")
            by_method = names.used(one, "aws_api_gateway_method")
            if not inside and by_method:
                inside = names.used(by_method[0], "aws_api_gateway_resource")
            verb = names.text(one, "http_method")
            if (not verb or "${" in verb) and by_method:
                verb = names.text(by_method[0], "http_method")
            return (paths.get(inside[0], "/") if inside else "/"), verb.upper() or "ANY"

        by_place = {place(c): c for c in calls.get(address, [])}
        rules = [
            _rest_rule(names, f"{verb} {path}", by_place.get((path, verb)))
            for path, verb in map(place, methods.get(address, []))
        ]
        rules += _document(names, address)
        notes = tuple(n for s in stages.get(address, []) for n in _canary(names, s))
        rules = [r if not notes else _noted(r, notes) for r in rules]
        called = [names.text(s, "stage_name") for s in stages.get(address, [])]
        called += [names.text(d, "stage_name") for d in names.of_type("aws_api_gateway_deployment")]
        prefixes = tuple(dict.fromkeys(s for s in called if s and "${" not in s))
        out.append(_api(names, address, rules, prefixes, "API Gateway"))
    return out


def _noted(rule: Rule, notes: tuple[str, ...]) -> Rule:
    return Rule(rule.matches, rule.sends, rule.source, rule.label, rule.answers,
                unread=rule.unread, notes=notes)  # fmt: skip


def _canary(names: Names, stage: str) -> list[str]:
    percent = number(first(names.get(stage, "canary_settings")).get("percent_traffic"), 0.0)
    if percent <= 0:
        return []
    return [
        f"{stage} sends {percent:g}% to a canary deployment, which calls the same integrations; "
        "it is counted with the rest"
    ]


def _rest_path(names: Names, address: str, api: str) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    at: str | None = address
    while at is not None and at != api and at not in seen:
        seen.add(at)
        parts.append(names.text(at, "path_part"))
        above = names.used(at, "aws_api_gateway_resource", attribute="parent_id")
        at = above[0] if above else None
    return "/" + "/".join(p for p in reversed(parts) if p)


def _rest_rule(names: Names, key: str, call: str | None) -> Rule:
    if call is None:
        why = "the integration it uses is not in the code"
        return Rule(_route_match(key), source=key, label=key, unread=why)
    if names.text(call, "type").upper() == "MOCK":
        return Rule(_route_match(key), source=call, label=key, answers="an answer of its own")
    to = tuple(_integration(names, names.get(call, "uri"), call, "uri"))
    return Rule(_route_match(key), (Send(to, through=call),), call, key)
