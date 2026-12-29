"""The ways in to what runs on Azure, taken from cloudg's list.

cloudg keeps the settings of a resource as Azure returns them. On Azure traffic from the internet
gets to a machine when it has a public address or a load balancer in front, and when the network
security groups of its subnet and of its network card both let it in. A data store has one switch
for its public address and a list of its own. Here each way becomes a
:class:`~stackweight.security.model.LiveDoor`; :mod:`stackweight.security.gates` works out what is
open.
"""

from __future__ import annotations

import contextlib
import ipaddress
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Self

from stackweight.security.addresses import network
from stackweight.security.assets import Asset, objects, port_span, protocol_word, strings, text
from stackweight.security.model import LiveDoor, LiveNetworkRule, LiveWall

__all__ = ["Azure"]

_MANAGER: Final = "microsoft.network/networkmanagers"
_BALANCER: Final = "microsoft.network/loadbalancers"
_EVERYBODY: Final = LiveNetworkRule(allow=True, source="0.0.0.0/0")
_ANYWHERE: Final = frozenset({"*", "0.0.0.0/0", "virtualnetwork", "any"})

_PORTS: Final[Mapping[str, str]] = {
    "microsoft.sql/servers": "1433",
    "microsoft.dbforpostgresql/flexibleservers": "5432",
    "microsoft.dbformysql/flexibleservers": "3306",
    "microsoft.cache/redis": "6379, 6380",
    "microsoft.servicebus/namespaces": "443, 5671-5672",
    "microsoft.eventhub/namespaces": "443, 5671-5672, 9093",
}
"""The ports of a database or a queue. Every other service answers on 443."""

_LISTED: Final = frozenset(
    {
        *("microsoft.storage/storageaccounts", "microsoft.keyvault/vaults"),
        *("microsoft.documentdb/databaseaccounts", "microsoft.containerregistry/registries"),
    }
)
"""Services that say in their own settings whom they let in, and let everyone in without a list."""


_WITH_SPANS: Final = frozenset(_PORTS) - {
    "microsoft.servicebus/namespaces",
    "microsoft.eventhub/namespaces",
}
"""Databases, whose list has the first and the last address of each rule."""


