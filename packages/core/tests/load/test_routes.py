"""Actions that say what they ask for, and the rules of the code that say who answers."""

from __future__ import annotations

import copy
from typing import Any

import pytest
import yaml
from support.divided import (
    BLUE,
    GREEN,
    ROUTES,
    definition,
    evaluated,
    parsed,
    weighted,
    weighted_text,
)

from stackweight.load.definitions import DefinitionError, compile_definitions
from stackweight.load.engine import LoadResult
from stackweight.load.requests import RequestTrace
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation

LISTENER = "aws_lb_listener.https"
QUEUE = """
resource "aws_sqs_queue" "jobs" { name = "jobs" }
resource "aws_lambda_function" "job" {
  function_name = "job"
  memory_size   = 512
}
"""


def loaded(found: Evaluation) -> LoadResult:
    assert found.load is not None
    return found.load


def request_of(found: Evaluation, action: str = "shop") -> RequestTrace:
    return next(r for r in loaded(found).requests if r.action == action)


def said(found: Evaluation) -> str:
    return "\n".join(f"{d.path}: {d.message}" for d in loaded(found).diagnostics)


def lost(found: Evaluation) -> float:
    unserved = loaded(found).routing.unserved
    return sum(u.per_s_avg for u in unserved if u.operation == "api_request")


def asking(url: str, per_s: float = 100, **headers: str) -> dict[str, Any]:
    document = definition(per_s, 8, runtime=[])
    request = document["actions"]["shop"]["request"]
    request["url"] = url
    if headers:
        request["headers"] = {k.replace("_", "-"): v for k, v in headers.items()}
    return document


def naming(at: dict[str, Any] | str, **request: Any) -> dict[str, Any]:
    document = definition(100, 8, runtime=[])
    del document["actions"]["shop"]["request"]["url"]
    document["actions"]["shop"]["request"] |= {"at": at, **request}
    return document


def aws() -> ParsedStack:
    return parse_stack(ROUTES / "aws", ParseOptions())


def test_a_url_loads_the_groups_as_two_actions_would() -> None:
    """The same as writing each group's part of the requests down by hand."""
    one = loaded(evaluated(weighted(), asking("GET /")))
    by_hand = asking("GET /")
    action = by_hand["actions"].pop("shop")
    del action["request"]["url"]
    for name, at, rate in (("a", BLUE, 90), ("b", GREEN, 10)):
        mine = copy.deepcopy(action)
        mine["rate"] = str(rate)
        mine["request"] |= {"at": at, "path": ["aws_lb.main"]}
        by_hand["actions"][name] = mine
    two = loaded(evaluated(weighted(), by_hand))
    assert one.usage.keys() == two.usage.keys()
    for address, usage in two.usage.items():
        assert one.usage[address] == pytest.approx(usage), address
    limits = {(r.address, r.limit): r.use_average for r in two.limits}
    assert {(r.address, r.limit): r.use_average for r in one.limits} == pytest.approx(limits)
    assert one.division.actions == ["shop"]
    costs = [[sum(map(float, row)) for row in r.division.usd_per_month or []] for r in (one, two)]
    assert sum(costs[0]) == pytest.approx(sum(costs[1]))


def test_the_trace_names_the_rule_and_the_share() -> None:
    found = request_of(evaluated(weighted(), asking("GET /")))
    assert found.per_s_avg == pytest.approx(100)
    assert found.at == [f"{BLUE}[0]", f"{GREEN}[0]"]
    assert found.path == [["aws_lb.main"]]
    assert [(r.at, r.share, r.per_s_avg) for r in found.routes] == [
        ([f"{BLUE}[0]"], pytest.approx(0.9), pytest.approx(90)),
        ([f"{GREEN}[0]"], pytest.approx(0.1), pytest.approx(10)),
    ]
    assert [(r.source, r.label) for r in found.routes[0].rules] == [(LISTENER, "default action")]
    usd = [float(r.usd_per_month) for r in found.routes if r.usd_per_month is not None]
    assert sum(usd) == pytest.approx(float(found.usd_per_month or 0))


