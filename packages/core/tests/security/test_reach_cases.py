"""Whether the internet reaches a resource, in 30 cases written without a look at the engine.

Who wrote them saw cloudg's file format and AWS's rules, and nothing of Stackweight. The engine had
26 of them right the first time. Each case changes the shop's account, and says which rule of AWS
decides.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Final

import pytest
from support.running import SHOP

from stackweight.security import read_cloudg
from stackweight.security.gates import Doors
from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports

_FILE: Final = json.loads((SHOP.parent / "reach" / "cases.json").read_text(encoding="utf-8"))
CASES: Final[dict[str, dict[str, Any]]] = {c["case"]: c for c in _FILE["cases"]}


def _account(case: dict[str, Any]) -> dict[str, Any]:
    """Return what cloudg would write about the account of a case."""
    account = json.loads((SHOP / "clean/inventory-map.json").read_text(encoding="utf-8"))
    assets = {a["id"]: a for a in account["assets"]}
    edges = {(e["source_id"], e["target_id"], e["edge_type"]): e for e in account["edges"]}
    for change in (_FILE["every_case"], case):
        assets.update({a["id"]: a for a in copy.deepcopy(change["assets"])})
        for gone in change["removed"]:
            del assets[gone]
        for source, target, kind in change["edges"]:
            edges[source, target, kind] = {
                "source_id": source,
                "target_id": target,
                "edge_type": kind,
            }
        for gone in change["no_edges"]:
            del edges[tuple(gone)]
    for part in account["coverage"]:
        for service in part["services"]:
            service["status"] = case["status"].get(service["service"], service["status"])
    return {**account, "assets": list(assets.values()), "edges": list(edges.values())}


def _ports(wanted: str | None) -> Ports:
    """Return the ports of a case: ``443/tcp``, ``8050-8100/tcp``, or ``all``."""
    out = NO_PORT
    for one in (wanted or "").split(", "):
        ports, _, protocol = one.partition("/")
        out |= EVERY_PORT if one == "all" else Ports.of(protocol, ports) if one else NO_PORT
    return out


@pytest.mark.parametrize("name", CASES)
def test_the_internet_gets_in_where_the_rules_of_aws_say_so(name: str, tmp_path: Path) -> None:
    case = CASES[name]
    (tmp_path / "inventory-map.json").write_text(json.dumps(_account(case)), encoding="utf-8")
    live = read_cloudg(tmp_path)
    doors = Doors(live)
    [found] = [
        verdict
        for r in live.resources
        if case["resource"] in (r.name, r.id.rpartition("/")[2]) and r.rules is None
        if (verdict := doors.verdict(r)) is not None
    ]
    assert found.internet == case["internet"], f"{found.because}, but {case['why']}"
    assert found.ports == _ports(case["ports"])
