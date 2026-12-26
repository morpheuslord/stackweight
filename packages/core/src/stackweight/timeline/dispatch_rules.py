"""How requests are handed out to a group's instances, read from the stack's code.

A reader per platform finds what stands before the group (a target group and its load balancer, a
backend service, a gateway, a Service and an ingress) and turns its settings into a
:class:`~stackweight.timeline.dispatch.Dispatch`. What the code does not say keeps the platform's
documented default (:mod:`stackweight.timeline.facts`). A setting that can't be followed is named in
``unread`` and never replaced by a guess.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.pods import mappings
from stackweight.timeline.dispatch import Algorithm, Dispatch, Health
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.scaling import Unread
from stackweight.timeline.schema import BalancingDef

__all__ = ["dispatch_of", "with_balancing"]

_AWS_GROUPS: Final = ("aws_autoscaling_group", "aws_instance", "aws_ecs_service")
_MIG: Final = (
    "google_compute_instance_group_manager", "google_compute_region_instance_group_manager",
)  # fmt: skip
_AWS_ALGORITHMS: Final[Mapping[str, Algorithm]] = {
    "round_robin": "round_robin",
    "least_outstanding_requests": "least_requests",
    "weighted_random": "random",
}
_GCP_POLICIES: Final[Mapping[str, Algorithm]] = {
    "ROUND_ROBIN": "round_robin",
    "WEIGHTED_ROUND_ROBIN": "round_robin",
    "LEAST_REQUEST": "two_draws",
    "RANDOM": "random",
    "RING_HASH": "hash",
    "MAGLEV": "hash",
    "WEIGHTED_MAGLEV": "hash",
}
_ISTIO_POLICIES: Final[Mapping[str, Algorithm]] = {
    "LEAST_REQUEST": "two_draws",
    "LEAST_CONN": "two_draws",
    "UNSPECIFIED": "two_draws",
    "ROUND_ROBIN": "round_robin",
    "RANDOM": "random",
    "CONSISTENT_HASH": "hash",
}
_CHECKS: Final = (
    "alb.check_s", "alb.check_fails", "alb.check_joins", "alb.check_new", "alb.check_timeout_s",
)  # fmt: skip
_LONG_CONNECTIONS: Final = 86_400.0
"""Connections that nobody closes: as good as for ever within a day."""


def _yes(value: object) -> bool | None:
    """Return a flag, also one that is written as text; None when it is not set."""
    if isinstance(value, bool):
        return value
    said = text(value)
    return {"true": True, "false": False}.get(said.lower()) if said is not None else None


def _first(*values: object) -> Any:  # noqa: ANN401
    """Return the first value that is set."""
    return next((v for v in values if v is not None), None)


def _stays(limit: float | None) -> float:
    """Return how long a client stays: as long as it comes, or as its cookie holds."""
    session = value_of("client.session_s")
    return min(session, limit) if limit else session


def _zones(members: Sequence[str], links: Links, count: float) -> tuple[tuple[str, float], ...]:
    """Return the instances by zone, evenly over the subnets a group may use."""
    found: dict[str, float] = {}
    for member in members:
        attrs = links.attrs(member)
        resource = links.graph.resources[member]
        zones = _listed(attrs.get("availability_zones")) or _listed(attrs.get("availability_zone"))
        if not zones:
            zones = _listed(attrs.get("distribution_policy_zones")) or _listed(attrs.get("zones"))
        if not zones:
            zones = _of_subnets(member, links)
        if not zones:
            placed = resource.placement.zone.value
            zones = _listed(placed)
        if not zones:
            return ()
        for zone in zones:
            found[zone] = found.get(zone, 0.0) + 1 / len(zones)
    total = sum(found.values())
    if len(members) > 1:  # each of them stands in a zone of its own choice
        return tuple(sorted((zone, n * count / total) for zone, n in found.items()))
    # A group keeps the difference between its zones at one instance or less.
    names = sorted(found)
    whole = int(count)
    if whole != count or whole < len(names):
        return tuple((name, count / len(names)) for name in names)
    each, more = divmod(whole, len(names))
    return tuple((name, float(each + (n < more))) for n, name in enumerate(names))


def _listed(value: object) -> list[str]:
    if isinstance(value, str) and value:
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list | tuple) else []


def _of_subnets(member: str, links: Links) -> list[str]:
    """Return the zones of the subnets that a group starts instances in."""
    zones: dict[str, None] = {}
    for subnet in links.used_by(member, "aws_subnet"):
        named = _listed(links.attrs(subnet).get("availability_zone"))
        zones.setdefault(named[0] if named else subnet)
    return list(zones)


# AWS ----------------------------------------------------------------------------------------------


def _aws(members: Sequence[str], links: Links, count: float) -> Dispatch | None:
    for member in members:
        groups = links.used_by(member, "aws_lb_target_group", "aws_alb_target_group")
        for link in links.users_of(
            member, "aws_lb_target_group_attachment", "aws_alb_target_group_attachment",
            "aws_autoscaling_attachment",
        ):  # fmt: skip
            groups += links.used_by(link, "aws_lb_target_group", "aws_alb_target_group")
        if groups:
            return _with_sizes(_target_group(groups[0], members, links, count), member, links)
        classic = links.used_by(member, "aws_elb") + links.users_of(member, "aws_elb")
        for link in links.users_of(member, "aws_elb_attachment", "aws_autoscaling_attachment"):
            classic += [b for b in links.used_by(link, "aws_elb") if b not in classic]
        if classic:
            return _classic(classic[0], members, links, count)
    return None


def _with_sizes(found: Dispatch, group: str, links: Links) -> Dispatch:
    """Name a group whose instances are not all as large, as they fill at different loads."""
    template = at(links.attrs(group), "mixed_instances_policy", "launch_template")
    named = at(template, "override")
    types = {text(at(o, "instance_type")) for o in named} if isinstance(named, list) else set()
    sizes = {t.rsplit(".", 1)[-1] for t in types if t is not None}
    if len(sizes) < 2:
        return found
    what = f"instances of {len(sizes)} sizes ({', '.join(sorted(sizes))})"
    why = "which of them run isn't known, so all are taken to be the first, and get the same share"
    return replace(found, unread=(*found.unread, Unread(what, why, group)))


def _balancer_of(group: str, links: Links) -> str | None:
    """Return the load balancer whose listeners lead to a target group."""
    kinds = ("aws_lb_listener", "aws_alb_listener")
    for found in links.users_of(group, *kinds):
        listeners = [found, *links.used_by(found, *kinds)]
        for listener in listeners:
            for balancer in links.used_by(listener, "aws_lb", "aws_alb"):
                if links.graph.resources[balancer].type in ("aws_lb", "aws_alb"):
                    return balancer
    return None


def _set(attrs: Mapping[str, Any], own: object, name: str) -> object:
    """Return a setting from its own attribute, or from the list of attributes of the API."""
    if own is not None:
        return own
    more = attrs.get("attributes")
    return more.get(name) if isinstance(more, Mapping) else None


def _aws_health(attrs: Mapping[str, Any], *, new_after: int | None, joins: float) -> Health:
    check = attrs.get("health_check")

    def figure(name: str, fact_id: str) -> float:
        given = number(at(check, name))
        return given if given is not None else value_of(fact_id)

    return Health(
        every=figure("interval", "alb.check_s"),
        fails_after=int(figure("unhealthy_threshold", "alb.check_fails")),
        joins_after=int(number(at(check, "healthy_threshold")) or joins),
        timeout=figure("timeout", "alb.check_timeout_s"),
        new_after=new_after,
    )


def _target_group(group: str, members: Sequence[str], links: Links, count: float) -> Dispatch:
    attrs = links.attrs(group)
    balancer = _balancer_of(group, links)
    own = links.attrs(balancer) if balancer is not None else {}
    kind = text(own.get("load_balancer_type"))
    if kind is None:
        layer4 = (text(attrs.get("protocol")) or "").upper() in ("TCP", "UDP", "TLS", "TCP_UDP")
        kind = "network" if layer4 else "application"
    stick = attrs.get("stickiness")
    sticky = _yes(_set(attrs, at(stick, "enabled"), "stickiness.enabled"))
    if sticky is None:
        sticky = bool(stick)
    drain = number(_set(attrs, attrs.get("deregistration_delay"),
                        "deregistration_delay.timeout_seconds"))  # fmt: skip
    cross = _yes(
        _set(
            attrs,
            attrs.get("load_balancing_cross_zone_enabled"),
            "load_balancing.cross_zone.enabled",
        )
    )  # fmt: skip
    base = Dispatch(
        name="application load balancer",
        balancers=max(len(set(_listed(own.get("subnets")))), len(links.used_by(balancer or "",
                      "aws_subnet")), 2),
        zones=_zones(members, links, count),
        health=_aws_health(attrs, new_after=int(value_of("alb.check_new")),
                           joins=value_of("alb.check_joins")),
        drain=drain if drain is not None else value_of("alb.drain_s"),
        facts=("alb.drain_s", *_CHECKS),
        source=group,
    )  # fmt: skip
    if kind == "network":
        return _network(base, own, cross, sticky=sticky)
    chosen = text(_set(attrs, attrs.get("load_balancing_algorithm_type"),
                       "load_balancing.algorithm.type")) or "round_robin"  # fmt: skip
    algorithm = _AWS_ALGORITHMS.get(chosen)
    unread: list[Unread] = []
    if algorithm is None:
        unread.append(Unread(f"the algorithm {chosen}", "it isn't known; taken at random", group))
        algorithm = "random"
    slow = number(_set(attrs, attrs.get("slow_start"), "slow_start.duration_seconds")) or 0.0
    names = ("stickiness.app_cookie.duration_seconds", "stickiness.lb_cookie.duration_seconds")
    if text(at(stick, "type")) != "app_cookie":
        names = names[::-1]
    more = attrs.get("attributes")
    held = _first(at(stick, "cookie_duration"),
                  *(more.get(n) for n in names if isinstance(more, Mapping)))  # fmt: skip
    if text(_set(attrs, attrs.get("load_balancing_anomaly_mitigation"),
                 "load_balancing.algorithm.anomaly_mitigation")) == "on":  # fmt: skip
        what = "anomaly mitigation"
        why = "instances are taken to work alike, so it changes nothing here"
        unread.append(Unread(what, why, group))
    return replace(
        base,
        algorithm=algorithm,
        slow_start=slow if algorithm == "round_robin" else 0.0,
        sticky=_stays(number(held)) if sticky else 0.0,
        cross_zone=cross is not False,
        facts=(*base.facts, "alb.round_robin", *(("client.session_s",) if sticky else ())),
        unread=tuple(unread),
    )


def _network(
    base: Dispatch, own: Mapping[str, Any], cross: bool | None, *, sticky: bool
) -> Dispatch:
    everywhere = _yes(
        _set(own, own.get("enable_cross_zone_load_balancing"), "load_balancing.cross_zone.enabled")
    )
    if cross is not None:
        everywhere = cross
    return replace(
        base,
        name="network load balancer",
        algorithm="hash" if sticky else "random",
        cross_zone=bool(everywhere),
        sticky=value_of("client.session_s") if sticky else 0.0,
        facts=(*base.facts, "nlb.zone_only", *(("client.session_s",) if sticky else ())),
    )


def _classic(balancer: str, members: Sequence[str], links: Links, count: float) -> Dispatch:
    attrs = links.attrs(balancer)
    protocol = (text(at(attrs, "listener", "lb_protocol")) or "http").lower()
    looks = protocol in ("http", "https")
    draining = _yes(attrs.get("connection_draining"))
    drain = number(attrs.get("connection_draining_timeout")) or value_of("alb.drain_s")
    policies = links.users_of(balancer, "aws_lb_cookie_stickiness_policy",
                              "aws_app_cookie_stickiness_policy")  # fmt: skip
    held = number(links.attrs(policies[0]).get("cookie_expiration_period")) if policies else None
    # The Terraform provider switches it on unless told otherwise; the API doesn't, and the readers
    # of the other formats write that down.
    cross = _yes(attrs.get("cross_zone_load_balancing"))
    zones = _zones(members, links, count)
    return Dispatch(
        name="classic load balancer",
        algorithm="least_requests" if looks else "round_robin",
        balancers=max(len(zones), 1),
        sticky=_stays(held) if policies else 0.0,
        zones=zones,
        cross_zone=cross is not False,
        health=_aws_health(attrs, new_after=None, joins=value_of("clb.check_joins")),
        drain=drain if draining else 0.0,
        facts=("clb.least_requests", *_CHECKS[:2], "clb.check_joins",
               *(("client.session_s",) if policies else ())),
        source=balancer,
    )  # fmt: skip


# Google -------------------------------------------------------------------------------------------


def _google(members: Sequence[str], links: Links, count: float) -> Dispatch | None:
    kinds = ("google_compute_backend_service", "google_compute_region_backend_service")
    found = [s for member in members for s in links.users_of(member, *kinds)]
    for member in members:
        for group in links.users_of(member, "google_compute_instance_group"):
            found += links.users_of(group, *kinds)
    if not found:
        return None
    service = found[0]
    attrs = links.attrs(service)
    protocol = text(attrs.get("protocol")) or "HTTP"
    scheme = text(attrs.get("load_balancing_scheme")) or "EXTERNAL"
    passes = protocol in ("TCP", "UDP", "UNSPECIFIED") and scheme in ("INTERNAL", "EXTERNAL")
    regional = links.graph.resources[service].type == kinds[1]
    affinity = text(attrs.get("session_affinity")) or "NONE"
    policy = text(attrs.get("locality_lb_policy")) or "ROUND_ROBIN"
    unread: list[Unread] = []
    algorithm = _GCP_POLICIES.get(policy)
    if algorithm is None:
        unread.append(Unread(f"the policy {policy}", "it isn't known; taken at random", service))
        algorithm = "random"
    name = "Google load balancer"
    if passes and regional:  # packets are passed on by a hash of the connection
        name, algorithm = "Google network load balancer", "random"
    # The port of a client is another one for each connection, so with it nobody stays.
    sticks = affinity not in ("NONE", "CLIENT_IP_PORT_PROTO") or algorithm == "hash"
    if sticks and affinity not in ("GENERATED_COOKIE", "STRONG_COOKIE_AFFINITY"):
        algorithm = "hash"
    check = next(iter(links.used_by(service, "google_compute_health_check",
                                    "google_compute_region_health_check",
                                    "google_compute_http")), None)  # fmt: skip
    asked = links.attrs(check) if check is not None else {}
    every = number(asked.get("check_interval_sec")) or value_of("gcp.check_s")
    times = value_of("gcp.check_count")
    drain = number(attrs.get("connection_draining_timeout_sec"))
    return Dispatch(
        name=name,
        algorithm=algorithm,
        balancers=int(value_of("gcp.front_ends")),
        sticky=_stays(number(attrs.get("affinity_cookie_ttl_sec"))) if sticks else 0.0,
        zones=_zones(members, links, count),
        health=Health(
            every=every,
            fails_after=int(number(asked.get("unhealthy_threshold")) or times),
            joins_after=int(number(asked.get("healthy_threshold")) or times),
            timeout=number(asked.get("timeout_sec")) or value_of("gcp.check_s"),
        ) if check is not None else None,
        drain=drain if drain is not None else 300.0,
        facts=("gcp.round_robin", "gcp.front_ends", "gcp.check_s", "gcp.check_count",
               *(("client.session_s",) if sticks else ())),
        source=service,
        unread=tuple(unread),
    )  # fmt: skip


# Azure --------------------------------------------------------------------------------------------


def _azure(members: Sequence[str], links: Links, count: float) -> Dispatch | None:
    for member in members:
        holders = [member, *links.used_by(member, "azurerm_network_interface")]
        for nic in holders[1:]:
            holders += links.users_of(nic, "azurerm_network_interface_backend_address_pool",
                                      "azurerm_network_interface_application_gateway")  # fmt: skip
        for holder in holders:
            for gateway in links.used_by(holder, "azurerm_application_gateway"):
                return _gateway(gateway, members, links, count)
        for holder in holders:
            for pool in links.used_by(holder, "azurerm_lb_backend_address_pool"):
                return _azure_balancer(pool, members, links, count)
    return None


def _gateway(gateway: str, members: Sequence[str], links: Links, count: float) -> Dispatch:
    attrs = links.attrs(gateway)
    settings = attrs.get("backend_http_settings")
    sticky = (text(at(settings, "cookie_based_affinity")) or "").lower() == "enabled"
    probe = attrs.get("probe")
    every = number(at(probe, "interval")) or value_of("azure.gateway_check_s")
    own = (number(at(attrs, "sku", "capacity"))
           or number(at(attrs, "autoscale_configuration", "min_capacity")))  # fmt: skip
    draining = _yes(at(settings, "connection_draining", "enabled"))
    drain = number(at(settings, "connection_draining", "drain_timeout_sec"))
    return Dispatch(
        name="Application Gateway",
        algorithm="round_robin",
        balancers=max(int(own or 2), 1),
        sticky=value_of("client.session_s") if sticky else 0.0,
        zones=_zones(members, links, count),
        health=Health(
            every=every,
            fails_after=int(number(at(probe, "unhealthy_threshold"))
                            or value_of("azure.gateway_check_fails")),
            joins_after=1,
            timeout=number(at(probe, "timeout")) or value_of("azure.gateway_check_s"),
        ),
        drain=drain if draining and drain else value_of("azure.gateway_drain_s"),
        facts=("azure.gateway_round_robin", "azure.gateway_check_s", "azure.gateway_check_fails",
               "azure.gateway_drain_s", *(("client.session_s",) if sticky else ())),
        source=gateway,
    )  # fmt: skip


def _azure_balancer(pool: str, members: Sequence[str], links: Links, count: float) -> Dispatch:
    rules = links.users_of(pool, "azurerm_lb_rule")
    attrs = links.attrs(rules[0]) if rules else {}
    mode = (text(attrs.get("load_distribution")) or "Default").lower()
    by_client = mode.startswith("sourceip")
    probes = links.used_by(rules[0], "azurerm_lb_probe") if rules else []
    asked = links.attrs(probes[0]) if probes else {}
    every = number(asked.get("interval_in_seconds")) or value_of("azure.lb_check_s")
    times = (number(asked.get("probe_threshold")) or number(asked.get("number_of_probes"))
             or value_of("azure.lb_check_fails"))  # fmt: skip
    return Dispatch(
        name="Azure Load Balancer",
        algorithm="hash" if by_client else "random",
        sticky=value_of("client.session_s") if by_client else 0.0,
        zones=_zones(members, links, count),
        health=Health(every, int(times), int(times), every) if probes else None,
        facts=("azure.lb_hash", "azure.lb_check_s", "azure.lb_check_fails",
               *(("client.session_s",) if by_client else ())),
        source=rules[0] if rules else pool,
    )  # fmt: skip


# Kubernetes ---------------------------------------------------------------------------------------


def _pods(members: Sequence[str], links: Links, _count: float) -> Dispatch | None:
    member = members[0]
    services = links.senders_to(member, "kubernetes_service")
    if not services:
        return None
    attrs = links.attrs(member)
    chosen = next(
        (s for s in services if links.senders_to(s, "kubernetes_ingress", "kubernetes_http_route")),
        services[0],
    )
    probe = attrs.get("readiness")
    grace = number(attrs.get("grace_period_s"))
    base = Dispatch(
        name="Kubernetes Service",
        health=Health(
            every=number(at(probe, "period")) or value_of("pod.probe_s"),
            fails_after=int(number(at(probe, "failures")) or 3),
            joins_after=int(number(at(probe, "successes")) or 1),
            timeout=number(at(probe, "timeout")) or 1.0,
            new_after=0,  # the time a pod takes until it is ready has its first probe in it
        ) if probe is not None else None,
        drain=grace if grace is not None else value_of("pod.grace_s"),
        facts=("kube_proxy.random", "pod.grace_s", *(("pod.probe_s",) if probe else ())),
        source=chosen,
    )  # fmt: skip
    # A proxy beside the pods, or before them, connects to the pods itself.
    mesh = text(attrs.get("mesh"))
    callers = [a for a in links.senders_to(chosen, *WORKLOAD_TYPES) if a != member]
    if mesh is not None:
        meshed = replace(
            base, name="Linkerd" if mesh == "linkerd" else "Istio",
            # Linkerd's proxy draws two different ones, Envoy each of the two from all.
            algorithm="two_choices" if mesh == "linkerd" else "two_draws",
            balancers=_replicas(callers, links), facts=(*base.facts, "mesh.two_choices"),
        )  # fmt: skip
        return _mesh_policy(chosen, meshed, links) if mesh != "linkerd" else meshed
    ingress = links.senders_to(chosen, "kubernetes_ingress")
    if ingress:
        return _ingress(ingress[0], base, links)
    routes = links.senders_to(chosen, "kubernetes_http_route")
    if routes:
        return _route(routes[0], base, links)
    return _service(chosen, base, callers, links, attrs)


def _mesh_policy(service: str, base: Dispatch, links: Links) -> Dispatch:
    """Return how Istio's proxies pick a pod where a DestinationRule says it."""
    own = links.attrs(service)
    space = text(own.get("namespace")) or "default"
    for rule in links.typed("kubernetes_destination_rule"):
        said = links.attrs(rule)
        name, *where = (text(said.get("host")) or "").split(".")
        there = where[0] if where else text(said.get("namespace")) or "default"
        if (name, there) != (text(own.get("name")), space):
            continue
        policy = text(said.get("algorithm")) or "UNSPECIFIED"
        algorithm = _ISTIO_POLICIES.get(policy)
        if algorithm is None:
            why = "it leaves the choice to the caller; taken at random"
            missing = Unread(f"the policy {policy}", why, rule)
            return replace(base, algorithm="random", source=rule, unread=(*base.unread, missing))
        by_key = algorithm == "hash"
        return replace(
            base,
            algorithm=algorithm,
            sticky=_stays(number(said.get("cookie_ttl_s"))) if by_key else 0.0,
            slow_start=(number(said.get("slow_start_s")) or 0.0)
            if algorithm in ("round_robin", "two_draws") else 0.0,
            facts=(*base.facts, *(("client.session_s",) if by_key else ())),
            source=rule,
        )  # fmt: skip
    return base