def test_the_rate_of_an_action_is_derived_once() -> None:
    trace = loaded(evaluated(weighted(), asking("GET /"))).trace
    rates = {n.label: n.value for n in trace.values() if n.unit == "events/s"}
    assert rates["action shop rate"] == pytest.approx(100)
    assert rates[f"shop to {BLUE}[0] rate"] == pytest.approx(90)
    assert [label for label in rates if label.startswith("action")] == ["action shop rate"]


def test_a_rule_of_the_whole_way() -> None:
    found = evaluated(aws(), asking("https://www.example.com/api/cart"))
    request = request_of(found)
    assert request.at == ["aws_instance.api[0]", "aws_instance.api[1]"]
    assert request.path == [["aws_cloudfront_distribution.site"], ["aws_lb.main"]]
    assert [r.share for r in request.routes] == [1.0]


def test_a_header_picks_the_rule() -> None:
    found = evaluated(aws(), asking("https://www.example.com/api/1", x_beta="yes"))
    assert request_of(found).at == ["aws_autoscaling_group.green"]


def test_a_url_that_could_mean_several_balancers_is_told() -> None:
    found = evaluated(aws(), asking("GET /"))
    assert "it reaches nothing: GET / may come in at" in said(found)
    assert lost(found) == pytest.approx(100)


def test_a_path_says_which_balancer_is_meant() -> None:
    document = asking("GET /")
    document["actions"]["shop"]["request"]["path"] = ["aws_lb.main"]
    assert [r.share for r in request_of(evaluated(aws(), document)).routes] == [0.9, 0.1]


def test_what_the_balancer_answers_itself_loads_no_server() -> None:
    document = asking("http://shop.example.com/")
    document["actions"]["shop"]["request"]["path"] = ["aws_lb.main"]
    found = evaluated(aws(), document)
    assert "gives a redirect; it reaches no server" in said(found)
    request = request_of(found)
    assert [r.answered for r in request.routes] == ["a redirect"]
    assert request.at == ["aws_lb.main"]
    assert not any("cpu" in r.limit and r.use_average for r in loaded(found).limits)


def test_a_group_that_nothing_is_registered_with_is_told() -> None:
    text = weighted_text().replace(
        'resource "aws_lb_target_group_attachment" "green"',
        'resource "aws_lb_target_group_attachment" "spare"',
    )
    text = text.replace('target_group_arn = aws_lb_target_group.tg["green"].arn\n  target_id', "x")
    found = evaluated(parsed(text), asking("GET /"))
    assert "0.1 of it is for" in said(found)
    assert lost(found) == pytest.approx(10)
    assert [r.missing is None for r in request_of(found).routes] == [True, False]


BOTH = {"type": "aws_instance"}


def test_named_handlers_share_by_the_weights_of_the_balancer_before_them() -> None:
    found = request_of(evaluated(weighted(), naming(BOTH, path=["aws_lb.main"])))
    assert [(r.at, r.share) for r in found.routes] == [
        ([f"{BLUE}[0]"], pytest.approx(0.9)),
        ([f"{GREEN}[0]"], pytest.approx(0.1)),
    ]


def test_named_handlers_without_a_balancer_share_evenly() -> None:
    found = evaluated(weighted(), naming(BOTH))
    assert request_of(found).routes == []
    (cpu,) = [r for r in loaded(found).limits if "cpu" in r.limit]
    assert cpu.members == [f"{BLUE}[0]", f"{GREEN}[0]"]
    assert cpu.use_average == pytest.approx(100 * 0.008 / 2 / 2)


def _relation(**then: Any) -> dict[str, Any]:
    hop = {"to": BOTH, **then}
    return {
        "version": 1,
        "drivers": {},
        "actions": {"shop": {"rate": "100", "ops": {"api_request": 1}}},
        "relations": [{"op": "api_request", "to": "aws_lb.main", "then": hop}],
    }


