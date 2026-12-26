"""Azure's balancers: Application Gateway, Front Door, Load Balancer and Traffic Manager.

Read on 2026-12-26:

- Application Gateway looks at the paths of a map in the order they are listed, whatever is more
  specific, and doesn't tell capitals from small letters (https://learn.microsoft.com/en-us/azure/
  application-gateway/url-route-overview).
- Front Door takes the origins that are healthy, of these the ones with the lowest priority, of
  these the nearest, and divides by weight, 50 when none is given (https://learn.microsoft.com/
  en-us/azure/frontdoor/routing-methods).
- Traffic Manager gives weighted endpoints 1 when no weight is given, and moves on to the next
  priority when an endpoint isn't available (https://learn.microsoft.com/en-us/azure/
  traffic-manager/traffic-manager-routing-methods).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from stackweight.load.balancers.model import Balancer, Listener, Match, Pattern, Rule, Send
from stackweight.load.balancers.naming import Names, blocks, noticed, number, strings
from stackweight.load.balancers.sorting import alike

__all__ = ["front_doors", "gateways", "pools", "traffic_managers"]

_MACHINES: Final = (
    "azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine", "azurerm_virtual_machine",
)  # fmt: skip
_SETS: Final = (
    "azurerm_linux_virtual_machine_scale_set", "azurerm_windows_virtual_machine_scale_set",
    "azurerm_orchestrated_virtual_machine_scale_set",
)  # fmt: skip
_APPS: Final = (
    "azurerm_linux_web_app", "azurerm_windows_web_app", "azurerm_linux_function_app",
    "azurerm_windows_function_app", "azurerm_container_app", "azurerm_container_group",
    "azurerm_static_web_app", "azurerm_api_management", "azurerm_application_gateway",
    "azurerm_storage_account", *_MACHINES, *_SETS,
)  # fmt: skip
_GATEWAY: Final = "azurerm_application_gateway"
_PROFILE: Final = "azurerm_traffic_manager_profile"
_FRONT: Final = "azurerm_cdn_frontdoor_profile"


def _behind_address(names: Names, value: object) -> list[str]:
    """Return what a host name or an id stands for: an app, or what has that public address."""
    found = names.named(value, *_APPS, _PROFILE)
    if found:
        return found[:1]
    for public in names.named(value, "azurerm_public_ip"):
        holders = names.users(public, _GATEWAY, "azurerm_lb", "azurerm_network_interface")
        for holder in holders:
            if names.type_of(holder) == "azurerm_network_interface":
                return names.users(holder, *_MACHINES)[:1]
            return [holder]
    return []


def _registered(names: Names, pool: str, owner: str) -> list[str]:
    """Return the servers of a pool: by their network cards, or as a scale set.

    Args:
        names: The stack.
        pool: The name of the pool, or its address when it is a resource.
        owner: The balancer it belongs to.
    """
    cards: list[str] = []
    kinds = (
        "azurerm_network_interface_backend_address_pool_association",
        "azurerm_network_interface_application_gateway_backend_address_pool_association",
    )
    for link in names.of_type(*kinds):
        if _is_pool(names, names.get(link, "backend_address_pool_id"), link, pool, owner):
            cards += names.used(link, "azurerm_network_interface")
    found = [m for card in cards for m in names.users(card, *_MACHINES)]
    for address in names.of_type(*_SETS):
        for block in names.blocks(address, "network_interface"):
            for ip in blocks(block, "ip_configuration"):
                for key in ("load_balancer_backend_address_pool_ids",
                            "application_gateway_backend_address_pool_ids"):  # fmt: skip
                    listed = strings(ip.get(key))
                    if any(_is_pool(names, v, "", pool, owner) for v in listed):
                        found.append(address)
    return list(dict.fromkeys(found))


def _is_pool(names: Names, value: object, link: str, pool: str, owner: str) -> bool:
    if pool in names.resources:
        return pool in names.named(value, names.type_of(pool)) or bool(
            link and pool in names.used(link, names.type_of(pool))
        )
    if not isinstance(value, str):
        return False
    if value.lower().rstrip("/").endswith(f"/backendaddresspools/{pool.lower()}"):
        return True
    if owner not in names.in_text(value) and not (link and owner in names.used(link, _GATEWAY)):
        return False
    listed = [str(b.get("name")) for b in names.blocks(owner, "backend_address_pool")]
    for n, name in enumerate(listed):  # ${gateway.backend_address_pool[1].id}
        if f"backend_address_pool[{n}]" in value or f"backend_address_pool.{n}." in value:
            return name == pool
    return listed == [pool]


def _sends(found: Sequence[tuple[str, ...]], through: str, weight: float = 1.0) -> tuple[Send, ...]:
    if not found:
        return (Send((), weight, through=through),)
    several = len(found) > 1
    return tuple(
        Send(to, weight, through=through, counted=several,
             key=f"{through} {to[0]}" if several else through)
        for to in found
    )  # fmt: skip


# Load Balancer -------------------------------------------------------------------------------


def pools(names: Names) -> list[Balancer]:
    """Return the network load balancers, with a listener for each rule."""
    out: list[Balancer] = []
    rules = names.by_owner(("azurerm_lb_rule",), "loadbalancer_id", "azurerm_lb")
    kind = "azurerm_lb_backend_address_pool"
    for address in names.of_type("azurerm_lb"):
        listeners: list[Listener] = []
        for rule in rules.get(address, []):
            listed = names.named(names.get(rule, "backend_address_pool_ids"), kind) or names.used(
                rule, kind
            )
            members = [m for pool in listed for m in _registered(names, pool, address)]
            made = Rule((), _sends(alike(names, members), listed[0] if listed else rule), rule,
                        "load balancing rule", fails_over=True)  # fmt: skip
            port = int(number(names.get(rule, "frontend_port"), 0))
            listeners.append(Listener(port, names.text(rule, "protocol").upper(), (made,), rule))
        fronts = names.blocks(address, "frontend_ip_configuration")
        internal = bool(fronts) and not any(f.get("public_ip_address_id") for f in fronts)
        out.append(Balancer(address, "Azure Load Balancer", tuple(listeners), internal=internal))
    return out


# Application Gateway -------------------------------------------------------------------------


def gateways(names: Names) -> list[Balancer]:
    """Return the application gateways, with their path maps."""
    return [_gateway(names, address) for address in names.of_type(_GATEWAY)]


def _named(names: Names, address: str, setting: str) -> dict[str, Mapping[str, Any]]:
    return {str(b.get("name")): b for b in names.blocks(address, setting)}


def _tail(value: object) -> str:
    """Return a part's name, which ARM templates give as the end of its id."""
    return str(value or "").rstrip("/").rpartition("/")[2]


