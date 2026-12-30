"""What logs say, as evidence: who really got in, and who changed what."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from support.platform_prices import catalog
from support.running import SHOP

from stackweight.graph.build import StackGraph, build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import LogsError, count_logs, read_cloudg, security_map, with_logs
from stackweight.security.gva_counts import Counts, who
from stackweight.security.model import LiveCloud, LiveVisits, SecurityMap

CARD = "eni-90157cdc8590ef15f"
MACHINE = "aws_instance.api[0]"
BALANCER = "app/shop-public/d7f0aacfccc9f769"
START = int(datetime(2026, 12, 28, 6, tzinfo=UTC).timestamp())
FLOW = {
    "interface-id": CARD,
    "srcaddr": "45.9.1.7",
    "dstaddr": "10.0.0.4",
    "srcport": "50111",
    "dstport": "22",
    "protocol": "6",
    "start": str(START),
    "end": str(START + 60),
    "action": "ACCEPT",
    "log-status": "OK",
}
OPENED = {
    "eventName": "AuthorizeSecurityGroupIngress",
    "eventTime": "2026-12-27T21:14:09Z",
    "eventSource": "ec2.amazonaws.com",
    "userIdentity": {"type": "IAMUser", "arn": "arn:aws:iam::123456789012:user/kim"},
    "requestParameters": {
        "groupId": "sg-52647973b8d133ac6",
        "ipPermissions": {
            "items": [
                {
                    "ipProtocol": "tcp",
                    "fromPort": 5432,
                    "toPort": 5432,
                    "ipRanges": {"items": [{"cidrIp": "0.0.0.0/0"}]},
                }
            ]
        },
    },
}


@pytest.fixture(scope="module")
def graph() -> StackGraph:
    return build_graph(parse_stack(SHOP, ParseOptions()), catalog())


def counted(*rows: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    out = Counts()
    for kind, row in rows:
        out.kinds.add(kind)
        out.take(kind, row)
    return dict(json.loads(json.dumps(out.shown())))


def visits(**changed: str) -> list[tuple[str, int]]:
    shown = counted(("vpc_flow", {**FLOW, **changed}))
    return [(v["protocol"], v["port"]) for v in shown["visits"]]


def mapped(graph: StackGraph, *rows: tuple[str, dict[str, Any]], state: str) -> SecurityMap:
    return security_map(graph, with_logs(read_cloudg(SHOP / state), counted(*rows)))


# -- counting ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changed", "seen"),
    [
        ({}, True),
        ({"action": "REJECT"}, False),
        ({"srcaddr": "10.0.1.9"}, False),
        ({"srcaddr": "10.0.0.4", "dstaddr": "45.9.1.7"}, False),
        # The answer to what the machine asked for itself.
        ({"srcport": "443", "dstport": "50111"}, False),
        ({"srcport": "443", "dstport": "50111", "tcp-flags": "2"}, True),
        ({"tcp-flags": "18"}, False),
        ({"tcp-flags": "3"}, True),
        ({"flow-direction": "egress"}, False),
        ({"protocol": "1"}, False),
        ({"srcaddr": "-", "dstaddr": "-", "srcport": "-", "dstport": "-", "action": "-"}, False),
        ({"start": "soon"}, False),
        ({"interface-id": "-"}, False),
    ],
)
def test_only_what_was_let_in_from_outside_counts(changed: dict[str, str], seen: bool) -> None:
    assert bool(visits(**changed)) is seen


def test_no_address_of_a_visitor_comes_out() -> None:
    row = {
        "elb": BALANCER,
        "time": "2026-12-28T06:00:02.1Z",
        "client:port": "45.9.1.7:40000",
        "request": "GET https://shop.example.com:443/account?token=abc HTTP/2.0",
        "user_agent": "curl",
    }
    shown = counted(("vpc_flow", FLOW), ("vpc_flow", FLOW), ("alb", row))
    text = json.dumps(shown)
    assert all(private not in text for private in ("45.9.1.7", "shop.example.com", "abc", "curl"))
    assert [(v["log"], v["port"], v["visits"], v["sources"]) for v in shown["visits"]] == [
        ("flow", 22, 2, 1),
        ("requests", 443, 1, 1),
    ]


@pytest.mark.parametrize(
    "changed",
    [
        {"errorCode": "Client.UnauthorizedOperation"},
        {"eventName": "DescribeInstances"},
        {"readOnly": True},
        {"eventTime": "yesterday"},
    ],
)
def test_what_changed_nothing_is_no_change(changed: dict[str, Any]) -> None:
    assert counted(("cloudtrail", {**OPENED, **changed}))["changes"] == []


def test_a_change_has_names_and_no_values() -> None:
    request = {"dBInstanceIdentifier": "shop-main", "masterUserPassword": "hunter2"}  # nosec B105
    row = {**OPENED, "eventName": "ModifyDBInstance", "requestParameters": request}
    [change] = counted(("cloudtrail", row))["changes"]
    assert "hunter2" not in json.dumps(change)
    assert change["settings"] == ["dBInstanceIdentifier", "masterUserPassword"]


@pytest.mark.parametrize(
    ("identity", "name"),
    [
        ({"arn": "arn:aws:iam::1:user/kim"}, "user/kim"),
        ({"arn": "arn:aws:sts::1:assumed-role/ci/run-7"}, "ci (run-7)"),
        ({"invokedBy": "autoscaling.amazonaws.com"}, "autoscaling.amazonaws.com"),
        ({"type": "Root"}, "Root"),
        (None, "nobody known"),
    ],
)
def test_who_it_was(identity: object, name: str) -> None:
    assert who(identity) == name


# -- weighing ------------------------------------------------------------------------------------


def test_a_change_by_hand_has_a_name_and_a_time(graph: StackGraph) -> None:
    found = mapped(graph, ("cloudtrail", OPENED), state="changed")
    [opened] = [d for d in found.differences if d.by is not None]
    assert (opened.address, opened.by) == ("aws_security_group.db", "user/kim")
    [problem] = [p for p in found.problems if "aws_db_instance.main" in p.title]
    assert "user/kim did it on 27 Dec 2026, 21:14 UTC, says CloudTrail." in problem.why


def test_an_open_way_says_whether_it_was_used(graph: StackGraph) -> None:
    rows = [("vpc_flow", {**FLOW, "srcaddr": f"45.9.1.{n}"}) for n in (7, 8, 9)]
    found = mapped(graph, *rows, state="changed")
    row = found.of(MACHINE)
    assert row is not None
    assert row.used == (
        f"It was used: 3 connections from 3 addresses on the internet got to {MACHINE} on port 22, "
        "the last on 28 Dec 2026, 06:01 UTC."
    )
    other = found.of("aws_instance.api[1]")
    assert other is not None
    assert other.used is None


def test_nobody_seen_closes_nothing(graph: StackGraph) -> None:
    found = mapped(graph, ("vpc_flow", {**FLOW, "action": "REJECT"}), state="changed")
    row = found.of(MACHINE)
    assert row is not None
    assert (row.internet, row.ports) == ("yes", "22")
    assert "no connection from the internet" in (row.used or "")
    assert any("says nothing" in gap for gap in found.gaps)


def without_routes(live: LiveCloud) -> LiveCloud:
    """Return the cloud as when the route tables could not be read."""
    subnets = [s.model_copy(update={"outside": None}) for s in live.subnets]
    return live.model_copy(update={"subnets": subnets})


@pytest.mark.parametrize(("age", "answer"), [(0, "yes"), (3, "unknown")])
def test_a_way_that_was_used_lately_is_open(age: int, answer: str, graph: StackGraph) -> None:
    live = without_routes(read_cloudg(SHOP / "changed"))
    before = security_map(graph, live).of(MACHINE)
    assert before is not None
    assert before.internet == "unknown"
    moved = int((live.read_at - timedelta(days=age, hours=1)).timestamp())
    row = {**FLOW, "start": str(moved), "end": str(moved)}
    after = security_map(graph, with_logs(live, counted(("vpc_flow", row)))).of(MACHINE)
    assert after is not None
    assert after.internet == answer
    if answer == "yes":
        assert "got in on 22" in (after.because or "")


def test_traffic_on_what_is_closed_now_is_a_contradiction(graph: StackGraph) -> None:
    row = mapped(graph, ("vpc_flow", FLOW), state="clean").of(MACHINE)
    assert row is not None
    assert row.internet == "no"
    assert (row.disputed or "").startswith("the logs show the internet getting in on 22 until")


def test_logs_are_kept_small_and_come_back(graph: StackGraph) -> None:
    del graph
    live = with_logs(read_cloudg(SHOP / "changed"), counted(("vpc_flow", FLOW)))
    again = LiveCloud.model_validate_json(live.model_dump_json())
    assert again.logs == live.logs
    assert live.logs is not None
    assert [type(v) for v in live.logs.visits] == [LiveVisits]


# -- starting GVA --------------------------------------------------------------------------------


@pytest.fixture
def gva(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Have a program of the test's own stand in for GVA's Python."""

    def write(text: str) -> None:
        program = tmp_path / "python"
        program.write_text(f"#!{sys.executable}\nimport json, os, sys\n{text}\n", encoding="utf-8")
        program.chmod(0o755)
        monkeypatch.setenv("STACKWEIGHT_GVA_PYTHON", str(program))

    return write


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
def test_gva_gets_no_key_of_anybody_else(gva: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-1")
    monkeypatch.setenv("AWS_PROFILE", "audit")
    gva(
        'if "-m" in sys.argv: sys.exit("too old")\n'
        'print(json.dumps({"env": sorted(os.environ), "args": sys.argv[1:]}))'
    )
    held = count_logs("s3://logs/x", 7, {"profile": "audit"})
    assert "AWS_PROFILE" in held["env"]
    assert "OPENAI_API_KEY" not in held["env"]
    assert held["args"][0] == "-I"
    assert held["args"][2:] == ["s3://logs/x", "7", '{"profile": "audit"}']
    assert held["alerts"] is None, "the counts are there without the alerts"


_SAYS = """
if "-m" not in sys.argv:
    print("{}")
    sys.exit()
folder = sys.argv[sys.argv.index("--out-dir") + 1]
os.makedirs(folder)
who = "arn:aws:iam::123456789012:user/kim", "arn:aws:sts::1:assumed-role/ci/run-7", "45.9.1.7"
rows = [{"rule_id": "R1", "title": "Opened to all", "severity": 3, "subject": w} for w in who]
json.dump({"findings": rows}, open(folder + "/gva-1.json", "w"))
print(sys.argv)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
def test_the_rules_of_gva_are_asked_and_no_address_is_kept(gva: Any, graph: StackGraph) -> None:
    gva(_SAYS)
    alerts = count_logs("s3://logs/x", 7, {})["alerts"]
    assert [(a["times"], a["by"]) for a in alerts] == [(3, ["user/kim", "ci (run-7)"])]
    counts = {**counted(("cloudtrail", OPENED)), "alerts": alerts}
    found = security_map(graph, with_logs(read_cloudg(SHOP / "changed"), counts))
    assert [(a.severity, a.title) for a in found.alerts] == [("high", "Opened to all")]
    [problem] = [p for p in found.problems if "aws_db_instance.main" in p.title]
    assert 'GVA raises an alert about the same person: "Opened to all".' in problem.why


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
@pytest.mark.parametrize(
    ("text", "said"),
    [
        ('sys.exit("ConfigError: no such bucket")', "can't read the logs in .*no such bucket"),
        ('print("hello")', "gave no counts"),
    ],
)
def test_what_goes_wrong_is_said(text: str, said: str, gva: Any) -> None:
    gva(text)
    with pytest.raises(LogsError, match=said):
        count_logs("s3://logs/x", 7, {})


def test_without_gva_there_is_a_way_to_get_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STACKWEIGHT_GVA_PYTHON", raising=False)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(LogsError, match="Install it with"):
        count_logs("logs", 7, {})


@pytest.mark.parametrize("counts", [{}, {"first": 1, "last": 2}])
def test_nothing_to_go_by_is_an_error(counts: dict[str, Any]) -> None:
    with pytest.raises(LogsError):
        with_logs(read_cloudg(SHOP / "clean"), counts)


@pytest.mark.parametrize(
    ("row", "action"),
    [
        ({}, "now"),
        ({"dstport": "443"}, "soon"),  # not on the port that was opened
        ({"action": "REJECT"}, "soon"),
        ({"srcaddr": "10.0.0.9"}, "soon"),
    ],
)
def test_a_door_that_somebody_used_is_more_pressing(
    row: dict[str, str], action: str, graph: StackGraph
) -> None:
    live = read_cloudg(SHOP / "changed").model_copy(update={"paths": []})
    found = security_map(graph, with_logs(live, counted(("vpc_flow", {**FLOW, **row}))))
    [door] = [p for p in found.problems if p.key == "firewall:aws_security_group.api"]
    assert door.action == action
    assert any("has used it already" in w for w in door.why) is (action == "now")
