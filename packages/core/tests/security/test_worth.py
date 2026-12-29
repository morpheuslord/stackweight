"""What an open door costs and carries, and the private way in that makes it needless."""

from __future__ import annotations

from decimal import Decimal

import pytest
from support.platform_prices import catalog
from support.running import SHOP

from stackweight.access.model import PrivateWay
from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import read_cloudg, security_map
from stackweight.security.model import Accepted
from stackweight.security.worth import Worth, carried, other_way

DB = "aws_db_instance.main"


def test_the_problem_says_what_the_door_costs_and_carries() -> None:
    graph = build_graph(parse_stack(SHOP, ParseOptions()), catalog())
    live = read_cloudg(SHOP / "changed")
    found = security_map(graph, live, worth={DB: Worth(Decimal("61.32"), 24.6)})
    [door] = [p for p in found.problems if p.key == "firewall:aws_security_group.db"]
    assert door.why[-1] == (
        "In the estimate, what is open costs $61.32 a month and carries 25 requests a second on "
        "an average day."
    )
    assert not any("estimate" in w for p in security_map(graph, live).problems for w in p.why)


@pytest.mark.parametrize(
    ("worth", "said"),
    [
        ({}, None),
        ({DB: Worth(Decimal(0), 0.0)}, None),
        ({DB: Worth(None, 0.5)}, "carries 0.5 requests"),
        ({DB: Worth(Decimal("1200.5"), None)}, "costs $1,200.50 a month."),
    ],
)
def test_only_what_the_estimate_knows_is_said(worth: dict[str, Worth], said: str | None) -> None:
    text = carried([DB, DB], worth)
    assert (text is None) if said is None else (said in (text or ""))


def test_a_private_way_that_leads_there_is_named() -> None:
    way = PrivateWay(service="tailscale", address="tailscale_acl.a", who=["dev"], targets=[DB])
    text = other_way([DB], [way])
    assert text is not None
    assert text.startswith("Tailscale leads there already for dev (tailscale_acl.a)")
    assert other_way(["aws_lb.public"], [way]) is None


def test_the_file_next_to_the_code_and_the_project_are_one_list() -> None:
    graph = build_graph(parse_stack(SHOP, ParseOptions()), catalog())
    live = read_cloudg(SHOP / "changed")
    queue, size = (
        next(p for p in security_map(graph, live).problems if p.key.startswith(k))
        for k in ("missing:", "setting:")
    )

    def said(problem: object, reason: str) -> Accepted:
        held = {k: getattr(problem, k) for k in ("key", "title", "action")}
        return Accepted(reason=reason, **held)

    sent = live.model_copy(update={"accepted": [said(queue, "In the file")]})
    found = security_map(graph, sent, [said(queue, "In the app"), said(size, "In the app")])
    held = {a.problem.key: (a.reason, a.with_code) for a in found.accepted}
    assert held == {queue.key: ("In the file", True), size.key: ("In the app", False)}