def _members(
    names: Names, address: str, backends: Mapping[str, Mapping[str, Any]]
) -> dict[str, list[str]]:
    """Return what is in each pool of a gateway."""
    out: dict[str, list[str]] = {}
    for pool, block in backends.items():
        out[pool] = _registered(names, pool, address)
        for value in (*strings(block.get("fqdns")), *strings(block.get("ip_addresses"))):
            out[pool] += _behind_address(names, value)
    # Code that looks a pool up by its name leaves no text to read. With one pool empty and
    # some servers that use the gateway in no pool, these are its servers.
    placed = {m for found in out.values() for m in found}
    kind = "azurerm_network_interface_application_gateway_backend_address_pool_association"
    cards = [c for link in names.users(address, kind)
             for c in names.used(link, "azurerm_network_interface")]  # fmt: skip
    using = [*names.users(address, *_SETS), *(m for c in cards for m in names.users(c, *_MACHINES))]
    left = [m for m in dict.fromkeys(using) if m not in placed]
    empty = [pool for pool, found in out.items() if not found]
    if len(empty) == 1 and left:
        out[empty[0]] = left
    return out


def _gateway(names: Names, address: str) -> Balancer:
    listeners = _named(names, address, "http_listener")
    ports = _named(names, address, "frontend_port")
    maps = _named(names, address, "url_path_map")
    backends = _named(names, address, "backend_address_pool")
    members_of = _members(names, address, backends)

    def place(
        block: Mapping[str, Any], prefix: str, matches: tuple[Match, ...], label: str
    ) -> Rule:
        if block.get(f"{prefix}redirect_configuration_name"):
            return Rule(matches, source=address, label=label, answers="a redirect")
        if policy := block.get(f"{prefix}load_distribution_policy_name"):
            why = f"it divides requests by {_tail(policy)}, a load distribution policy"
            return Rule(matches, source=address, label=label, unread=why)
        pool = _tail(block.get(f"{prefix}backend_address_pool_name"))
        through = f"{address} pool {pool}"
        sends = _sends(alike(names, members_of.get(pool, [])), through)
        return Rule(matches, sends, address, label, fails_over=len(sends) > 1)

    by_port: dict[tuple[int, str], list[Rule]] = {}
    rules = names.blocks(address, "request_routing_rule")
    # Without priorities they go by their order; a listener for named hosts comes first.
    for _, rule in sorted(enumerate(rules), key=lambda i: (number(i[1].get("priority"), 0), i[0])):
        name = str(rule.get("name"))
        listener = listeners.get(_tail(rule.get("http_listener_name")), {})
        hosts = tuple(
            Pattern(h.lower(), "glob")
            for h in (*strings(listener.get("host_name")), *strings(listener.get("host_names")))
        )
        everything = (Match(hosts),) if hosts else ()
        made: list[Rule] = []
        path_map = maps.get(_tail(rule.get("url_path_map_name")))
        if path_map is not None:
            for path_rule in blocks(path_map, "path_rule"):
                paths = tuple(Pattern(p, "anycase") for p in strings(path_rule.get("paths")))
                label = f"{name}: {path_rule.get('name')}"
                made.append(place(path_rule, "", (Match(hosts, paths),), label))
            made.append(place(path_map, "default_", everything, f"{name}: default"))
        else:
            made.append(place(rule, "", everything, name))
        port = ports.get(_tail(listener.get("frontend_port_name")), {})
        protocol = str(listener.get("protocol") or "").upper()
        by_port.setdefault((int(number(port.get("port"), 0)), protocol), []).extend(made)
    found = tuple(
        Listener(port, protocol, tuple(sorted(made, key=_open_ended)), address)
        for (port, protocol), made in by_port.items()
    )
    return Balancer(address, "Application Gateway", found)