@dataclass(slots=True)
class Azure:
    """What decides about traffic in the subscriptions that were read.

    Attributes:
        by_id: Every resource, by its id in lower case.
        managers: The network managers whose security rules come before every security group, when
            those rules were not read.
    """

    by_id: dict[str, Asset] = field(default_factory=dict)
    managers: list[Asset] = field(default_factory=list)

    @classmethod
    def of(cls, assets: Iterable[Asset], *, managed: bool) -> Self:
        """Index what is about networks. ``managed``: the rules of network managers were read."""
        out = cls()
        ruled = set()
        for asset in assets:
            if asset.provider != "azure":
                continue
            out.by_id[asset.id.lower()] = asset
            if asset.native == _MANAGER:
                if "securityadmin" in {
                    s.lower() for s in strings(asset.metadata.get("scope_accesses"))
                }:
                    out.managers.append(asset)
            elif asset.native.startswith(f"{_MANAGER}/securityadminconfigurations"):
                ruled.add(asset.id.lower().partition("/securityadminconfigurations")[0])
        if managed:
            out.managers = [m for m in out.managers if m.id.lower() in ruled]
        return out

    def doors(self, asset: Asset) -> list[LiveDoor] | None:
        """Return the ways in to a resource; ``None`` when nobody connects to its kind."""
        kinds: dict[str, Callable[[Asset], Iterator[LiveDoor]]] = {
            "microsoft.compute/virtualmachines": self._machine,
            "microsoft.compute/virtualmachinescalesets": self._scale_set,
            _BALANCER: self._front,
            "microsoft.network/applicationgateways": self._front,
            "microsoft.web/sites": self._site,
            "microsoft.app/containerapps": self._container_app,
            "microsoft.containerservice/managedclusters": self._cluster,
            "microsoft.cdn/profiles": self._profile,
        }
        work = kinds.get(asset.native)
        if work is None and (asset.native in _PORTS or asset.native in _LISTED):
            work = self._service
        return None if work is None else list(work(asset))

    # -- machines --------------------------------------------------------------------------------

    def _machine(self, asset: Asset) -> Iterator[LiveDoor]:
        cards = [
            self.by_id.get(c.lower()) for c in strings(asset.metadata.get("network_interfaces"))
        ]
        if not cards or None in cards:
            yield LiveDoor(address_note="which network cards it has was not read")
        for card in cards:
            if card is not None:
                yield from self._card(card)

    def _card(self, card: Asset) -> Iterator[LiveDoor]:
        subnet = self._named(card.metadata.get("subnet_id"))
        walls = self._walls(card, subnet)
        route, why = self._route(subnet)
        public = strings(card.metadata.get("public_ip_ids"))
        read = "public_ip_ids" in card.metadata
        yield LiveDoor(
            address=bool(public) if read else None,
            address_note=_address(bool(public) if read else None),
            route=route,
            route_note=why,
            walls=walls or [self._bare(public)],
        )
        for front, ports in self._fronts(card):
            public = strings(front.metadata.get("frontend_public_ip_ids")) if front else []
            if front is not None and not public:
                continue
            yield LiveDoor(
                address=None if front is None else True,
                address_note=(
                    "what the load balancer in front of it looks like was not read"
                    if front is None
                    else f"the load balancer {front.name} is in front of it"
                ),
                route=route,
                route_note=why,
                walls=walls or [self._bare(public)],
                listens=ports,
                listens_note=_ports_unread(front) if front is not None and ports is None else None,
            )

    def _fronts(self, card: Asset) -> Iterator[tuple[Asset | None, str | None]]:
        """Return the load balancers in front of a card, with the ports they send to it.

        ``None`` for a load balancer that was not read.
        """
        held: dict[str, set[str]] = {}
        for config in _rules(_properties(card), "ipConfigurations"):
            for name in ("loadBalancerBackendAddressPools", "loadBalancerInboundNatRules"):
                for one in objects(config.get(name)):
                    whole = str(one.get("id")).lower()
                    held.setdefault("/".join(whole.split("/")[:9]), set()).add(whole)
        for balancer, parts in held.items():
            front = self._named(balancer)
            yield front, None if front is None else _sent(front, parts)

    def _scale_set(self, _: Asset) -> Iterator[LiveDoor]:
        yield LiveDoor(address_note="what its machines' network cards look like was not read")

    def _named(self, identifier: object) -> Asset | None:
        return self.by_id.get(identifier.lower()) if isinstance(identifier, str) else None

    def _walls(self, card: Asset, subnet: Asset | None) -> list[LiveWall]:
        """Return the security groups on the way: of the subnet first, then of the card."""
        out = []
        if subnet is None:
            out.append(LiveWall(name="network", what="the firewall of its subnet"))
        elif group := subnet.metadata.get("nsg_id"):
            out.append(self._wall("network", "the firewall of its subnet", group, card))
        if group := card.metadata.get("nsg_id"):
            out.append(self._wall("firewall", "its firewall", group, card))
        if out and self.managers:
            what = f"the rules of the network manager {self.managers[0].name}"
            out = [LiveWall(name="network", what=what[:512])]
        return out

    def _wall(self, name: str, what: str, identifier: object, card: Asset) -> LiveWall:
        group = self._named(identifier)
        short = group.name if group is not None else str(identifier).rpartition("/")[2]
        rules = None
        if group is not None:
            rules = _ordered(objects(group.metadata.get("ingress_rules")), _Self.of(card))
        return LiveWall.model_validate(
            {"name": name, "what": f"{what} ({short})"[:512], "rules": rules}
        )

    def _bare(self, public: Iterable[str]) -> LiveWall:
        """Return what guards a machine without any security group: that depends on its address."""
        sizes = {
            str(a.metadata.get("sku")).lower() if (a := self._named(p)) is not None else ""
            for p in public
        }
        what = "no firewall is in front of it, and its address"
        if sizes and sizes <= {"standard", "standardv2"}:
            # https://learn.microsoft.com/azure/virtual-network/ip-services/public-ip-addresses
            return LiveWall(name="firewall", what=f"{what}, a Standard one,"[:512], rules=[])
        if sizes == {"basic"}:
            return LiveWall(name="firewall", what=f"{what}, a Basic one,", rules=[_EVERYBODY])
        return LiveWall(name="firewall", what=what)

    def _route(self, subnet: Asset | None) -> tuple[bool | None, str | None]:
        """Return whether replies go back to the internet, and why not."""
        if subnet is None:
            return None, "the routes of its subnet were not read"
        wanted = subnet.metadata.get("route_table")
        if not wanted:
            return True, "its subnet has a route to the internet"
        table = self._named(wanted)
        if table is None or not isinstance(table.metadata.get("routes"), list):
            return None, "the routes of its subnet were not read"
        for route in objects(table.metadata["routes"]):
            hop = str(route.get("next_hop_type")).lower()
            if route.get("address_prefix") != "0.0.0.0/0" or hop == "internet":
                continue
            if hop == "none":
                return False, "the routes of its subnet drop what goes to the internet"
            return None, (
                "its subnet sends what goes to the internet to another machine first, and whether "
                "replies get back from there is not known"
            )
        return True, "its subnet has a route to the internet"

    # -- what stands in front --------------------------------------------------------------------

    def _front(self, asset: Asset) -> Iterator[LiveDoor]:
        read = "frontend_public_ip_ids" in asset.metadata
        public = bool(strings(asset.metadata.get("frontend_public_ip_ids"))) if read else None
        ports = _forwarded(asset, "frontendPort")
        yield LiveDoor(
            address=public,
            address_note=_address(public),
            walls=list(self._around(asset)),
            listens=ports,
            listens_note=None if ports is not None else _ports_unread(asset),
        )

    def _around(self, gateway: Asset) -> Iterator[LiveWall]:
        """Return the security groups of the subnets that an application gateway is in."""
        for config in _rules(_properties(gateway), "gatewayIPConfigurations"):
            subnet = self._named(_dig(config, "subnet").get("id"))
            if subnet is None:
                yield LiveWall(name="network", what="the firewall of its subnet")
            elif group := subnet.metadata.get("nsg_id"):
                yield self._wall("network", "the firewall of its subnet", group, gateway)

    def _profile(self, _: Asset) -> Iterator[LiveDoor]:
        yield LiveDoor(address=True, address_note="it is a public web address", listens="80, 443")

    # -- services --------------------------------------------------------------------------------

    def _service(self, asset: Asset) -> Iterator[LiveDoor]:
        said = asset.metadata.get("public_network_access")
        properties = _properties(asset)
        public = None if said is None else str(said).lower() == "enabled"
        if public is None and asset.native in _LISTED and properties:
            public = True  # Azure leaves the switch out where nobody has touched it
        yield LiveDoor(
            address=public,
            address_note=_switch(public),
            walls=[LiveWall(name="firewall", what="its own firewall", rules=_own_list(asset))],
            listens=_service_ports(asset),
        )

    def _site(self, asset: Asset) -> Iterator[LiveDoor]:
        said = asset.metadata.get("public_network_access")
        public = str(said).lower() != "disabled" if said or _properties(asset) else None
        listed = asset.metadata.get("access_restrictions")
        rules = None
        if isinstance(listed, list):
            own = [r for r in objects(listed) if not r.get("scm")]
            rules = [
                LiveNetworkRule(
                    allow=str(r.get("action")).lower() == "allow",
                    source=_source(r.get("ip") or r.get("subnet") or r.get("service_tag")),
                )
                for r in own
            ] or [_EVERYBODY]
        yield LiveDoor(
            address=public,
            address_note=_switch(public),
            walls=[LiveWall(name="firewall", what="its list of who may connect", rules=rules)],
            listens="80, 443" if asset.metadata.get("https_only") is not True else "443",
        )

    def _container_app(self, asset: Asset) -> Iterator[LiveDoor]:
        outside, note = self._takes_from_outside(asset)
        way = _dig(_properties(asset), "configuration", "ingress")
        listed = objects(way.get("ipSecurityRestrictions"))
        allows = any(str(r.get("action")).lower() == "allow" for r in listed)
        rules = [
            LiveNetworkRule(
                allow=str(r.get("action")).lower() == "allow",
                source=_source(r.get("ipAddressRange")),
            )
            for r in listed
        ]
        yield LiveDoor(
            address=outside,
            address_note=note,
            walls=[
                LiveWall(
                    name="firewall",
                    what="its list of who may connect",
                    rules=rules if allows else [*rules, _EVERYBODY],
                )
            ],
            listens="80, 443",
        )

    def _takes_from_outside(self, asset: Asset) -> tuple[bool | None, str]:
        """Return whether a container app is open to the internet, by its environment as well."""
        if not _properties(asset):
            return None, "from where it takes requests was not read"
        if not asset.metadata.get("ingress_external"):
            return False, "it takes no requests from outside its environment"
        around = self._named(
            _properties(asset).get("managedEnvironmentId")
            or _properties(asset).get("environmentId")
        )
        if around is None:
            return None, "whether its environment has a public address was not read"
        if around.metadata.get("internal") is True:
            return False, "its environment has no public address"
        return True, "it takes requests from outside its environment"

    def _cluster(self, asset: Asset) -> Iterator[LiveDoor]:
        access = _dig(_properties(asset), "apiServerAccessProfile")
        ranges = strings(asset.metadata.get("api_server_authorized_ip_ranges"))
        private = access.get("enablePrivateCluster") is True
        known = bool(_properties(asset))
        yield LiveDoor(
            address=not private if known else None,
            address_note=(
                "whether its control plane has a public address was not read"
                if not known
                else f"its control plane has {'no' if private else 'a'} public address"
            ),
            walls=[
                LiveWall(
                    name="firewall",
                    what="the list of its control plane",
                    rules=_allowed(ranges) if ranges else [_EVERYBODY],
                )
            ],
            listens="443",
        )


