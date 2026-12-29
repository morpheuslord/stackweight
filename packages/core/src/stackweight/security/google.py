"""The ways in to what runs on Google Cloud, taken from cloudg's list.

A machine is reached from the internet when it has an external address, its network has a route
back, and the firewall rules of the network let the port in. Those rules are for the whole
network: which machine each one is for follows from its tags or its service account, and the
smallest number wins. Services such as Cloud SQL and Cloud Run have a switch and a list of their
own. Each way becomes a :class:`~stackweight.security.model.LiveDoor`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Self

from stackweight.security.assets import Asset, objects, port_span, protocol_word, strings, text
from stackweight.security.gates import from_anyone
from stackweight.security.model import LiveDoor, LiveNetworkRule, LiveRule, LiveWall
from stackweight.security.ports import NO_PORT, Ports

__all__ = ["Google"]

_RULE: Final = "compute.googleapis.com/Firewall"
_MACHINE: Final = "compute.googleapis.com/Instance"
_POOL: Final = "compute.googleapis.com/TargetPool"
_FRONTS: Final = frozenset(
    {"compute.googleapis.com/ForwardingRule", "compute.googleapis.com/GlobalForwardingRule"}
)
_SERVICES: Final = frozenset(
    {"compute.googleapis.com/BackendService", "compute.googleapis.com/RegionBackendService"}
)
_GROUPS: Final = frozenset(
    {"compute.googleapis.com/InstanceGroup", "compute.googleapis.com/RegionInstanceGroup"}
)
_MANAGERS: Final = frozenset(
    {
        "compute.googleapis.com/InstanceGroupManager",
        "compute.googleapis.com/RegionInstanceGroupManager",
    }
)
_POLICIES: Final = frozenset(
    {
        *("compute.googleapis.com/FirewallPolicy", "compute.googleapis.com/NetworkFirewallPolicy"),
        "compute.googleapis.com/RegionNetworkFirewallPolicy",
    }
)
_EVERYBODY: Final = LiveNetworkRule(allow=True, source="0.0.0.0/0")
_SQL: Final = {"POSTGRES": "5432", "MYSQL": "3306", "SQLSERVER": "1433"}
_OUTSIDE: Final = frozenset({"EXTERNAL", "EXTERNAL_MANAGED", "EXTERNAL_PASSTHROUGH"})
_SWITCHES: Final = {"public": "it has a public address", "private": "it has no public address"}


@dataclass(slots=True)
class Google:
    """What decides about traffic in the projects that were read.

    Attributes:
        rules: The firewall rules of a network, by its id.
        routes: The routes of a network that lead to the internet; no entry when none was read.
        pools: The load balancers that pass a visitor's packets on to a machine, by its id.
        groups: The groups of machines that such a load balancer sends to.
        managers: What fills each group, by the id of the group: where it is, and its name.
        above: The firewall policies of the organization and its folders, which come first, each
            with what it is for.
        policies: The firewall policies of each network.
        first: The networks whose policy comes before their rules.
        read: The projects of which any firewall rule was read.
    """

    rules: dict[str, list[Asset]] = field(default_factory=dict)
    routes: dict[str, list[Asset]] = field(default_factory=dict)
    pools: dict[str, list[Asset]] = field(default_factory=dict)
    groups: list[tuple[Asset, Asset]] = field(default_factory=list)
    managers: dict[str, tuple[str, str]] = field(default_factory=dict)
    above: list[tuple[Asset, set[str]]] = field(default_factory=list)
    policies: dict[str, dict[str, Asset]] = field(default_factory=dict)
    first: set[str] = field(default_factory=set)
    read: set[str | None] = field(default_factory=set)

    @classmethod
    def of(cls, assets: Collection[Asset], links: Iterable[tuple[Asset, Asset, str]]) -> Self:
        """Index what is about networks."""
        out = cls()
        for asset in assets:
            if asset.native == _RULE:
                out.rules.setdefault(str(asset.metadata.get("network")), []).append(asset)
                out.read.add(asset.account)
            if asset.native == "compute.googleapis.com/FirewallPolicy" and _rows(asset):
                out.above.append((asset, _holders(asset)))
            if asset.metadata.get("firewall_policy_order") == "BEFORE_CLASSIC_FIREWALL":
                out.first.add(asset.id)
        ahead: dict[str, list[Asset]] = {}
        for source, target, _ in links:
            ahead.setdefault(source.id, []).append(target)
            if source.native == "compute.googleapis.com/Route":
                out.routes.setdefault(target.id, []).append(source)
            if source.native in _MANAGERS and target.native in _GROUPS:
                out.managers[target.id] = (source.region, source.name)
            is_network = target.native == "compute.googleapis.com/Network"
            if is_network and source.native in _POLICIES and _rows(source):
                out.policies.setdefault(target.id, {})[source.id] = source
        for front in assets:
            if front.native in _FRONTS and _is_public(front):
                for behind in ahead.get(front.id, ()):
                    out._behind(front, behind, ahead)
        return out

    def _behind(self, front: Asset, behind: Asset, ahead: Mapping[str, list[Asset]]) -> None:
        """Add what a forwarding rule passes packets on to. A proxy is where they end."""
        passes = behind.metadata.get("load_balancing_scheme") == "EXTERNAL"
        if behind.native in _SERVICES and not (passes and _is_regional(front)):
            return
        if behind.native not in _SERVICES and behind.native != _POOL:
            return
        for one in ahead.get(behind.id, ()):
            if one.native == _MACHINE:
                self.pools.setdefault(one.id, []).append(front)
            elif one.native in _GROUPS:
                self.groups.append((front, one))

    def doors(self, asset: Asset) -> list[LiveDoor] | None:
        """Return the ways in to a resource; ``None`` when nobody connects to its kind."""
        kinds: dict[str, Callable[[Asset], Iterator[LiveDoor]]] = {
            _MACHINE: self._machine,
            **dict.fromkeys(_FRONTS, self._front),
            "sqladmin.googleapis.com/Instance": self._database,
            "run.googleapis.com/Service": self._service,
            "container.googleapis.com/Cluster": self._cluster,
            "redis.googleapis.com/Instance": self._inside,
            "storage.googleapis.com/Bucket": self._bucket,
        }
        work = kinds.get(asset.native)
        return None if work is None else list(work(asset))

    # -- machines --------------------------------------------------------------------------------

    def _machine(self, asset: Asset) -> Iterator[LiveDoor]:
        data = asset.metadata
        if data.get("summary_only") or not isinstance(data.get("public_ips"), list):
            yield LiveDoor(address_note="whether it has a public address was not read")
            return
        public = strings(data.get("public_ips"))
        networks = strings(data.get("networks")) or [""]
        # Which of several network cards has the address is not in cloudg's list.
        settled = not public or len(networks) == 1
        for name in networks:
            route, why = self._route(asset, name)
            wall = self._wall(asset, name)
            for family in sorted({"v6" if ":" in p else "v4" for p in public} or {"v4"}):
                yield LiveDoor.model_validate(
                    {
                        "address": bool(public) if settled else None,
                        "address_note": _SWITCHES["public" if public else "private"]
                        if settled
                        else "which of its networks its public address is in was not read",
                        "route": route,
                        "route_note": why,
                        "walls": [wall],
                        "family": family,
                    }
                )
            for front, sure in self._fronts(asset):
                yield LiveDoor(
                    address=True if sure else None,
                    address_note=(
                        f"the load balancer {front.name} is in front of it"
                        if sure
                        else f"whether the load balancer {front.name} sends to it was not read"
                    )[:512],
                    route=route,
                    route_note=why,
                    walls=[wall],
                    listens=_taken(front),
                )

    def _fronts(self, asset: Asset) -> Iterator[tuple[Asset, bool]]:
        """Return the load balancers in front of a machine, and whether that is certain."""
        for front in self.pools.get(asset.id, ()):
            yield front, True
        for front, group in self.groups:
            if _is_near(asset, group):
                inside = self._is_in(asset, group)
                if inside is not False:
                    yield front, inside is True

    def _is_in(self, machine: Asset, group: Asset) -> bool | None:
        """Return whether a machine is in a group: one that Google made says who made it."""
        if "created_by" not in machine.metadata:
            return None
        said = str(machine.metadata["created_by"])
        place, is_made, name = said.partition("/instanceGroupManagers/")
        made = (place.rpartition("/")[2], name)
        manager = self.managers.get(group.id)
        if manager is not None:
            return made == manager
        # What fills this group is not in the list. By hand, anything can be in it.
        return True if is_made and made == (group.region, group.name) else None

    def _governed(self, asset: Asset, network: str) -> LiveWall | None:
        """Return the firewall policies of a machine together with the rules of its network."""
        own = list(self.policies.get(network, {}).values())
        above = _over(asset, self.above)
        if not own and not above:
            return None
        said = [r for p in (*own, *above) for r in _rows(p)]
        if any("targets" not in r for r in said):
            return LiveWall(name="firewall", what="the firewall policy of its network")
        near = [p for p in own if p.region == "global" or _is_near(asset, p)]
        near.sort(key=lambda p: p.region != "global")
        rules = _ordered(r for r in self.rules.get(network, ()) if _is_for(r, asset))
        policies = [r for p in near for r in _policy(p, asset, network)]
        both = [*policies, *rules] if network in self.first else [*rules, *policies]
        first = [r for p in above for r in _policy(p, asset, network)]
        names = ", ".join(p.name for p in (*above, *near))
        what = f"the firewall policy {names} with the rules of its network"
        return LiveWall(name="firewall", what=what[:512], rules=[*first, *both])

    def _wall(self, asset: Asset, network: str) -> LiveWall:
        governed = self._governed(asset, network)
        if governed is not None:
            return governed
        if asset.account not in self.read and network not in self.rules:
            return LiveWall(name="firewall", what="the firewall of its network")
        held = [r for r in self.rules.get(network, ()) if _is_for(r, asset)]
        names = ", ".join(r.name for r in held if r.metadata.get("allows_internet_ingress"))
        what = f"its firewall ({names})" if names else "the firewall of its network"
        return LiveWall(name="firewall", what=what[:512], rules=_ordered(held))

    def _route(self, asset: Asset, network: str) -> tuple[bool | None, str]:
        known = self.routes.get(network)
        if known is None:
            return None, "the routes of its network were not read"
        tags = set(strings(asset.metadata.get("network_tags")))
        for route in known:
            only = set(strings(route.metadata.get("network_tags")))
            leads = route.metadata.get("to_internet") is True
            if leads and (not only or only & tags):
                return True, "its network has a route to the internet"
        return False, "its network has no route to the internet"

    # -- what has a switch and a list of its own -------------------------------------------------

    def _front(self, asset: Asset) -> Iterator[LiveDoor]:
        data = asset.metadata
        scheme = data.get("load_balancing_scheme")
        public = None if scheme is None else _is_public(asset)
        ports = _taken(asset)
        yield LiveDoor(
            address=public,
            address_note=_address(public),
            listens=ports,
            listens_note=None if ports else "which ports it takes was not read",
        )

    def _database(self, asset: Asset) -> Iterator[LiveDoor]:
        data = asset.metadata
        said = data.get("public_ip_enabled")
        public = said if isinstance(said, bool) else None
        listed = data.get("authorized_networks")
        yield LiveDoor(
            address=public,
            address_note=_address(public),
            walls=[
                LiveWall(
                    name="firewall",
                    what="its list of authorized networks",
                    rules=_allowed(strings(listed)) if isinstance(listed, list) else None,
                )
            ],
            listens=_SQL.get(str(data.get("database_version")).partition("_")[0]),
        )

    def _service(self, asset: Asset) -> Iterator[LiveDoor]:
        said = asset.metadata.get("ingress")
        public = None if said is None else said in ("all", "INGRESS_TRAFFIC_ALL")
        notes = {
            None: "from where it takes requests was not read",
            True: "it takes requests from everywhere",
            False: "it takes requests from inside only",
        }
        yield LiveDoor(address=public, address_note=notes[public], listens="443")

    def _cluster(self, asset: Asset) -> Iterator[LiveDoor]:
        data = asset.metadata
        said = data.get("public_endpoint")
        public = said if isinstance(said, bool) else None
        named = data.get("dns_endpoint_external")
        if not isinstance(named, bool):
            note = "whether its DNS address is open was not read"
            yield LiveDoor(address_note=note, listens="443")
        else:
            note = f"its DNS address is {'open to' if named else 'closed for'} the internet"
            yield LiveDoor(address=named, address_note=note, listens="443")
        limited = data.get("master_authorized_networks_enabled")
        ranges = strings(data.get("master_authorized_networks"))
        known = isinstance(limited, bool)
        yield LiveDoor(
            address=public,
            address_note=(
                "whether its control plane has a public address was not read"
                if public is None
                else f"its control plane has {'a' if public else 'no'} public address"
            ),
            walls=[
                LiveWall(
                    name="firewall",
                    what="the list of its control plane",
                    rules=(_allowed(ranges) if limited else [_EVERYBODY]) if known else None,
                )
            ],
            listens="443",
        )

    def _bucket(self, asset: Asset) -> Iterator[LiveDoor]:
        data = asset.metadata
        prevented = str(data.get("public_access_prevention")).lower() == "enforced"
        everyone = bool(data.get("public_access")) and not prevented
        lets = "lets everyone in" if everyone else "lets nobody outside in"
        yield LiveDoor(address=everyone, address_note=f"its policy {lets}", listens="443")

    def _inside(self, _: Asset) -> Iterator[LiveDoor]:
        yield LiveDoor(address=False, address_note=_SWITCHES["private"])


def _is_public(front: Asset) -> bool:
    data = front.metadata
    return data.get("load_balancing_scheme") in _OUTSIDE and not data.get("psc")


def _is_regional(front: Asset) -> bool:
    return front.region != "global"


def _taken(front: Asset) -> str | None:
    """Return the ports that a forwarding rule takes, or ``None`` when it does not say."""
    udp = str(front.metadata.get("ip_protocol")).upper() == "UDP"
    ports = Ports.read(", ".join(str(p) for p in front.metadata.get("ports") or ()) or "0-0")
    if not front.metadata.get("ports"):
        return None
    return ", ".join(f"udp {p}" if udp else p for p in ports.text().split(", "))[:512]


def _is_for(rule: Asset, machine: Asset) -> bool:
    """Whether a firewall rule is on, is about traffic coming in, and is for this machine."""
    data = rule.metadata
    if data.get("disabled") or str(data.get("direction")).upper() != "INGRESS":
        return False
    if accounts := strings(data.get("target_service_accounts")):
        own = {a.lower() for a in strings(machine.metadata.get("service_account_emails"))}
        return bool(own & set(accounts))
    if tags := strings(data.get("target_tags")):
        return bool(set(tags) & set(strings(machine.metadata.get("network_tags"))))
    return True


def _ordered(held: Iterable[Asset]) -> list[LiveNetworkRule]:
    """Return rules in the order that counts: the smallest number, and a deny before an allow."""
    out = []
    for asset in sorted(held, key=_priority):
        for rule in objects(asset.metadata.get("ingress_rules")):
            for entry in objects(rule.get("protocols")):
                protocol = protocol_word(entry.get("protocol"))
                out += [
                    LiveNetworkRule(
                        allow=rule.get("action") == "allow", source=s, ports=p, protocol=protocol
                    )
                    for p in _spans(entry, protocol)
                    for s in strings(rule.get("source_ranges"))
                ]
    return out


def _rows(policy: Asset) -> list[Mapping[str, Any]]:
    return objects(policy.metadata.get("ingress_rules"))


def _policy(policy: Asset, machine: Asset, network: str) -> Iterator[LiveNetworkRule]:
    """Return the rules of a firewall policy that are for a machine, in their order.

    A rule can also pass on to the next list. For what it is about, the rest of this policy says
    nothing.
    """
    passed, unsure = NO_PORT, False
    for rule in sorted(_rows(policy), key=_place):
        meant = _is_meant(rule, machine, network)
        if rule.get("disabled") or meant is False:
            continue
        sources, narrow = _from(rule)
        some = meant is None or narrow or unsure
        found = [
            (protocol_word(e.get("protocol")), p)
            for e in objects(rule.get("protocols"))
            for p in _spans(e, protocol_word(e.get("protocol")))
        ]
        if rule.get("action") == "goto_next":
            about = [
                LiveRule(source=s, kind="address", ports=p, protocol=w)
                for s in sources
                for w, p in found
            ]
            on = from_anyone(about, "v4") | from_anyone(about, "v6")
            passed |= NO_PORT if some else on
            unsure = unsure or (some and bool(on))
            continue
        for word, port in found:
            for protocol, low, high in (Ports.of(word, port) - passed).spans:
                for source in sources:
                    yield LiveNetworkRule(
                        allow=rule.get("action") == "allow",
                        source=source,
                        ports=port_span(low, high, protocol),
                        protocol=protocol,
                        some=some,
                    )


_FEW: Final = frozenset({"srcThreatIntelligences", "srcFqdns", "srcSecureTags"})
"""What a rule can name besides addresses, and what is never half of the internet."""

_MANY: Final = frozenset({"srcRegionCodes", "srcAddressGroups"})
"""The same, but it could be: whole countries, or a list that is not in cloudg's file."""