def _open_ended(rule: Rule) -> bool:
    """Put rules for named hosts before those that take every host."""
    return not any(m.hosts for m in rule.matches)


# Front Door ----------------------------------------------------------------------------------


def front_doors(names: Names) -> list[Balancer]:
    """Return the Front Door profiles, with their routes and origin groups."""
    out: list[Balancer] = []
    endpoints = names.by_owner(
        ("azurerm_cdn_frontdoor_endpoint",), "cdn_frontdoor_profile_id", _FRONT
    )
    routes = names.by_owner(
        ("azurerm_cdn_frontdoor_route",),
        "cdn_frontdoor_endpoint_id",
        "azurerm_cdn_frontdoor_endpoint",
    )
    group_kind = "azurerm_cdn_frontdoor_origin_group"
    origins = names.by_owner(
        ("azurerm_cdn_frontdoor_origin",), "cdn_frontdoor_origin_group_id", group_kind
    )
    for address in names.of_type(_FRONT):
        rules: list[tuple[tuple[int, int], Rule]] = []
        called: set[str] = set()
        for endpoint in endpoints.get(address, []):
            for route in routes.get(endpoint, []):
                hosts = tuple(
                    Pattern(h.lower(), "glob")
                    for d in names.used(route, "azurerm_cdn_frontdoor_custom_domain")
                    if (h := names.text(d, "host_name"))
                )
                called |= {h.text for h in hosts}
                group = names.one(route, "cdn_frontdoor_origin_group_id", group_kind)
                sends = tuple(_origin(names, o) for o in origins.get(group or "", []))
                sends = tuple(s for s in sends if s.weight > 0)
                for path in strings(names.get(route, "patterns_to_match")) or ("/*",):
                    whole = not path.endswith("*")
                    kind = "exact" if whole else "prefix"
                    text = path if whole else path[:-1]
                    if text.endswith("/") and not whole and text != "/":
                        text, kind = text.rstrip("/"), "segments"
                    match = Match(hosts, (Pattern(text, kind),))  # type: ignore[arg-type]
                    rule = Rule((match,), sends or (Send((), through=group or route),), route,
                                f"route {path}", fails_over=True)  # fmt: skip
                    rules.append(((0 if whole else 1, -len(path)), rule))
        rules.sort(key=lambda item: item[0])
        listener = Listener(0, "HTTPS", tuple(r for _, r in rules), address)
        aliases = tuple(Pattern(h, "glob") for h in sorted(called))
        out.append(Balancer(address, "Azure Front Door", (listener,), aliases))
    return out