def _hops(found: Evaluation) -> dict[str, float]:
    return {
        address: figure.per_s_avg
        for (address, _), figure in loaded(found).routing.demand.items()
        if address.startswith("aws_instance")
    }


def test_a_hop_behind_a_weighted_balancer_takes_its_shares() -> None:
    found = evaluated(weighted(), _relation())
    assert _hops(found) == pytest.approx({f"{BLUE}[0]": 90, f"{GREEN}[0]": 10})
    (hop,) = loaded(found).hop_shares
    assert (hop.relation, hop.hop, hop.source) == (0, 1, f"{LISTENER} (default action)")
    assert hop.shares == pytest.approx({f"{BLUE}[0]": 0.9, f"{GREEN}[0]": 0.1})


def test_a_split_of_the_definition_wins() -> None:
    found = evaluated(weighted(), _relation(split="even"))
    assert _hops(found) == pytest.approx({f"{BLUE}[0]": 50, f"{GREEN}[0]": 50})
    assert loaded(found).hop_shares == []


def test_an_action_in_parts_hands_its_work_over_once() -> None:
    document = asking("GET /")
    document["actions"]["shop"]["then"] = [
        {"action": "job", "times": 2, "through": "aws_sqs_queue.jobs"}
    ]
    document["actions"]["job"] = {
        "runs_on": "aws_lambda_function.job",
        "request": {"steps": [{"do": "compute", "time": "5ms"}]},
    }
    found = evaluated(parsed(weighted_text() + QUEUE), document)
    assert request_of(found, "job").per_s_avg == pytest.approx(200)
    (handoff,) = loaded(found).handoffs
    assert (handoff.source, handoff.target) == ("shop", "job")


def test_versions_behind_one_name_are_told() -> None:
    stack = parse_stack(ROUTES / "aws_more", ParseOptions())
    found = evaluated(stack, asking("GET /items/3"))
    assert "aws_lambda_function.f divides its requests among revisions (90%, 10%)" in said(found)


def test_rules_that_disagree_about_named_handlers_are_told() -> None:
    other = """
resource "aws_lb_listener_rule" "beta" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 5
  condition {
    path_pattern { values = ["/beta/*"] }
  }
  action {
    type = "forward"
    forward {
      target_group {
        arn    = aws_lb_target_group.tg["blue"].arn
        weight = 1
      }
      target_group {
        arn    = aws_lb_target_group.tg["green"].arn
        weight = 1
      }
    }
  }
}
"""
    stack = parsed(weighted_text() + other)
    found = evaluated(stack, naming(BOTH, path=["aws_lb.main"]))
    assert "give these groups other shares" in said(found)
    assert request_of(found).routes == []
    beta = evaluated(stack, asking("GET /beta/x"))
    assert [r.share for r in request_of(beta).routes] == pytest.approx([0.5, 0.5])


def test_no_part_name_is_shown_anywhere() -> None:
    document = asking("GET /", per_s=400)
    spike = {"kind": "spike", "to": 3}
    document["load_profile"] = {"kind": "day", "peak": 2, "per_action": {"shop": spike}}
    document["goals"] = {"p95": "50ms"}
    found = evaluated(weighted(), document)
    shown = found.model_dump_json()
    assert "shop@" not in shown, shown[max(shown.index("shop@") - 200, 0) :][:300]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"url": "GET /", "at": BLUE}, "give 'url' or 'at', not both"),
        ({"url": "FETCH /"}, "no HTTP method"),
        ({"headers": {"x": "1"}, "at": BLUE, "url": None}, "headers"),
    ],
)
def test_what_does_not_fit_is_refused(change: dict[str, Any], message: str) -> None:
    document = definition(1, 1)
    request = document["actions"]["shop"]["request"]
    request |= change
    if request["url"] is None:
        del request["url"]
    with pytest.raises(DefinitionError, match=message):
        compile_definitions(yaml.safe_dump(document))
