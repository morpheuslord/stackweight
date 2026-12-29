"""What the internet reaches, in cases where the truth is known.

Each case takes what cloudg wrote about the shop and changes what one gate depends on.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from support.platform_prices import catalog
from support.running import SHOP

from stackweight.graph.build import StackGraph, build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import SecurityMap, read_cloudg, security_map
from stackweight.security.gates import Doors
from stackweight.security.model import (
    LiveCloud,
    LiveNetworkRule,
    LiveResource,
    LiveRule,
    LiveSubnet,
    Running,
)

MACHINE = "aws_instance.api[0]"
DATABASE = "aws_db_instance.main"
BALANCER = "aws_lb.public"
SENSITIVE = "Sensitive ports reachable from the internet after rule order and deny rules on {}: {}"


@pytest.fixture(scope="module")
def graph() -> StackGraph:
    return build_graph(parse_stack(SHOP, ParseOptions()), catalog())


class Account:
    """The shop's account, to be changed by hand."""

    def __init__(self) -> None:
        self.map: dict[str, Any] = json.loads((SHOP / "clean/inventory-map.json").read_text())
        self.found: list[dict[str, Any]] = []

    def each(self, kind: str, name: str | None = None) -> Iterable[dict[str, Any]]:
        for row in self.map["assets"]:
            if row["asset_type"] == kind and name in (None, row["name"]):
                yield row

    def set(self, kind: str, name: str | None = None, **values: Any) -> Account:
        for row in self.each(kind, name):
            row["metadata"].update(values)
        return self

    def lets_in(self, firewall: str, port: int, *sources: str) -> Account:
        [group] = self.each("SECURITY_GROUP", firewall)
        group["metadata"]["ingress_rules"] = [
            *group["metadata"]["ingress_rules"],
            {
                "IpProtocol": "tcp",
                "FromPort": port,
                "ToPort": port,
                "IpRanges": [{"CidrIp": s} for s in sources if ":" not in s],
                "Ipv6Ranges": [{"CidrIpv6": s} for s in sources if ":" in s],
            },
        ]
        return self

    def routes(self, keep: Callable[[dict[str, Any]], bool]) -> Account:
        for table in self.each("ROUTE_TABLE"):
            routes = table["metadata"]["routes"]
            table["metadata"]["routes"] = [r for r in routes if keep(r)]
        return self

    def sends(self, **where: str) -> Account:
        """Have the public subnets send these ranges, written with ``_`` for ``.``, to a gateway."""
        for table in self.each("ROUTE_TABLE"):
            routes = table["metadata"]["routes"]
            if any("igw-" in str(r.get("GatewayId")) for r in routes):
                table["metadata"]["routes"] = [
                    *(r for r in routes if r.get("GatewayId") == "local"),
                    *(
                        {
                            "DestinationCidrBlock": to[1:].replace("_", ".").replace("w", "/"),
                            "State": "active",
                            ("NatGatewayId" if by.startswith("nat-") else "GatewayId"): by,
                        }
                        for to, by in where.items()
                    ),
                ]
        return self

    def names_a_list(self, *entries: str, read: bool = True) -> Account:
        """Have the firewall of the machines let a prefix list in on port 22."""
        self.lets_in("shop-api", 22)
        [group] = self.each("SECURITY_GROUP", "shop-api")
        group["metadata"]["ingress_rules"][-1]["PrefixListIds"] = [{"PrefixListId": "pl-0a1b"}]
        if read:
            self.map["assets"].append(
                {
                    **group,
                    "id": "list-1",
                    "arn": "arn:aws:ec2:eu-west-1:123456789012:prefix-list/pl-0a1b",
                    "name": "offices",
                    "asset_type": "PREFIX_LIST",
                    "metadata": {"entries": [{"cidr": e} for e in entries]},
                }
            )
        return self

    def without(self, kind: str, step: str) -> Account:
        """Drop everything of a kind, as when cloudg was not allowed to list it."""
        self.map["assets"] = [a for a in self.map["assets"] if a["asset_type"] != kind]
        for part in self.map["coverage"]:
            for service in part["services"]:
                if service["service"] == step:
                    service["status"] = "FAILED"
        return self

    def denies(self, port: int, *, inward: bool = True) -> Account:
        for acl in self.each("NACL"):
            acl["metadata"]["entries"].append(
                {
                    "RuleNumber": 1,
                    "RuleAction": "deny",
                    "Protocol": "6",
                    "Egress": not inward,
                    "CidrBlock": "0.0.0.0/0",
                    "PortRange": {"From": port, "To": port if inward else 65535},
                }
            )
        return self

    def claims(self, kind: str, name: str, service: str) -> Account:
        """Have cloudg say that a port of a resource is reachable, and mark the resource."""
        for row in self.each(kind, name):
            row["is_internet_exposed"] = True
            self.found.append(
                {
                    "id": f"claim-{len(self.found)}",
                    "resource_id": row["id"],
                    "source_finding_id": "CLOUDG-NET-002",
                    "severity": "HIGH",
                    "title": SENSITIVE.format(name, service),
                }
            )
        return self

    def mapped(self, folder: Path, graph: StackGraph) -> SecurityMap:
        (folder / "inventory-map.json").write_text(json.dumps(self.map), encoding="utf-8")
        (folder / "paths-findings.json").write_text(json.dumps({"findings": self.found}))
        return security_map(graph, read_cloudg(folder))