def _origin(names: Names, address: str) -> Send:
    on = names.get(address, "enabled") is not False
    to = tuple(_behind_address(names, names.get(address, "host_name")))
    if not to:
        to = tuple(names.used(address, *_APPS, attribute="host_name")[:1])
    weight = number(names.get(address, "weight"), 500.0)  # what the Terraform provider sets
    rank = int(number(names.get(address, "priority"), 1.0)) - 1
    return Send(to, weight if on else 0.0, rank, through=address)


# Traffic Manager -----------------------------------------------------------------------------

_POINTS: Final = tuple(
    f"azurerm_traffic_manager_{k}_endpoint" for k in ("azure", "external", "nested")
)


def _probed(names: Names, address: str) -> float:
    """Return the seconds until callers leave a failed endpoint, on average.

    One failure more than is tolerated, the last of which may run into its timeout, and then what
    is left of the time a name is kept: 30 seconds, 3 and 10 seconds when the profile gives none
    (https://learn.microsoft.com/azure/traffic-manager/traffic-manager-monitoring, 26 Dec 2026).
    """
    monitor = next(iter(names.blocks(address, "monitor_config")), {})
    dns = next(iter(names.blocks(address, "dns_config")), {})
    every = number(monitor.get("interval_in_seconds"), 30.0)
    fails = number(monitor.get("tolerated_number_of_failures"), 3.0) + 1
    limit = number(monitor.get("timeout_in_seconds"), 10.0 if every > 10 else 9.0)
    return noticed(every, fails, number(dns.get("ttl"), 60.0)) + limit


def traffic_managers(names: Names) -> list[Balancer]:
    """Return the Traffic Manager profiles, which answer names with one of their endpoints."""
    points = names.by_owner(_POINTS, "profile_id", _PROFILE)
    out: list[Balancer] = []
    for address in names.of_type(_PROFILE):
        method = names.text(address, "traffic_routing_method").lower()
        sends: list[Send] = []
        for point in points.get(address, []):
            if names.get(point, "enabled") is False:
                continue
            value = names.get(point, "target_resource_id") or names.get(point, "target")
            to = tuple(_behind_address(names, value))
            weight = number(names.get(point, "weight"), 1.0) if method == "weighted" else 1.0
            rank = int(number(names.get(point, "priority"), 1.0)) if method == "priority" else 0
            sends.append(Send(to, weight, rank, through=point))
        notes: tuple[str, ...] = ()
        if len(sends) > 1 and method not in ("weighted", "priority"):
            notes = (
                f"{address} answers callers by where they are, which the code doesn't say; they "
                "are divided evenly",
            )
        lowest = min((s.rank for s in sends), default=0)
        sends = [Send(s.to, s.weight, s.rank - lowest, through=s.through) for s in sends]
        rule = Rule((), tuple(sends), address, f"{method or 'its'} routing", fails_over=True,
                    notices=_probed(names, address), notes=notes)  # fmt: skip
        listeners = (Listener(rules=(rule,)),) if sends else ()
        dns = next(iter(names.blocks(address, "dns_config")), {})
        called = str(dns.get("relative_name") or "")
        hosts = (Pattern(f"{called}.trafficmanager.net"),) if called and "$" not in called else ()
        out.append(Balancer(address, "Traffic Manager", listeners, hosts, carries=False))
    return out