# -- lists of rules ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Self:
    """What a rule can name a network card by."""

    addresses: tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]
    groups: frozenset[str]

    @classmethod
    def of(cls, card: Asset) -> Self:
        """Return the private addresses of a card and the application groups it is in."""
        found = []
        for one in strings(card.metadata.get("private_ips")):
            with contextlib.suppress(ValueError):
                found.append(ipaddress.ip_address(one))
        groups = strings(card.metadata.get("security_groups"))
        return cls(tuple(found), frozenset(g.lower() for g in groups))

    def is_meant(self, rule: Mapping[str, Any]) -> bool | None:
        """Whether a rule is for this card; ``None`` when that can't be told.

        Azure has turned the public address into the private one before it looks at the rules.
        """
        groups = {g.lower() for g in strings(rule.get("destination_application_security_groups"))}
        if groups:
            return bool(groups & self.groups)
        named = strings(rule.get("destination_address_prefixes"))
        if not named or {n.lower() for n in named} & _ANYWHERE:
            return True
        ranges = [n for name in named if (n := network(name)) is not None]
        if not self.addresses or len(ranges) < len(named):
            return None
        return any(a in n for a in self.addresses for n in ranges)


def _ordered(rules: Iterable[Mapping[str, Any]], own: _Self) -> list[LiveNetworkRule]:
    """Return the rules of a security group in the order that Azure looks at them."""
    out = []
    for rule in sorted(rules, key=_priority):
        meant = own.is_meant(rule)
        if meant is False:
            continue
        protocol = protocol_word(rule.get("protocol"))
        for port in strings(rule.get("destination_port_ranges")) or ["*"]:
            low, _, high = port.partition("-")
            out += [
                LiveNetworkRule(
                    allow=str(rule.get("access")).lower() == "allow",
                    source=_source(source),
                    ports="all" if port == "*" else port_span(low, high or None, protocol),
                    protocol=protocol,
                    some=meant is None,
                )
                for source in strings(rule.get("source_address_prefixes"))
            ]
    return out