def ssh(*sources: str) -> Account:
    return Account().lets_in("shop-api", 22, *(sources or ("0.0.0.0/0",)))


def public(account: Account) -> Account:
    return account.set("EC2", "shop-api", public_ip="198.51.100.7")


def database(*, flag: bool, rule: bool) -> Account:
    account = Account().set("RDS_INSTANCE", publicly_accessible=flag)
    return account.lets_in("shop-db", 5432, "0.0.0.0/0") if rule else account


def balancer(**values: Any) -> Account:
    return Account().set("LOAD_BALANCER", **values)


CASES: dict[str, tuple[Account, str, str, str | None, str]] = {
    "as the code says": (Account(), BALANCER, "yes", "443", "it listens on 443"),
    "an open firewall and no public address": (
        ssh().set("EC2", "shop-api", public_ip=None),
        *(MACHINE, "no", None, "it has no public address"),
    ),
    "an open firewall and a public address": (
        public(ssh()),
        *(MACHINE, "yes", "22", "its firewall (shop-api) lets anyone in on 22"),
    ),
    "no route to the internet": (
        public(ssh()).routes(lambda r: "igw-" not in str(r.get("GatewayId"))),
        *(MACHINE, "no", None, "its subnet has no route to the internet"),
    ),
    "a route for each half of the internet, before the one to the NAT gateway": (
        public(ssh()).sends(_0_0_0_0w0="nat-1", _0_0_0_0w1="igw-1", _128_0_0_0w1="igw-1"),
        *(MACHINE, "yes", "22", "lets anyone in on 22"),
    ),
    "both halves of the internet go to the NAT gateway": (
        public(ssh()).sends(_0_0_0_0w0="igw-1", _0_0_0_0w1="nat-1", _128_0_0_0w1="nat-1"),
        *(MACHINE, "no", None, "its subnet has no route to the internet"),
    ),
    "a list of addresses that is the whole internet": (
        public(Account()).names_a_list("0.0.0.0/1", "128.0.0.0/1"),
        *(MACHINE, "yes", "22", "lets anyone in on 22"),
    ),
    "a list of offices": (
        public(Account()).names_a_list("203.0.113.0/24"),
        *(MACHINE, "no", None, "lets nobody in from the internet"),
    ),
    "a list of addresses that was not read": (
        public(Account()).names_a_list(read=False),
        *(MACHINE, "unknown", None, "lets a list of addresses in on 22, and who is on that list"),
    ),
    "a public database behind a closed firewall": (
        database(flag=True, rule=False),
        *(DATABASE, "no", None, "its firewall (shop-db) lets nobody in from the internet"),
    ),
    "a private database behind an open firewall": (
        database(flag=False, rule=True),
        *(DATABASE, "no", None, "it has no public address"),
    ),
    "a public database behind an open firewall": (
        database(flag=True, rule=True),
        *(DATABASE, "yes", "5432", "lets anyone in on 5432"),
    ),
    "the internet written as two halves": (
        public(ssh("0.0.0.0/1", "128.0.0.0/1")),
        *(MACHINE, "yes", "22", "lets anyone in on 22"),
    ),
    "one office is not the internet": (
        public(ssh("203.0.113.0/24")),
        *(MACHINE, "no", None, "lets nobody in from the internet"),
    ),
    "a load balancer that does not listen on the open port": (
        balancer(scheme="internet-facing", listeners=[{"port": 8443, "protocol": "HTTPS"}]),
        *(BALANCER, "no", None, "it does not listen on 443, which its firewall lets in"),
    ),
    "a load balancer that listens on nothing": (
        balancer(scheme="internet-facing", listeners=[]),
        *(BALANCER, "no", None, "it listens on no port"),
    ),
    "a load balancer whose listeners were not read": (
        balancer(scheme="internet-facing", listeners=None),
        *(BALANCER, "yes", "443", "which ports it listens on was not read"),
    ),
    "a load balancer for the inside": (
        balancer(scheme="internal"),
        *(BALANCER, "no", None, "it has no public address"),
    ),
    "firewalls that could not be read": (
        public(Account()).without("SECURITY_GROUP", "security_groups"),
        *(MACHINE, "unknown", None, "was not read"),
    ),
    "a firewall that could not be read before a database without an address": (
        Account().without("SECURITY_GROUP", "security_groups"),
        *(DATABASE, "no", None, "it has no public address"),
    ),
    "routes that could not be read": (
        public(ssh()).without("ROUTE_TABLE", "route_tables"),
        *(MACHINE, "unknown", None, "the routes of its subnet were not read"),
    ),
    "network rules that could not be read": (
        public(ssh()).without("NACL", "nacls"),
        *(MACHINE, "unknown", None, "the network rules of its subnet were not read"),
    ),
    "network rules that deny the port": (
        database(flag=True, rule=True).denies(5432),
        *(DATABASE, "no", None, "the network rules of its subnet stop 5432"),
    ),
    "network rules that let no reply out": (
        public(ssh()).denies(0, inward=False),
        *(MACHINE, "no", None, "let no reply out"),
    ),
    "network rules that may drop replies": (
        public(ssh()).denies(50000, inward=False),
        *(MACHINE, "unknown", None, "may drop some replies"),
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_the_answer_is_the_truth(case: str, tmp_path: Path, graph: StackGraph) -> None:
    account, address, internet, ports, because = CASES[case]
    row = of(account.mapped(tmp_path, graph), address)
    assert (row.internet, row.ports) == (internet, ports)
    assert because in (row.because or "")


def of(found: SecurityMap, address: str) -> Running:
    row = found.of(address)
    assert row is not None
    return row


def test_a_closed_answer_names_the_gate(tmp_path: Path, graph: StackGraph) -> None:
    row = of(
        CASES["a public database behind a closed firewall"][0].mapped(tmp_path, graph), DATABASE
    )
    assert {g.name: g.state for g in row.gates} == {
        "address": "open",
        "route": "open",
        "network": "open",
        "firewall": "closed",
    }


def test_a_machine_behind_the_load_balancer_says_so(tmp_path: Path, graph: StackGraph) -> None:
    row = of(Account().mapped(tmp_path, graph), MACHINE)
    assert (row.internet, row.through) == ("no", [BALANCER])
    inside = balancer(scheme="internal").mapped(tmp_path, graph)
    assert of(inside, MACHINE).through == []


# -- what cloudg claims ----------------------------------------------------------------------------


def test_a_claim_that_the_facts_bear_out_holds(tmp_path: Path, graph: StackGraph) -> None:
    found = public(ssh()).claims("EC2", "shop-api", "SSH (22)").mapped(tmp_path, graph)
    assert {f.verdict for f in found.findings} == {"holds"}
    assert found.counts.refuted == 0
    assert found.counts.findings == {"high": 2}
    assert of(found, MACHINE).disputed is None


def test_a_claim_against_the_facts_is_listed_with_the_reason_and_not_counted(
    tmp_path: Path, graph: StackGraph
) -> None:
    account = ssh().set("EC2", "shop-api", public_ip=None).claims("EC2", "shop-api", "SSH (22)")
    found = account.mapped(tmp_path, graph)
    assert {(f.verdict, f.why) for f in found.findings} == {("refuted", "it has no public address")}
    assert (found.counts.refuted, found.counts.findings) == (2, {})
    row = of(found, MACHINE)
    assert row.findings == {}
    assert row.disputed == "cloudg says that the internet reaches it"


def test_a_claim_about_another_port_does_not_hold(tmp_path: Path, graph: StackGraph) -> None:
    account = Account().claims("LOAD_BALANCER", "shop-public", "SSH (22)")
    [claim] = account.mapped(tmp_path, graph).findings
    assert (claim.verdict, claim.why) == ("refuted", "only 443 gets through")


def test_a_claim_that_nothing_settles_stays_open(tmp_path: Path, graph: StackGraph) -> None:
    account = public(ssh()).without("ROUTE_TABLE", "route_tables")
    found = account.claims("EC2", "shop-api", "SSH (22)").mapped(tmp_path, graph)
    assert {f.verdict for f in found.findings} == {"unsettled"}
    assert found.counts.findings == {"high": 2}


# -- every combination of gates --------------------------------------------------------------------

STATES = ("open", "unknown", "closed")
ANYONE = "0.0.0.0/0"


def one_machine(address: str, route: str, network: str, firewall: str) -> LiveCloud:
    """Return a database whose four gates are as told."""
    three: dict[str, Any] = {"open": True, "unknown": None, "closed": False}
    outside: dict[str, Any] = {"open": ["v4"], "unknown": None, "closed": []}
    allow = LiveNetworkRule(allow=True, source=ANYONE, ports="all", protocol="all")
    rules: dict[str, Any] = {"open": [allow], "unknown": None, "closed": []}
    behind = [LiveRule(source=ANYONE, kind="address", ports="22", protocol="tcp")]
    group = LiveResource(
        id="sg-1", kind="aws/ec2:security-group", name="web", rules=behind * (firewall == "open")
    )
    machine = LiveResource(
        id="i-1",
        kind="aws/rds:db",
        name="web",
        public_address=three[address],
        groups=["sg-1"],
        subnets=["subnet-1"],
    )
    subnet = LiveSubnet(
        id="subnet-1", outside=outside[route], inbound=rules[network], outbound=[allow]
    )
    return LiveCloud(
        tool="cloudg",
        read_at=datetime(2026, 12, 29, tzinfo=UTC),
        accounts=[],
        resources=[machine] if firewall == "unknown" else [group, machine],
        subnets=[subnet],
    )


@pytest.mark.parametrize("gates", list(itertools.product(STATES, repeat=4)))
def test_one_closed_gate_closes_and_one_unread_gate_never_does(gates: tuple[str, ...]) -> None:
    cloud = one_machine(*gates)
    found = Doors(cloud).verdict(cloud.resources[-1])
    assert found is not None
    wanted = "no" if "closed" in gates else "unknown" if "unknown" in gates else "yes"
    assert found.internet == wanted
    assert tuple(g.state for g in found.gates) == gates
    assert (found.ports.text() == "22") is (wanted == "yes")


@pytest.mark.parametrize(("outside", "internet"), [(["v6"], "unknown"), (["v4"], "no")])
def test_a_machine_can_be_reached_by_ipv6_alone(outside: Any, internet: str) -> None:
    allow = LiveNetworkRule(allow=True, source="::/0", ports="all", protocol="all")
    rules = [LiveRule(source="::/0", kind="address", ports="22", protocol="tcp")]
    group, machine = one_machine("closed", "open", "open", "open").resources
    subnet = LiveSubnet(id="subnet-1", outside=outside, inbound=[allow], outbound=[allow])
    machine = machine.model_copy(update={"kind": "aws/ec2:instance"})
    cloud = one_machine("closed", "open", "open", "open").model_copy(
        update={
            "resources": [group.model_copy(update={"rules": rules}), machine],
            "subnets": [subnet],
        }
    )
    found = Doors(cloud).verdict(machine)
    assert found is not None
    assert found.internet == internet
