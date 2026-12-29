"""Whether one resource on AWS gets to another, in 20 cases written without a look at the engine.

Who wrote them had a description of the facts and the rules of AWS, and nothing of Stackweight.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Final

import pytest
from support.running import SHOP

from stackweight.security.inside import Inside
from stackweight.security.model import (
    LiveCloud,
    LiveNetworkRule,
    LiveResource,
    LiveRule,
    LiveSubnet,
)
from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports

_FILE: Final = json.loads((SHOP.parent / "reach" / "inside.json").read_text(encoding="utf-8"))
CASES: Final[dict[str, dict[str, Any]]] = {c["case"]: c for c in _FILE}


def _cloud(case: dict[str, Any]) -> LiveCloud:
    firewalls = [
        LiveResource(
            id=name,
            kind="aws/ec2:security-group",
            name=name,
            rules=[
                LiveRule(kind="group" if r["source"].startswith("sg-") else "address", **r)
                for r in rules
            ],
        )
        for name, rules in case["firewalls"].items()
    ]
    machines = [
        LiveResource(**{**r, "kind": f"aws/{r['kind']}", "name": r["id"]})
        for r in case["resources"]
    ]
    subnets = [
        LiveSubnet(
            id=s["id"],
            network=s.get("vpc"),
            cidr=s.get("cidr"),
            **{
                side: None if s.get(side) is None else [LiveNetworkRule(**r) for r in s[side]]
                for side in ("inbound", "outbound")
            },
        )
        for s in case["subnets"]
    ]
    return LiveCloud(
        read_at=datetime(2026, 12, 29, tzinfo=UTC),
        accounts=[],
        resources=[*firewalls, *machines],
        subnets=subnets,
    )


@pytest.mark.parametrize("name", CASES)
def test_a_connection_works_where_the_rules_of_aws_say_so(name: str) -> None:
    case = CASES[name]
    live = _cloud(case)
    found = {r.id: r for r in live.resources}
    sure, maybe = Inside(live).connects(found[case["from"]], found[case["to"]])
    assert ("yes" if sure else "unknown" if maybe else "no") == case["answer"]
    wanted = NO_PORT
    for one in (case["ports"] or "").replace(" ", "").split(","):
        ports, _, protocol = one.partition("/")
        wanted |= EVERY_PORT if one == "all" else Ports.of(protocol, ports) if one else NO_PORT
    assert sure == wanted