def _from(rule: Mapping[str, Any]) -> tuple[list[str], bool]:
    """Return whom a policy's rule is about, and whether it is about them only in part."""
    named = set(strings(rule.get("narrowed_by")))
    toward = strings(rule.get("destination_ranges"))
    partly = bool(named - _FEW - _MANY) or bool(toward and "0.0.0.0/0" not in toward)
    ranges = strings(rule.get("source_ranges"))
    if named & _MANY:
        return ["0.0.0.0/0", "::/0"], True
    if ranges or named & _FEW:
        return ranges, partly
    return ["0.0.0.0/0", "::/0"], partly


def _place(rule: Mapping[str, Any]) -> int:
    value = str(rule.get("priority"))
    return int(value) if value.isdecimal() else 2**31


def _is_near(asset: Asset, other: Asset) -> bool:
    """Whether something is in the zone or the region of another."""
    return asset.region == other.region or asset.region.startswith(f"{other.region}-")


def _holders(policy: Asset) -> set[str]:
    """Return the organization and folders that a policy is for: ``folders/12``."""
    said = [str(r.get("target")) for r in objects(policy.metadata.get("relations"))]
    found = ("/".join(s.split("/")[-2:]) for s in said)
    return {f for f in found if f.startswith(("organizations/", "folders/"))}


