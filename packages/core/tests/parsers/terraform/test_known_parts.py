"""A collection that holds an unknown keeps its length, its keys and the rest of its values."""

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.hclvalues import ComputedObject
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.parsers.terraform.scope import Scope

ID = Unknown.of("known after apply: aws_subnet.a.id").with_text("${aws_subnet.a.id}")
LIST = Unknown.of("known after apply: aws_lb.a.zones").with_text("${aws_lb.a.zones}")
SCOPE = Scope(
    names={
        "id": ID,
        "list": LIST,
        "one": {"id": ID, "size": 30},
        "rows": {"x": {"id": ID, "size": 1}, "y": {"id": ID, "size": 2}},
        "vpc": ComputedObject({"cidr_block": "10.0.0.0/16"}, "aws_vpc.main"),
    }
)


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("length(concat([id], [id, 1]))", 3),
        ("length(flatten([[id], [[id]]]))", 2),
        ("concat(['a'], [id])[0]", "a"),
        ("merge(one, { size = 40 }).size", 40),
        ("[for k, r in merge(rows, { z = { id = id, size = 7 } }) : r.size]", [1, 2, 7]),
        ("keys(one)", ["id", "size"]),
        ("values(rows)[*].size", [1, 2]),
        ("lookup(rows, 'x', null).size", 1),
        ("lookup(rows, 'q', { size = 9 }).size", 9),
        ("zipmap(['a', 'b'], [1, id])['a']", 1),
        ("element([1, id], 2)", 1),
        ("slice([1, id], 0, 1)", [1]),
        ("reverse([1, id])[1]", 1),
        ("chunklist([1, 2, id], 2)[0]", [1, 2]),
        ("setproduct(['a'], [id, id])[1][0]", "a"),
        ("coalescelist([], [one])[0].size", 30),
        ("one([one]).size", 30),
        ("tolist([one])[0].size", 30),
        ("tomap({ a = one })['a'].size", 30),
        ("matchkeys([one], ['a'], ['a'])[0].size", 30),
        ("coalesce('m7g.large', id)", "m7g.large"),
        ("contains(['a', id], 'a')", True),
        ("alltrue([false, id])", False),
        ("anytrue([true, id])", True),
        ("one == null", False),
        ("null != one", True),
        ("try(one, {}).size", 30),
        ("can(one.size)", True),
    ],
)
def test_the_rest_is_known(ev, expr, value):
    assert ev.evaluate(expr.replace("'", '"'), SCOPE) == value


@pytest.mark.parametrize(
    "expr",
    [
        "coalesce(id, 'a')",
        "contains(['a', id], 'b')",
        "contains(['a'], id)",
        "alltrue([true, id])",
        "anytrue([false, id])",
        "id == null",
        "lookup(rows, id, null)",
        "lookup(vpc, 'arn', 'none')",
        "zipmap([id], [1])",
        "matchkeys([1], [id], ['a'])",
        "flatten([list, ['a']])",
        "merge(one, id)",
        "try(id, 'a')",
        "toset(['a', id])",
        "distinct(['a', id])",
        "merge(vpc, { a = 1 }).arn",
    ],
)
def test_what_depends_on_it_is_not(ev, expr):
    assert isinstance(ev.evaluate(expr.replace("'", '"'), SCOPE), Unknown)


def test_servers_of_a_merged_table_are_all_there(tmp_path):
    (tmp_path / "main.tf").write_text(
        """
        provider "aws" { region = "eu-west-1" }
        resource "aws_subnet" "a" {}
        locals {
          web = { web = { size = "t4g.small", subnet = aws_subnet.a.id } }
          all = merge(local.web, { job = { size = "m7g.large", subnet = aws_subnet.a.id } })
        }
        resource "aws_instance" "s" {
          for_each      = local.all
          instance_type = each.value.size
          subnet_id     = each.value.subnet
        }
        """
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    sizes = {
        r.address: r.attributes["instance_type"].value
        for r in stack.resources
        if r.type == "aws_instance"
    }
    assert sizes == {
        'aws_instance.s["web"]': "t4g.small",
        'aws_instance.s["job"]': "m7g.large",
    }
