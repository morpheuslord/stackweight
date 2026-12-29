"""What the security map takes from one resource of cloudg's list, and from what is around it."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Self

from stackweight.security.kinds import kind_of
from stackweight.security.model import LiveFilter, LiveRule

__all__ = [
    "Around",
    "Asset",
    "labels",
    "objects",
    "policies",
    "port_span",
    "protocol_word",
    "rules",
    "settings",
    "strings",
    "text",
]

_STACK: Final = "aws:cloudformation:stack-name"
_LOGICAL: Final = "aws:cloudformation:logical-id"
_HOLDER_TAGS: Final[Mapping[str, str]] = {
    "aws:autoscaling:groupName": "the auto scaling group",
    "aws:ec2:fleet-id": "a fleet",
    "eks:cluster-name": "the Kubernetes cluster",
    "aws:eks:cluster-name": "the Kubernetes cluster",
    "elbv2.k8s.aws/cluster": "the Kubernetes cluster",
    "aks-managed-cluster-name": "the Kubernetes cluster",
    "goog-gke-node": "the Kubernetes cluster",
    "elasticbeanstalk:environment-name": "the Elastic Beanstalk environment",
}
_HOLDING: Final = frozenset(
    {
        *("autoscaling:autoScalingGroup", "eks:cluster", "eks:nodegroup", "ecs:cluster"),
        *("ecs:service", "elasticbeanstalk:environment", "elasticmapreduce:cluster"),
        *(
            "microsoft.compute/virtualmachinescalesets",
            "microsoft.containerservice/managedclusters",
        ),
        *("compute.googleapis.com/InstanceGroupManager",),
        *("compute.googleapis.com/RegionInstanceGroupManager", "container.googleapis.com/NodePool"),
    }
)
"""What starts and stops other resources by itself."""

_ONLY_INSIDE: Final = frozenset(
    {
        *("elasticache:cluster", "elasticache:replicationgroup", "memorydb:cluster"),
        "elasticfilesystem:file-system",
    }
)
"""What AWS never gives a public address."""

_PROTOCOLS: Final = {"-1": "all", "*": "all", "6": "tcp", "17": "udp", "1": "icmp"}
_PORTLESS: Final = frozenset({"all", "icmp", "icmpv6", "58", "esp", "ah"})
_EVERY_PORT: Final = frozenset({"0-65535", "1-65535", "*", ""})


def text(value: object, limit: int) -> str:
    """Return a string of a file, cut to a length; anything else is empty."""
    return value[:limit].strip() if isinstance(value, str) else ""


def _listed(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def objects(value: object) -> list[Mapping[str, Any]]:
    """Return the objects of a list; anything else has none."""
    return [v for v in _listed(value) if isinstance(v, Mapping)]


def strings(value: object) -> list[str]:
    """Return the words of a list; anything else has none."""
    return [v for v in _listed(value) if isinstance(v, str) and v]


@dataclass(frozen=True, slots=True)
class Asset:
    """A resource as cloudg lists it.

    Attributes:
        key: The id that the edges of the same file use; another one in every run.
        id: The ARN, Azure resource id or Google Cloud name.
        kind: The key of its kind in ``kinds.yaml``, or one that the list does not have.
    """

    key: str
    id: str
    kind: str
    name: str
    provider: str
    region: str
    account: str | None
    tags: Mapping[str, str]
    metadata: Mapping[str, Any]
    exposed: bool
    read_at: datetime | None

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> Self | None:
        """Return the resource of a row, or ``None`` when it names none."""
        key = text(row.get("id"), 200)
        identifier = text(row.get("arn"), 2048) or key
        if not key:
            return None
        raw, tags = row.get("metadata"), row.get("tags")
        metadata = raw if isinstance(raw, Mapping) else {}
        provider = text(row.get("provider"), 20).lower()
        return cls(
            key=key,
            id=identifier,
            kind=kind_of(provider, identifier, metadata),
            name=text(row.get("name"), 512) or identifier[-512:],
            provider=provider,
            region=text(row.get("region"), 100) or "global",
            account=text(row.get("account_id"), 200) or None,
            tags={
                str(k): v
                for k, v in (tags if isinstance(tags, Mapping) else {}).items()
                if isinstance(v, str)
            },
            metadata=metadata,
            exposed=row.get("is_internet_exposed") is True,
            read_at=_time(row.get("collected_at")),
        )

    @property
    def native(self) -> str:
        """The kind without its provider: ``ec2:instance``."""
        return self.kind.partition("/")[2]


def _time(value: object) -> datetime | None:
    try:
        found = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    # cloudg writes UTC without saying so.
    return found if found is None or found.tzinfo else found.replace(tzinfo=UTC)


def labels(asset: Asset) -> dict[str, str]:
    """Return the tags that tell which resource of the code it is."""
    wanted = {"Name": "name", _STACK: "stack", _LOGICAL: "logical_id"}
    return {v: asset.tags[k][:512] for k, v in wanted.items() if asset.tags.get(k)}


def settings(asset: Asset, names: Iterable[str]) -> dict[str, bool | int | float | str | None]:
    """Return the settings with these names that have a plain value."""
    out: dict[str, bool | int | float | str | None] = {}
    for name in names:
        value = asset.metadata.get(name)
        if isinstance(value, str):
            out[name] = value[:512]
        elif isinstance(value, bool | int | float):
            out[name] = value
    return out


def policies(asset: Asset) -> list[str] | None:
    """Return the names of a role's policies: its own, and those attached to it."""
    if asset.native != "iam:role":
        return None
    out = strings(asset.metadata.get("inline_policies"))
    for item in _listed(asset.metadata.get("attached_policies")):
        name = item.get("PolicyName") or item.get("arn") if isinstance(item, Mapping) else item
        if isinstance(name, str):
            out.append(name.rpartition("/")[2])
    return sorted({n[:512] for n in out})