def _replicas(callers: Iterable[str], links: Links) -> int:
    """Return how many pods call, each with a proxy that knows only its own requests."""
    return max(int(sum(number(links.attrs(c).get("replicas")) or 1.0 for c in callers)), 1)


def _annotations(address: str, links: Links) -> Mapping[str, Any]:
    found = links.attrs(address).get("annotations")
    return found if isinstance(found, Mapping) else {}


def _has_keys_of(owner: str, annotations: Mapping[str, Any]) -> bool:
    """Whether an annotation is one of an owner's: what stands before its slash."""
    return any(key.partition("/")[0] == owner for key in annotations)


def _ingress(ingress: str, base: Dispatch, links: Links) -> Dispatch:
    said = _annotations(ingress, links)
    kind = (text(links.attrs(ingress).get("ingress_class")) or "").lower()
    if "alb" in kind or _has_keys_of("alb.ingress.kubernetes.io", said):
        return _alb_ingress(ingress, base, said)
    if "nginx" in kind or _has_keys_of("nginx.ingress.kubernetes.io", said):
        return _nginx(ingress, base, said, int(value_of("ingress.replicas")))
    return _controller(ingress, "ingress", kind, base)


def _route(route: str, base: Dispatch, links: Links) -> Dispatch:
    """Return how the controller of a route's Gateway picks a pod."""
    gateways = links.senders_to(route, "kubernetes_gateway")
    kinds = (text(links.attrs(g).get("gateway_class")) for g in gateways)
    return _controller(route, "gateway", (next(filter(None, kinds), None) or "").lower(), base)


