"""Listener rules counted per load balancer (stackweight.graph.listener_rules)."""

from __future__ import annotations

from support.divided import ROUTES
from support.estimating import resource

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.graph.listener_rules import LISTENER_RULES, count_listener_rules
from stackweight.models.graph import Edge, EdgeKind
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack


def _names(source: str, target: str, kind: EdgeKind = EdgeKind.REFERENCE) -> Edge:
    return Edge(source=source, target=target, kind=kind, attribute="arn")


def test_the_busiest_listener_counts() -> None:
    rules = [f"aws_lb_listener_rule.r{n}" for n in range(5)]
    items = ["aws_lb.main", "aws_lb.other", "aws_lb_listener.http", "aws_lb_listener.https", *rules]
    resources = {name: resource(name) for name in items}
    edges = [
        _names("aws_lb_listener.http", "aws_lb.main"),
        _names("aws_lb_listener.https", "aws_lb.main"),
        _names(rules[0], "aws_lb_listener.http"),
        *(_names(rule, "aws_lb_listener.https") for rule in rules[1:]),
    ]
    counted = count_listener_rules(resources, edges)
    assert counted["aws_lb.main"].attributes[LISTENER_RULES].value == 4
    assert LISTENER_RULES not in counted["aws_lb.other"].attributes
    assert LISTENER_RULES not in resources["aws_lb.main"].attributes


def test_a_rule_of_a_listener_that_is_not_in_the_stack_is_left_out() -> None:
    resources = {n: resource(n) for n in ("aws_lb.main", "aws_lb_listener_rule.r")}
    edges = [_names("aws_lb_listener_rule.r", "aws_lb_listener.elsewhere")]
    assert count_listener_rules(resources, edges) == resources


def test_rules_held_in_an_ansible_listener_count() -> None:
    stack = parse_stack(ROUTES / "ansible", ParseOptions())
    graph = build_graph(stack, Catalog.load_builtin())
    counts = [
        r.attributes[LISTENER_RULES].value
        for r in graph.resources.values()
        if LISTENER_RULES in r.attributes and r.derived_from is None
    ]
    assert counts == [2]