# -- firewalls ----------------------------------------------------------------------------------


def protocol_word(value: object) -> str:
    """Return a protocol by its name: ``all`` for ``-1`` and ``*``, ``tcp`` for ``6``."""
    word = str(value if value is not None else "all").strip().lower()
    return _PROTOCOLS.get(word, word)[:20]


def _ports(value: str, protocol: str) -> str:
    return "all" if protocol in _PORTLESS or value in _EVERY_PORT else value[:512]


def port_span(low: object, high: object, protocol: str) -> str:
    """Return the first and last port of a rule as ``80-90``; ``all`` when it names none."""
    if low is None or protocol in _PORTLESS:
        return "all"
    return _ports(str(low) if high in (None, low) else f"{low}-{high}", protocol)


def rules(asset: Asset, around: Around) -> list[LiveRule] | None:
    """Return what a firewall lets in; ``None`` for a resource that is none."""
    found: Iterator[LiveRule]
    if asset.native == "ec2:security-group":
        found = _aws_rules(asset, around)
    elif asset.native == "microsoft.network/networksecuritygroups":
        found = _azure_rules(asset)
    elif asset.native == "compute.googleapis.com/Firewall":
        found = _google_rules(asset)
    else:
        return None
    return list(dict.fromkeys(found))


def _aws_rules(asset: Asset, around: Around) -> Iterator[LiveRule]:
    for rule in objects(asset.metadata.get("ingress_rules")):
        protocol = protocol_word(rule.get("IpProtocol"))
        ports = port_span(rule.get("FromPort"), rule.get("ToPort"), protocol)
        sources = [
            *((r.get("CidrIp"), "address") for r in objects(rule.get("IpRanges"))),
            *((r.get("CidrIpv6"), "address") for r in objects(rule.get("Ipv6Ranges"))),
            *((r.get("PrefixListId"), "service") for r in objects(rule.get("PrefixListIds"))),
            *(
                (around.group_id(str(r.get("GroupId"))), "group")
                for r in objects(rule.get("UserIdGroupPairs"))
            ),
        ]
        for source, kind in sources:
            if isinstance(source, str) and source:
                yield LiveRule.model_validate(
                    {
                        "source": source[:2048],
                        "kind": kind,
                        "ports": ports,
                        "protocol": protocol,
                        "ranges": around.lists.get(source) if kind == "service" else None,
                    }
                )