def _controller(address: str, what: str, kind: str, base: Dispatch) -> Dispatch:
    """Return how a controller hands out requests that has no settings of its own here."""
    if any(name in kind for name in ("traefik", "haproxy", "gce", "gke", "contour")):
        return replace(
            base, name=f"{what} ({kind})", algorithm="round_robin",
            balancers=int(value_of("ingress.replicas")),
            facts=(*base.facts, "ingress.replicas"), source=address,
        )  # fmt: skip
    why = "how it picks a pod isn't known, so a pod is taken at random; say it under balancing"
    named = f"the {what} controller {kind}".rstrip()
    return replace(base, name=what, source=address, unread=(Unread(named, why, address),))


def _alb_ingress(ingress: str, base: Dispatch, said: Mapping[str, Any]) -> Dispatch:
    prefix = "alb.ingress.kubernetes.io/"
    given = dict(
        pair.strip().split("=", 1)
        for pair in (text(said.get(f"{prefix}target-group-attributes")) or "").split(",")
        if "=" in pair
    )
    drain = number(given.get("deregistration_delay.timeout_seconds"))
    facts = (*base.facts, "alb.round_robin", "alb.drain_s")
    drain = drain if drain is not None else value_of("alb.drain_s")
    # A pod is gone after its own grace period, whatever the target group would wait.
    drain = min(drain, base.drain)
    if (text(said.get(f"{prefix}target-type")) or "instance") != "ip":
        # It knows nodes, and the node passes the request to any pod.
        return replace(base, name="application load balancer", drain=drain, facts=facts,
                       source=ingress)  # fmt: skip
    sticky = _yes(given.get("stickiness.enabled")) is True
    held = number(given.get("stickiness.lb_cookie.duration_seconds"))
    algorithm = _AWS_ALGORITHMS.get(given.get("load_balancing.algorithm.type", "round_robin"))
    return replace(
        base,
        name="application load balancer",
        algorithm=algorithm or "random",
        balancers=2,
        sticky=_stays(held) if sticky else 0.0,
        slow_start=number(given.get("slow_start.duration_seconds")) or 0.0,
        drain=drain,
        facts=(*facts, *(("client.session_s",) if sticky else ())),
        source=ingress,
    )