def _over(asset: Asset, listed: Iterable[tuple[Asset, set[str]]]) -> list[Asset]:
    """Return the policies over a machine: those of the organization, then those of its folders."""
    # The nearest folder comes first in the list of cloudg, and last in the order of Google.
    folders = [f for f in strings(asset.metadata.get("folders")) if f.startswith("folders/")]
    order = [str(asset.metadata.get("organization")), *reversed(folders)]
    found = [(n, p) for p, holders in listed for n, name in enumerate(order) if name in holders]
    return [p for _, p in sorted(found, key=lambda pair: pair[0])]


def _is_meant(rule: Mapping[str, Any], machine: Asset, network: str) -> bool | None:
    """Whether a policy's rule is for a machine; ``None`` when that can't be told."""
    if nets := strings(rule.get("targets")):
        short = network.partition("/projects/")[2] or network
        if not any(n.partition("/projects/")[2] == short or n == network for n in nets):
            return False
    if accounts := strings(rule.get("target_service_accounts")):
        own = {a.lower() for a in strings(machine.metadata.get("service_account_emails"))}
        return bool(own & {a.lower() for a in accounts})
    return None if rule.get("target_secure_tags") else True


def _priority(rule: Asset) -> tuple[int, bool]:
    value = rule.metadata.get("priority")
    return value if isinstance(value, int) else 1000, rule.metadata.get("action") == "allow"


def _spans(entry: Mapping[str, Any], protocol: str) -> Iterator[str]:
    listed = entry.get("ports")
    for port in listed if isinstance(listed, list) and listed else ["all"]:
        low, _, high = text(str(port), 20).partition("-")
        yield "all" if low == "all" else port_span(low, high or None, protocol)


def _allowed(ranges: Iterable[str]) -> list[LiveNetworkRule]:
    return [LiveNetworkRule(allow=True, source=r) for r in ranges]


def _address(public: bool | None) -> str:
    if public is None:
        return "whether it has a public address was not read"
    return _SWITCHES["public" if public else "private"]