def _azure_rules(asset: Asset) -> Iterator[LiveRule]:
    for rule in objects(asset.metadata.get("ingress_rules")):
        if rule.get("default") or str(rule.get("access")).lower() != "allow":
            continue
        protocol = protocol_word(rule.get("protocol"))
        groups = strings(rule.get("source_application_security_groups"))
        sources = strings(rule.get("source_address_prefixes"))
        for port in strings(rule.get("destination_port_ranges")) or ["*"]:
            for source in dict.fromkeys([*sources, *groups]):
                kind = "group" if source in groups else _source_kind(source)
                yield LiveRule.model_validate(
                    {
                        "source": source[:2048],
                        "kind": kind,
                        "ports": _ports(port, protocol),
                        "protocol": protocol,
                    }
                )


def _google_rules(asset: Asset) -> Iterator[LiveRule]:
    for rule in objects(asset.metadata.get("ingress_rules")):
        if rule.get("action") != "allow" or rule.get("disabled"):
            continue
        sources = [(s, "address") for s in strings(rule.get("source_ranges"))]
        sources += [(f"tag {t}", "service") for t in strings(rule.get("source_tags"))]
        sources += [(s, "service") for s in strings(rule.get("source_service_accounts"))]
        for entry in objects(rule.get("protocols")):
            protocol = protocol_word(entry.get("protocol"))
            for port in [str(p) for p in _listed(entry.get("ports"))] or ["*"]:
                for source, kind in sources:
                    yield LiveRule.model_validate(
                        {
                            "source": source[:2048],
                            "kind": kind,
                            "ports": _ports(port, protocol),
                            "protocol": protocol,
                        }
                    )


def _source_kind(source: str) -> str:
    return "address" if source == "*" or re.match(r"^[0-9a-fA-F:.]+(/\d+)?$", source) else "service"


# -- what is around a resource -------------------------------------------------------------------