def _nginx(ingress: str, base: Dispatch, said: Mapping[str, Any], several: int) -> Dispatch:
    prefix = "nginx.ingress.kubernetes.io/"
    if _yes(said.get(f"{prefix}service-upstream")) is True:
        return replace(base, name="ingress-nginx", source=ingress)
    algorithm: Algorithm = "round_robin"
    if text(said.get(f"{prefix}load-balance")) == "ewma":
        algorithm = "two_choices"
    by_key = text(said.get(f"{prefix}upstream-hash-by")) is not None
    cookie = text(said.get(f"{prefix}affinity")) == "cookie"
    held = number(said.get(f"{prefix}session-cookie-max-age"))
    health = replace(base.health, retried=True) if base.health is not None else None
    if text(said.get(f"{prefix}proxy-next-upstream")) == "off":
        health = base.health
    return replace(
        base,
        name="ingress-nginx",
        algorithm="hash" if by_key else algorithm,
        balancers=several,
        sticky=_stays(held) if by_key or cookie else 0.0,
        health=health,
        facts=(*base.facts, "ingress_nginx.round_robin", "ingress.replicas",
               *(("client.session_s",) if by_key or cookie else ())),
        source=ingress,
    )  # fmt: skip


def _service(
    service: str, base: Dispatch, callers: Sequence[str], links: Links, pod: Mapping[str, Any]
) -> Dispatch:
    """Return how kube-proxy hands out connections, or a client itself without a cluster IP."""
    attrs = links.attrs(service)
    unread: list[Unread] = []
    if text(attrs.get("session_affinity")) == "ClientIP":
        held = number(attrs.get("session_affinity_timeout")) or value_of("kube_proxy.affinity_s")
        facts = (*base.facts, "kube_proxy.affinity_s", "client.session_s")
        base = replace(base, algorithm="hash", sticky=_stays(held), facts=facts)
    ports = mappings(attrs.get("ports"))
    streams = any(
        str(p.get(key) or "").lower().startswith(("grpc", "h2c", "http2", "kubernetes.io/h2c"))
        for p in ports
        for key in ("name", "appProtocol")
    )
    if streams and callers:
        # One connection carries all requests of a caller, and stays with the pod it went to.
        base = replace(
            base,
            name=f"{base.name}, one connection per caller",
            sticky=_LONG_CONNECTIONS,
            clients=float(_replicas(callers, links)),
        )
    if text(attrs.get("external_traffic_policy")) == "Local" and not pod.get("one_per_node"):
        why = "each node passes requests only to its own pods, and the pods per node aren't known"
        unread.append(Unread("externalTrafficPolicy: Local", why, service))
    if text(attrs.get("internal_traffic_policy")) == "Local":
        why = "a caller reaches only the pods of its own node, and those aren't known"
        unread.append(Unread("internalTrafficPolicy: Local", why, service))
    near = text(attrs.get("traffic_distribution"))
    if near in ("PreferClose", "PreferSameZone", "PreferSameNode"):
        why = "callers prefer near pods, and the zones of both aren't known; give zones"
        unread.append(Unread(f"trafficDistribution: {near}", why, service))
    return replace(base, unread=tuple(unread))