def _priority(rule: Mapping[str, Any]) -> int:
    value = rule.get("priority")
    return value if isinstance(value, int) else 65_536


def _source(value: object) -> str:
    """Return whom a rule is about. ``Any`` and ``*`` are everybody."""
    word = text(value, 200)
    return "0.0.0.0/0" if word.lower() in ("*", "any", "internet") else word or "nobody named"


def _allowed(ranges: Iterable[str]) -> list[LiveNetworkRule]:
    return [LiveNetworkRule(allow=True, source=_source(r)) for r in ranges]


def _service_ports(asset: Asset) -> str:
    if asset.native == "microsoft.cache/redis" and _properties(asset):
        return "6379, 6380" if _properties(asset).get("enableNonSslPort") is True else "6380"
    return _PORTS.get(asset.native, "443")


def _own_list(asset: Asset) -> list[LiveNetworkRule] | None:
    """Return the list that a service keeps itself, or ``None`` when it was not read."""
    data = asset.metadata
    ranges = strings(data.get("ip_rules"))
    if asset.native in _WITH_SPANS:
        listed = data.get("firewall_rules")
        if not isinstance(listed, list):
            return None
        if not listed and asset.native == "microsoft.cache/redis":
            return [_EVERYBODY]  # without a rule, a cache lets everybody in
        return [r for s in objects(listed) for r in _allowed(_span(s))]
    if asset.native == "microsoft.documentdb/databaseaccounts":
        return _allowed(ranges) if ranges or data.get("vnet_filter") else [_EVERYBODY]
    said = str(data.get("network_default_action")).lower()
    if said == "deny":
        # A queue uses its list only once there is something in it, and which networks are in it
        # is not in cloudg's list.
        return None if not ranges and asset.native not in _LISTED else _allowed(ranges)
    return [_EVERYBODY] if said == "allow" or asset.native in _LISTED else None