@dataclass(slots=True)
class Around:
    """The resources by what others call them, and what is connected to what."""

    by_id: dict[str, Asset] = field(default_factory=dict)
    groups_by_short: dict[str, str] = field(default_factory=dict)
    near: dict[str, dict[str, None]] = field(default_factory=dict)
    held: dict[str, str] = field(default_factory=dict)
    firewalls: dict[str, list[str]] = field(default_factory=dict)
    own_networks: frozenset[str] = frozenset()
    cards: dict[str, list[str]] = field(default_factory=dict)
    """The short ids of the network cards of each resource, on AWS."""

    filters: dict[str, Asset] = field(default_factory=dict)
    """The web firewall in front of each resource, on AWS."""

    lists: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """The address ranges of each prefix list, those of AWS itself as well."""

    @classmethod
    def of(
        cls,
        assets: Iterable[Asset],
        links: Iterable[tuple[Asset, Asset, str]],
        lists: Mapping[str, tuple[str, ...]] | None = None,
    ) -> Self:
        """Index ``assets`` and what connects them. ``lists`` are more prefix lists."""
        out = cls(by_id={a.id: a for a in assets}, lists=dict(lists or {}))
        for asset in out.by_id.values():
            if asset.native == "ec2:security-group":
                out.groups_by_short[asset.id.rpartition("/")[2]] = asset.id
            entries = asset.metadata.get("entries")
            if asset.native == "ec2:prefix-list" and isinstance(entries, list):
                ranges = (text(e.get("cidr"), 100) for e in objects(entries))
                out.lists[asset.id.rpartition("/")[2]] = tuple(r for r in ranges if r)
        out.own_networks = frozenset(
            str(a.metadata.get("vpc_id"))
            for a in out.by_id.values()
            if a.native == "ec2:vpc" and a.metadata.get("is_default") is True
        )
        out.cards = _cards_of(out.by_id.values())
        for source, target, kind in links:
            out.near.setdefault(source.id, {})[target.id] = None
            out.near.setdefault(target.id, {})[source.id] = None
            if kind == "MANAGES" and source.native in _HOLDING:
                out.held.setdefault(target.id, source.name)
            if kind == "PROTECTS" and "/webacl/" in source.id:
                out.filters.setdefault(target.id, source)
            if kind == "ATTACHED_TO" and _is_firewall(target):
                out.firewalls.setdefault(source.id, []).append(target.id)
        return out

    def group_id(self, short: str) -> str:
        """Return the whole id of a security group, or the short one when it was not read."""
        return self.groups_by_short.get(short, short)

    def links(self, asset: Asset) -> list[str]:
        """Return what a resource is connected to."""
        return sorted(self.near.get(asset.id, ()))

    def groups(self, asset: Asset) -> list[str] | None:
        """Return the firewalls in front of a resource; on Azure through its network interfaces.

        ``None`` when cloudg does not say which there are.
        """
        if _is_firewall(asset):
            return []
        said = asset.provider != "aws" or "security_groups" in asset.metadata
        named = strings(asset.metadata.get("security_groups"))
        network = asset.metadata.get("vpc_config")
        if isinstance(network, Mapping):
            named += strings(network.get("SecurityGroupIds"))
            said = True
        out = [self.group_id(n) for n in named]
        out += self.firewalls.get(asset.id, [])
        for card in self._cards(asset):
            out += self.firewalls.get(card.id, [])
            for subnet in strings(card.metadata.get("subnet_ids")):
                out += self.firewalls.get(subnet, [])
        return list(dict.fromkeys(out)) if out or said else None

    def _cards(self, asset: Asset) -> list[Asset]:
        if asset.provider != "azure":
            return []
        near = (self.by_id[i] for i in self.near.get(asset.id, ()))
        return [a for a in near if a.native == "microsoft.network/networkinterfaces"]

    def public_address(self, asset: Asset) -> bool | None:
        """Return whether a resource has a public address, when cloudg says."""
        data = asset.metadata
        if asset.native in _ONLY_INSIDE:
            return False
        if asset.native == "ec2:instance":
            return bool(data["public_ip"]) if "public_ip" in data else None
        if asset.native == "rds:cluster":
            return self._of_members(data)
        if asset.native == "elasticloadbalancing:loadbalancer":
            scheme = data.get("scheme")
            return None if not isinstance(scheme, str) else scheme == "internet-facing"
        if asset.native == "microsoft.compute/virtualmachines":
            cards = self._cards(asset)
            return any(_listed(c.metadata.get("public_ip_ids")) for c in cards) if cards else None
        for name in ("publicly_accessible", "assign_public_ip", "public_ip_enabled"):
            if isinstance(data.get(name), bool):
                return bool(data[name])
        if isinstance(data.get("public_ips"), list):
            return bool(data["public_ips"])
        access = data.get("public_network_access")
        return access.lower() != "disabled" if isinstance(access, str) else None

    def sixth_address(self, asset: Asset) -> bool | None:
        """Return whether a machine has an IPv6 address, when cloudg says."""
        listed = asset.metadata.get("ipv6_addresses")
        return bool(listed) if isinstance(listed, list) else None

    def filter(self, asset: Asset) -> LiveFilter | None:
        """Return the web firewall in front of a resource."""
        own = self.filters.get(asset.id)
        if own is None:
            return None
        said = own.metadata.get("default_action")
        return LiveFilter(name=own.name, blocks=str(said).lower() != "allow" if said else None)

    def _of_members(self, cluster: Mapping[str, Any]) -> bool | None:
        """Return whether a machine of a database cluster has a public address."""
        names = set(strings(cluster.get("members")))
        said = [
            a.metadata.get("publicly_accessible")
            for a in self.by_id.values()
            if a.native == "rds:db" and a.name in names
        ]
        if True in said:
            return True
        return False if names and len(said) == len(names) and None not in said else None

    def holder(self, asset: Asset) -> str | None:
        """Return what looks after a resource by itself, so that no person has to."""
        for tag, what in _HOLDER_TAGS.items():
            if tag in asset.tags:
                name = asset.tags[tag]
                return f"{what} {name}"[:512] if name and name != "true" else what
        if any(t.startswith("kubernetes.io/cluster/") for t in asset.tags):
            return "the Kubernetes cluster"
        if asset.id in self.held:
            return self.held[asset.id][:512]
        return "the provider" if self._from_provider(asset) else self._part_of(asset)

    def _from_provider(self, asset: Asset) -> bool:
        """Whether the provider made it: a default network, a role of a service."""
        data = asset.metadata
        network = str(data.get("vpc_id"))
        if network in self.own_networks and asset.native in (
            *("ec2:vpc", "ec2:subnet", "ec2:route-table", "ec2:security-group"),
            "ec2:network-acl",
        ):
            return True
        if asset.native == "ec2:internet-gateway":
            homes = {str(a.get("VpcId")) for a in objects(data.get("attachments"))}
            return bool(homes & self.own_networks)
        if asset.native == "ec2:route-table":
            return any(a.get("Main") is True for a in objects(data.get("associations")))
        by_name = asset.native in ("ec2:security-group", "events:event-bus")
        return (
            (by_name and asset.name == "default")
            or data.get("service_linked") is True
            or asset.id.startswith("arn:aws:iam::aws:")
            or ":role/aws-service-role/" in asset.id
            or data.get("key_manager") == "AWS"
            or data.get("auto_create_subnetworks") is True
        )

    def _part_of(self, asset: Asset) -> str | None:
        """Return the machine that a disk belongs to."""
        if asset.native == "ec2:volume" and asset.metadata.get("attached_instance_ids"):
            return "its instance"
        if asset.native == "microsoft.compute/disks":
            near = (self.by_id[i] for i in self.near.get(asset.id, ()))
            if any(a.native == "microsoft.compute/virtualmachines" for a in near):
                return "its machine"
        return None