type _Reader = Callable[[Sequence[str], Links, float], Dispatch | None]


def dispatch_of(members: Sequence[str], links: Links, count: float) -> Dispatch | None:
    """Return how requests reach the instances of a group, or None when nothing in the code says.

    Args:
        members: The resources of the group.
        links: The graph's references.
        count: Its instances at the start.
    """
    kind = links.graph.resources[members[0]].type
    reader: _Reader | None = None
    if kind in _AWS_GROUPS:
        reader = _aws
    elif kind in _MIG or kind == "google_compute_instance":
        reader = _google
    elif kind.startswith("azurerm_") and "virtual_machine" in kind:
        reader = _azure
    elif kind in WORKLOAD_TYPES:
        reader = _pods
    return reader(members, links, count) if reader is not None else None


def with_balancing(found: Dispatch | None, given: BalancingDef, count: float) -> Dispatch:
    """Return the way requests are handed out with what a definition says about it."""
    base = found or Dispatch("balancing in the definition")
    changed: dict[str, Any] = {}
    for name in ("algorithm", "balancers", "slow_start", "cross_zone", "drain", "clients"):
        value = getattr(given, name)
        if value is not None:
            changed[name] = value
    if given.sticky is not None:
        changed["sticky"] = given.sticky
        changed["facts"] = tuple(f for f in base.facts if f != "client.session_s")
    if given.zones:
        total = sum(given.zones.values())
        changed["zones"] = tuple((zone, n * count / total) for zone, n in given.zones.items())
    if given.weights:
        changed["weights"] = dict(given.weights)
    if given.health is not None:
        asked = given.health
        before = base.health or Health(asked.every or 10.0, 3, 1)
        changed["health"] = replace(
            before,
            every=before.every if asked.every is None else asked.every,
            fails_after=before.fails_after if asked.fails_after is None else asked.fails_after,
            joins_after=before.joins_after if asked.joins_after is None else asked.joins_after,
            timeout=before.timeout if asked.timeout is None else asked.timeout,
            new_after=before.new_after if asked.joins_after is None else None,
        )
    # What the code left open is answered now.
    if given.zones or given.algorithm is not None:
        changed["unread"] = ()
    return replace(base, **changed)
