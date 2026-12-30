"""Whether the internet reaches a resource, in 118 cases written without a look at the engine.

Who wrote them saw cloudg's file format and the rules of the clouds, and nothing of Stackweight.
Each case says which rule decides. The first time, the engine had 26 of the 30 on AWS right, and 29
of the 40 on Azure and Google Cloud. The cases on AWS change the shop's account; the others are
accounts of their own, written by cloudg itself from made-up answers of the clouds.

The 48 later ones are about what cloudg wrote down only after 1.0.2: policies with conditions,
blocks, the own firewalls of databases and queues, firewall policies and groups. The first time,
29 of 36 were right, and after the fixes for those 10 of 12 new ones.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Final

import pytest
from support.running import SHOP, code

from stackweight.security import read_cloudg, security_map
from stackweight.security.gates import Doors
from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports

_FILE: Final = json.loads((SHOP.parent / "reach" / "cases.json").read_text(encoding="utf-8"))
_OTHERS: Final = json.loads((SHOP.parent / "reach" / "others.json").read_text(encoding="utf-8"))
_LATER: Final = json.loads((SHOP.parent / "reach" / "later.json").read_text(encoding="utf-8"))
OTHERS: Final[dict[str, dict[str, Any]]] = {c["case"]: c for c in _OTHERS}
LATER: Final[dict[str, dict[str, Any]]] = {c["case"]: c for c in _LATER}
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
    for one in (wanted or "").replace(" ", "").split(","):
        ports, _, protocol = one.partition("/")
        out |= EVERY_PORT if one == "all" else Ports.of(protocol, ports) if one else NO_PORT
    return out


@pytest.mark.parametrize("name", CASES)
def test_the_internet_gets_in_where_the_rules_of_aws_say_so(name: str, tmp_path: Path) -> None:
    decide(CASES[name], _account(CASES[name]), tmp_path)


@pytest.mark.parametrize("name", OTHERS)
def test_the_rules_of_azure_and_google_cloud_decide_as_well(name: str, tmp_path: Path) -> None:
    decide(OTHERS[name], _whole(OTHERS[name]), tmp_path)


@pytest.mark.parametrize("name", LATER)
def test_what_newer_files_of_cloudg_say_decides_as_well(name: str, tmp_path: Path) -> None:
    decide(LATER[name], _whole(LATER[name]), tmp_path)


def _whole(case: dict[str, Any]) -> dict[str, Any]:
    """Return the account of a case that has one of its own."""
    services = [{"service": s, "status": how} for s, how in case["status"].items()]
    names = ("source_id", "target_id", "edge_type")
    return {
        "assets": case["assets"],
        "edges": [
            e if isinstance(e, dict) else dict(zip(names, e, strict=True)) for e in case["edges"]
        ],
        "coverage": [{"provider": case["provider"], "services": services}],
    }


def decide(case: dict[str, Any], account: dict[str, Any], folder: Path) -> None:
    """Check the answer of the engine against the right one."""
    (folder / "inventory-map.json").write_text(json.dumps(account), encoding="utf-8")
    live = read_cloudg(folder)
    doors = Doors(live)
    [found] = [
        verdict
        for r in live.resources
        if case["resource"] in (r.name, r.id.rpartition("/")[2]) and r.rules is None
        if "kind" not in case or r.kind.partition("/")[2].lower() == case["kind"].lower()
        if (verdict := doors.verdict(r)) is not None
    ]
    assert found.internet == case["internet"], f"{found.because}, but {case['why']}"
    assert found.ports == _ports(case["ports"])


@pytest.mark.parametrize(
    ("name", "gone", "older"),
    [
        ("26-az-mysql-two-halves", "firewall_rules", True),
        ("36-gcp-group-behind-balancer", "created_by", True),
        ("26-az-mysql-two-halves", "nothing", False),
    ],
)
def test_what_an_older_cloudg_leaves_out_is_said(
    name: str, gone: str, older: bool, tmp_path: Path
) -> None:
    case = copy.deepcopy(LATER[name])
    for one in case["assets"]:
        one["metadata"].pop(gone, None)
    (tmp_path / "inventory-map.json").write_text(json.dumps(_whole(case)), encoding="utf-8")
    live = read_cloudg(tmp_path)
    assert live.older is older
    found = security_map(code(tmp_path / "code", ""), live)
    assert any("cloudg 1.0.2 or older" in g for g in found.gaps) is older
