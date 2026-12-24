"""The load's own paths, checked against security groups and policies."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import catalog

from stackweight.access.load_paths import load_path_checks
from stackweight.access.model import PathCheck
from stackweight.graph.build import build_graph
from stackweight.load.routing import Hop
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STACKS = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform"


def _hop(source: str, target: str) -> Hop:
    return Hop(
        source=source, target=target, operation="db_write", unit="op/s", per_s_avg=1, by_action={}
    )


def _checks(*pairs: tuple[str, str]) -> dict[tuple[str, str], PathCheck]:
    graph = build_graph(parse_stack(STACKS / "aws_realistic", ParseOptions()), catalog())
    found = load_path_checks(graph, [_hop(*p) for p in pairs])
    return {(c.source, c.target): c for c in found}


@pytest.mark.parametrize("target", ["aws_sqs_queue.jobs", "aws_s3_bucket.uploads"])
def test_a_server_without_a_role_may_not_use_an_aws_service(target: str) -> None:
    check = _checks(("aws_instance.api[0]", target))["aws_instance.api[0]", target]
    assert check.allowed == "no"
    assert check.reason == f"it has no role that allows anything on {target}"


def test_a_worker_is_asked_for_the_queue_it_reads() -> None:
    found = _checks(("aws_sqs_queue.jobs", "aws_instance.worker[0]"))
    assert list(found) == [("aws_instance.worker[0]", "aws_sqs_queue.jobs")]


def test_a_database_copies_to_its_replica_without_a_rule() -> None:
    primary = "aws_db_instance.primary"
    assert _checks((primary, f"{primary}#standby"), (primary, "aws_db_instance.replica")) == {}


def test_pairs_outside_the_graph_and_gateways_have_no_answer() -> None:
    assert (
        _checks(("internet", "aws_lb.edge"), ("aws_instance.api[0]", "aws_nat_gateway.nat")) == {}
    )