def _span(rule: Mapping[str, Any]) -> list[str]:
    """Return the ranges between the first and the last address of a rule."""
    try:
        first = ipaddress.IPv4Address(str(rule.get("start")))
        last = ipaddress.IPv4Address(str(rule.get("end")))
        return [str(n) for n in ipaddress.summarize_address_range(first, last)]
    except ValueError:
        return []


# -- settings as Azure returns them --------------------------------------------------------------


def _properties(asset: Asset) -> Mapping[str, Any]:
    found = asset.metadata.get("properties")
    return found if isinstance(found, Mapping) else {}


def _dig(value: Mapping[str, Any], *names: str) -> Mapping[str, Any]:
    for name in names:
        found = value.get(name)
        value = found if isinstance(found, Mapping) else {}
    return value


def _address(public: bool | None) -> str:
    if public is None:
        return "whether it has a public address was not read"
    return f"it has {'a' if public else 'no'} public address"


def _switch(public: bool | None) -> str:
    if public is None:
        return "whether its public address is on was not read"
    return f"its public address is {'on' if public else 'off'}"


def _ports_unread(front: Asset) -> str:
    return f"which ports {front.name} passes on was not read"[:512]


def _forwarded(front: Asset, name: str) -> str | None:
    """Return the ports that a load balancer or a gateway takes, or ``None`` if not read."""
    settings = _properties(front)
    if front.native != _BALANCER:
        return _listeners(settings)
    if not {"loadBalancingRules", "inboundNatRules"} & settings.keys():
        return None
    return _in_words(
        [*_rules(settings, "loadBalancingRules"), *_rules(settings, "inboundNatRules")], name
    )


def _listeners(settings: Mapping[str, Any]) -> str | None:
    """Return the ports that an application gateway listens on at its public address."""
    if "httpListeners" not in settings:
        return None
    outside = {
        str(c.get("id")).lower()
        for c in objects(settings.get("frontendIPConfigurations"))
        if _dig(c, "properties", "publicIPAddress")
    }
    ports = {
        str(p.get("id")).lower(): _dig(p, "properties").get("port")
        for p in objects(settings.get("frontendPorts"))
    }
    found = [
        str(ports.get(str(_dig(rule, "frontendPort").get("id")).lower()))
        for rule in _rules(settings, "httpListeners")
        if str(_dig(rule, "frontendIPConfiguration").get("id")).lower() in outside
    ]
    return ", ".join(dict.fromkeys(p for p in found if p.isdigit()))[:512]


def _sent(front: Asset, parts: set[str]) -> str | None:
    """Return the ports of a machine that a load balancer sends to.

    Args:
        front: The load balancer.
        parts: The pools and the rules of it that name the machine.
    """
    settings = _properties(front)
    if not {"loadBalancingRules", "inboundNatRules"} & settings.keys():
        return None
    kept = []
    for rule in _rules(settings, "loadBalancingRules"):
        pools = [_dig(rule, "backendAddressPool"), *objects(rule.get("backendAddressPools"))]
        if any(str(p.get("id")).lower() in parts for p in pools):
            kept.append(rule)
    for whole in objects(settings.get("inboundNatRules")):
        rule = _dig(whole, "properties")
        if {
            str(whole.get("id")).lower(),
            str(_dig(rule, "backendAddressPool").get("id")).lower(),
        } & parts:
            kept.append(rule)
    return _in_words(kept, "backendPort")


def _in_words(rules: Iterable[Mapping[str, Any]], name: str) -> str:
    out: list[str] = []
    for rule in rules:
        port, protocol = rule.get(name), str(rule.get("protocol")).lower()
        if not isinstance(port, int):
            continue
        if port == 0:
            return "all"
        out += [str(port)] if protocol != "udp" else []
        out += [f"udp {port}"] if protocol in ("udp", "all") else []
    return ", ".join(dict.fromkeys(out))[:512]


def _rules(settings: Mapping[str, Any], name: str) -> Iterator[Mapping[str, Any]]:
    for rule in objects(settings.get(name)):
        inner = rule.get("properties")
        yield inner if isinstance(inner, Mapping) else rule
