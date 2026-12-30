"""The map over what cloudg really wrote: a shop as it was applied, and after changes by hand."""

from __future__ import annotations

import pytest
from support.running import SHOP, shop_map, told

from stackweight.security import SecurityMap, read_cloudg, read_state, with_state


@pytest.fixture(scope="module")
def clean() -> SecurityMap:
    return shop_map("clean")


@pytest.fixture(scope="module")
def changed() -> SecurityMap:
    return shop_map("changed")


def test_what_was_applied_and_not_touched_does_not_differ(clean: SecurityMap) -> None:
    assert clean.differences == []
    assert clean.not_in_code == []
    [gap] = clean.gaps
    assert "cloudg 1.0.2 or older" in gap
    assert "Block Public Access" in gap
    assert clean.counts.running == clean.counts.in_code == 20


def test_only_the_load_balancer_is_open_as_the_code_says(clean: SecurityMap) -> None:
    [balancer] = [r for r in clean.resources if r.internet == "yes"]
    assert (balancer.address, balancer.ports) == ("aws_lb.public", "443")
    assert balancer.code_level == "internet"


def test_every_change_by_hand_is_found_the_worst_first(changed: SecurityMap) -> None:
    inside = "In the code, nobody outside may reach it."
    assert told(changed) == [
        ("exposed", f"aws_db_instance.main is open to the internet on port 5432. {inside}"),
        ("exposed", f"aws_s3_bucket.media is open to the internet. {inside}"),
        (
            "changed",
            "aws_iam_role.api has the policy debug, which is not in the code. With it, the role "
            "may do everything.",
        ),
        ("exposed", f"aws_instance.api[0] is open to the internet on port 22. {inside}"),
        ("exposed", f"aws_instance.api[1] is open to the internet on port 22. {inside}"),
        ("opened", "aws_security_group.alb lets in anyone on port 80. No rule in the code does."),
        ("opened", "aws_security_group.api lets in anyone on port 22. No rule in the code does."),
        ("opened", "aws_security_group.db lets in anyone on port 5432. No rule in the code does."),
        (
            "not_in_code",
            "debug-box (aws_instance) runs beside this stack and is not in the code. It is open to "
            "the internet on port 22.",
        ),
        ("missing", "aws_sqs_queue.orders (shop-orders) is in the code and does not run."),
        (
            "changed",
            "aws_instance.api[0] runs with instance_type m5.4xlarge. The code says t3.medium.",
        ),
        (
            "closed",
            "The code lets anyone on port 443 into aws_security_group.alb. The running one does "
            "not.",
        ),
    ]
    assert [d.severity for d in changed.differences[:3]] == ["critical"] * 3


def test_an_opened_firewall_names_what_is_behind_it(changed: SecurityMap) -> None:
    opened = {d.address: d.affects for d in changed.differences if d.kind == "opened"}
    assert opened["aws_security_group.db"] == ["aws_db_instance.main"]
    assert opened["aws_security_group.api"] == ["aws_instance.api[0]", "aws_instance.api[1]"]


def test_the_ways_in_go_over_resources_of_the_code(changed: SecurityMap) -> None:
    assert changed.paths_read
    ways = [[s.address or s.name for s in p.steps] for p in changed.paths]
    assert [
        "the internet",
        "aws_security_group.api",
        "aws_instance.api[0]",
        "aws_iam_role.api",
        "administrator of account 123456789012",
    ] in ways
    assert ["the internet", "aws_security_group.db", "aws_db_instance.main"] in ways
    way = next(p for p in changed.paths if len(p.steps) > 3)
    assert way.steps[0].how is None
    assert all(s.how for s in way.steps[1:])
    database = changed.of("aws_db_instance.main")
    assert database is not None
    assert database.on_path
    assert database.findings == {"critical": 1, "medium": 1}
    assert database.differs


def test_a_finding_carries_the_address_in_the_code(changed: SecurityMap) -> None:
    worst = changed.findings[0]
    assert worst.severity == "critical"
    assert worst.address == "aws_db_instance.main"
    assert worst.advice
    assert changed.counts.findings == {"critical": 1, "high": 3, "medium": 3}
    # The port is reported once, by the check that looks at every rule on the way.
    ssh = [f for f in changed.findings if f.address == "aws_instance.api[0]"]
    assert [f.code for f in ssh] == ["CLOUDG-NET-002"]


def test_who_may_come_in_now_is_said_like_on_the_access_map(changed: SecurityMap) -> None:
    database = changed.of("aws_db_instance.main")
    assert database is not None
    origins = {(o.kind, o.name, o.ports, o.via) for o in database.lets_in}
    assert ("group", "aws_security_group.api", "5432", "aws_security_group.db") in origins
    assert any(kind == "internet" for kind, *_ in origins)


@pytest.mark.parametrize("state", ["clean", "changed"])
def test_the_terraform_state_gives_the_same_answer_as_the_names(state: str) -> None:
    from support.platform_prices import catalog

    from stackweight.graph.build import build_graph
    from stackweight.parsers.base import ParseOptions
    from stackweight.parsers.registry import parse_stack
    from stackweight.security import security_map

    live = with_state(read_cloudg(SHOP / state), read_state(SHOP / "state.json"))
    assert "kept-in-the-state-only" not in live.model_dump_json()
    found = security_map(build_graph(parse_stack(SHOP, ParseOptions()), catalog()), live)
    by_name = shop_map(state)
    assert {r.address: r.id for r in found.resources} == {
        r.address: r.id for r in by_name.resources
    }
    assert "state" in {r.found_by for r in found.resources}
    assert [(d.kind, d.address) for d in found.differences] == [
        (d.kind, d.address) for d in by_name.differences
    ]