def _is_firewall(asset: Asset) -> bool:
    return asset.native in (
        "ec2:security-group",
        "microsoft.network/networksecuritygroups",
        "compute.googleapis.com/Firewall",
    )


def _cards_of(assets: Collection[Asset]) -> dict[str, list[str]]:
    """Return the network cards of each resource, as AWS says or as they are described.

    AWS names the machine of a card. For a load balancer the description has the name, and for a
    database only the firewalls and the subnet tell, when they fit just one.
    """
    out: dict[str, list[str]] = {}
    ends = {a.id.rpartition(":")[2]: a.id for a in assets if a.native in _WITH_CARDS}
    stores = [a for a in assets if a.native == "rds:db"]
    for card in assets:
        if card.native != "ec2:network-interface":
            continue
        data = card.metadata
        said = text(data.get("description"), 500)
        owner = ends.get(f"instance/{data.get('attached_instance_id')}")
        if owner is None and said.startswith("ELB "):
            owner = ends.get(f"loadbalancer/{said[4:]}")
        if owner is None and said == "RDSNetworkInterface":
            behind = set(strings(data.get("security_groups")))
            fit = [s for s in stores if set(strings(s.metadata.get("security_groups"))) == behind]
            owner = fit[0].id if len(fit) == 1 and behind else None
        if owner is not None:
            out.setdefault(owner, []).append(card.id.rpartition("/")[2])
    return out


_WITH_CARDS: Final = frozenset({"ec2:instance", "elasticloadbalancing:loadbalancer"})
