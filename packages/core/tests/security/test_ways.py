"""An attacker's way, step by step: one step that is closed closes the whole way.

A machine at the edge, one behind it, and a database, each in a subnet and behind a firewall of its
own. Each case changes one thing and says what is true then.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from support.running import asset, write

from stackweight.security import read_cloudg
from stackweight.security.claims import Claims
from stackweight.security.gates import Doors
from stackweight.security.inside import Inside
from stackweight.security.model import (
    LiveCloud,
    LiveNetworkRule,
    LivePath,
    LiveResource,
    LiveRule,
    LiveStep,
    LiveSubnet,
)

ANYONE: Final = "0.0.0.0/0"
EVERYTHING: Final = [LiveNetworkRule(allow=True, source=ANYONE)]

type Cloud = dict[str, dict[str, Any]]
type Change = Callable[[Cloud], object]


def lets_in(source: str, ports: str) -> LiveRule:
    return LiveRule(
        source=source,
        kind="group" if source.startswith("sg-") else "address",
        ports=ports,
        protocol="tcp",
    )


def cloud(change: Change) -> LiveCloud:
    """Return the three machines, with one thing changed."""
    kinds = {"web": "aws/ec2:instance", "app": "aws/ec2:instance", "db": "aws/rds:db"}
    parts: Cloud = {}
    for n, (name, kind) in enumerate(kinds.items()):
        parts[name] = {
            "id": name,
            "kind": kind,
            "name": name,
            "public_address": name == "web",
            "subnets": [f"net-{name}"],
            "groups": [f"sg-{name}"],
        }
        parts[f"net-{name}"] = {
            "id": f"net-{name}",
            "network": "vpc-1",
            "cidr": f"10.0.{n}.0/24",
            "outside": ["v4"] if name == "web" else [],
            "inbound": EVERYTHING,
            "outbound": EVERYTHING,
        }
        parts[f"sg-{name}"] = {"id": f"sg-{name}", "kind": "aws/ec2:security-group"}
        parts[f"sg-{name}"]["name"] = f"sg-{name}"
    parts["sg-web"]["rules"] = [lets_in(ANYONE, "443")]
    parts["sg-app"]["rules"] = [lets_in("sg-web", "8080")]
    parts["sg-db"]["rules"] = [lets_in("sg-app", "5432")]
    parts["role"] = {"id": "role", "kind": "aws/iam:role", "name": "role"}
    change(parts)
    return LiveCloud(
        read_at=datetime(2026, 12, 28, tzinfo=UTC),
        accounts=[],
        resources=[LiveResource(**p) for n, p in parts.items() if not n.startswith("net-")],
        subnets=[LiveSubnet(**p) for n, p in parts.items() if n.startswith("net-")],
        findings=[],
        paths=[],
    )


def judged(change: Change, way: str, unsure: str = "") -> tuple[str, str | None]:
    """Return the verdict on a way such as ``internet sg-web web``."""
    live = cloud(change)
    steps = [LiveStep(id=s, name=s, sure=s != unsure) for s in way.split()]
    live = live.model_copy(
        update={"paths": [LivePath(id="one", score=5, target="data_store", steps=steps)]}
    )
    doors = Doors(live)
    seen = {r.id: d for r in live.resources if (d := doors.verdict(r)) is not None}
    return Claims(live, seen, {}).paths["one"]


def nothing(_parts: Cloud) -> None:
    pass


def rules(firewall: str, *allowed: LiveRule) -> Change:
    return lambda parts: parts[firewall].update(rules=list(allowed))


def listed(subnet: str, side: str, *ordered: LiveNetworkRule) -> Change:
    return lambda parts: parts[subnet].update({side: list(ordered)})


def no(source: str, ports: str = "all") -> LiveNetworkRule:
    return LiveNetworkRule(allow=False, source=source, ports=ports)


FAR = "internet sg-web web sg-app app sg-db db"
NEAR = "internet sg-web web sg-app app"
SKIPS = "internet sg-web web sg-db db"
UNNAMED = "internet sg-web sg-app app"

CASES: Final[dict[str, tuple[Change, str, str]]] = {
    "every step is open": (nothing, FAR, "holds"),
    "the edge has no address": (lambda p: p["web"].update(public_address=False), FAR, "refuted"),
    "nobody lets the edge in at the database": (nothing, SKIPS, "refuted"),
    "the firewall names nobody": (rules("sg-app"), NEAR, "refuted"),
    "the firewall names the addresses": (
        rules("sg-app", lets_in("10.0.0.0/16", "22")),
        NEAR,
        "holds",
    ),
    "the firewall names other addresses": (
        rules("sg-app", lets_in("10.0.9.0/24", "22")),
        NEAR,
        "refuted",
    ),
    "the firewall names one address of the subnet": (
        rules("sg-app", lets_in("10.0.0.7/32", "22")),
        NEAR,
        "unsettled",
    ),
    "the firewall names a list nobody read": (
        rules("sg-app", lets_in("pl-1", "22")),
        NEAR,
        "unsettled",
    ),
    "one more firewall that was not read": (
        lambda p: (p["sg-app"].update(rules=[]), p["app"].update(groups=["sg-app", "sg-x"])),
        NEAR,
        "unsettled",
    ),
    "a public address may be the edge's own": (
        rules("sg-app", lets_in("34.240.1.1/32", "22")),
        NEAR,
        "unsettled",
    ),
    "the subnet lets nothing in from the edge": (
        listed("net-app", "inbound", no("10.0.0.0/24"), *EVERYTHING),
        NEAR,
        "refuted",
    ),
    "the subnet stops another port": (
        listed("net-app", "inbound", no("10.0.0.0/24", "22"), *EVERYTHING),
        NEAR,
        "holds",
    ),
    "the subnet stops the port that the firewall lets in": (
        listed("net-app", "inbound", no("10.0.0.0/24", "8000-9000"), *EVERYTHING),
        NEAR,
        "refuted",
    ),
    "the subnet stops half of the edge": (
        listed("net-app", "inbound", no("10.0.0.0/25"), *EVERYTHING),
        NEAR,
        "unsettled",
    ),
    "the edge may send nothing there": (
        listed("net-web", "outbound", no("10.0.1.0/24"), *EVERYTHING),
        NEAR,
        "refuted",
    ),
    "no reply gets back": (
        listed("net-app", "outbound", no("10.0.0.0/24"), *EVERYTHING),
        NEAR,
        "refuted",
    ),
    "the rules of the subnet were not read": (
        lambda p: p["net-app"].update(inbound=None),
        NEAR,
        "unsettled",
    ),
    "both are in one subnet, whose rules do not count": (
        lambda p: (
            p["app"].update(subnets=["net-web"]),
            p["net-web"].update(outbound=[no("10.0.0.0/16"), *EVERYTHING]),
        ),
        NEAR,
        "holds",
    ),
    "two networks, and nobody says whether they are joined": (
        lambda p: p["net-app"].update(network="vpc-2"),
        NEAR,
        "unsettled",
    ),
    "the way goes over a machine it does not name": (nothing, UNNAMED, "holds"),
    "the machine it does not name is closed": (
        lambda p: p["web"].update(public_address=False),
        UNNAMED,
        "refuted",
    ),
    "nothing runs behind the first firewall": (
        lambda p: p["web"].update(groups=["sg-db"]),
        UNNAMED,
        "refuted",
    ),
    "a machine between two others is not named": (
        nothing,
        "internet sg-web web sg-app sg-db db",
        "unsettled",
    ),
    "a role has no firewall": (nothing, "internet sg-web web role", "holds"),
    "a role leads to another machine": (nothing, "internet sg-web web role db", "holds"),
}


@pytest.mark.parametrize("name", CASES)
def test_a_way_is_as_open_as_its_worst_step(name: str) -> None:
    change, way, truth = CASES[name]
    assert judged(change, way)[0] == truth


def test_the_reason_names_the_step() -> None:
    assert judged(nothing, SKIPS) == ("refuted", "nothing lets web connect to db")

    def closed(parts: Cloud) -> None:
        parts["web"].update(public_address=False)

    assert judged(closed, UNNAMED)[1] == "the internet reaches nothing behind sg-web"
    assert judged(closed, FAR)[1] == "the way in over web is closed: it has no public address"


def test_a_right_with_a_condition_leaves_the_way_open_to_doubt() -> None:
    assert judged(nothing, "internet sg-web web role", unsure="role") == (
        "unsettled",
        "the step to role is under a condition nobody checked",
    )
    assert judged(rules("sg-app"), NEAR, unsure="web")[0] == "refuted"


def test_the_ports_are_those_that_every_rule_lets_through() -> None:
    live = cloud(rules("sg-app", lets_in("sg-web", "80-90"), lets_in("sg-db", "22")))
    by_id = {r.id: r for r in live.resources}
    sure, maybe = Inside(live).connects(by_id["web"], by_id["app"])
    assert (sure.text(), maybe.text()) == ("80-90", "")


@pytest.mark.parametrize(
    ("edge", "sure"),
    [
        ({"confidence": "definite"}, True),
        ({"confidence": "conditional"}, False),
        ({"confidence": "definite", "source": "user:kim", "target": "role:ops"}, False),
    ],
)
def test_cloudg_says_which_rights_have_a_condition(
    edge: dict[str, str], sure: bool, tmp_path: Path
) -> None:
    """A boundary that may take the right away is only in the graph of the identities."""
    denied = {**edge, "kind": "CAN_ASSUME", "possibly_denied": True} if "source" in edge else {}
    way = {
        "id": "one",
        "nodes": ["user:kim", "role:ops"],
        "edges": [{"label": "CAN_ASSUME", **edge}],
        "score": 5,
    }
    bucket = asset("aws", "arn:aws:s3:::media", "media")
    folder = write(
        tmp_path,
        [bucket],
        attack_paths={"paths": [way]},
        identity_graph={"nodes": [], "edges": [denied]},
    )
    [path] = read_cloudg(folder).paths
    assert [s.sure for s in path.steps] == [True, sure]
