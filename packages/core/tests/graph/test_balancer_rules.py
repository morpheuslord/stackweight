"""Rules counted per Azure load balancer (stackweight.graph.balancer_rules)."""

from __future__ import annotations

from support.estimating import resource

from stackweight.graph.balancer_rules import LB_RULES, count_balancer_rules
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.values import AttrValue


def _names(source: str, target: str) -> Edge:
    return Edge(source=source, target=target, kind=EdgeKind.REFERENCE, attribute="loadbalancer_id")


def test_load_balancing_and_outbound_rules_count_and_nat_rules_do_not() -> None:
    rules = ["azurerm_lb_rule.a", "azurerm_lb_rule.b", "azurerm_lb_outbound_rule.o"]
    items = ["azurerm_lb.used", "azurerm_lb.idle", "azurerm_lb_nat_rule.n", *rules]
    edges = [_names(r, "azurerm_lb.used") for r in [*rules, rules[0], "azurerm_lb_nat_rule.n"]]
    counted = count_balancer_rules({name: resource(name) for name in items}, edges)
    assert counted["azurerm_lb.used"].attributes[LB_RULES].value == 3
    assert counted["azurerm_lb.idle"].attributes[LB_RULES].value == 0


def test_rules_written_inside_the_balancer_count() -> None:
    held = resource("azurerm_lb.a", attrs={"load_balancing_rules": [{"name": "r"}, {"name": "s"}]})
    unknown = resource(
        "azurerm_lb.u", attrs={"load_balancing_rules": AttrValue.unknown("a variable")}
    )
    counted = count_balancer_rules({r.address: r for r in (held, unknown)}, [])
    assert counted["azurerm_lb.a"].attributes[LB_RULES].value == 2
    assert counted["azurerm_lb.u"].attributes[LB_RULES].is_unknown
