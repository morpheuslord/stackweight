from pathlib import Path

import pytest
from support.resources import make_resource

from stackweight.catalog import Catalog
from stackweight.catalog.expansions import (
    COST_CARRIED_BY_PARENT,
    apply_expansions,
    expansion_rule_for,
)
from stackweight.models.graph import EdgeKind
from stackweight.models.values import AttrValue, Source

FIXTURE = Path(__file__).parents[1] / "fixtures" / "catalog"
ZONES = {"eu-west-1": ["eu-west-1a", "eu-west-1b", "eu-west-1c"]}


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load_dir(FIXTURE)


def test_multi_az_db_adds_standby_in_other_zone(catalog: Catalog) -> None:
    db = make_resource(
        "aws_db_instance.main",
        {"multi_az": True, "instance_class": "db.t3.medium"},
        zone="eu-west-1a",
        network="aws_vpc.main",
    )
    two_zones = {"eu-west-1": ["eu-west-1a", "eu-west-1b"]}
    derived, edges = apply_expansions([db], catalog, two_zones)
    assert [r.address for r in derived] == ["aws_db_instance.main#standby"]
    standby = derived[0]
    assert standby.type == "aws_db_instance"
    assert standby.derived_from == "aws_db_instance.main"
    assert standby.placement.zone.value == "eu-west-1b"
    assert standby.placement.network_id.value == "aws_vpc.main"
    assert standby.placement.region.value == "eu-west-1"
    assert standby.attributes["instance_class"].value == "db.t3.medium"
    assert all(a.source is Source.DERIVED for a in standby.attributes.values())
    assert [(e.source, e.target, e.kind) for e in edges] == [
        ("aws_db_instance.main", "aws_db_instance.main#standby", EdgeKind.DERIVED)
    ]


def test_standby_zone_lists_candidates_when_several(catalog: Catalog) -> None:
    db = make_resource("aws_db_instance.main", {"multi_az": True}, zone="eu-west-1a")
    derived, _ = apply_expansions([db], catalog, ZONES)
    assert derived[0].placement.zone.value == ["eu-west-1b", "eu-west-1c"]


def test_standby_zone_unknown_without_other_zones(catalog: Catalog) -> None:
    db = make_resource("aws_db_instance.main", {"multi_az": True}, zone="eu-west-1a")
    derived, _ = apply_expansions([db], catalog, {"eu-west-1": ["eu-west-1a"]})
    zone = derived[0].placement.zone
    assert zone.is_unknown and zone.reason == "no other zone known in eu-west-1"


def test_standby_follows_a_parent_spanning_zones(catalog: Catalog) -> None:
    db = make_resource(
        "aws_db_instance.main", {"multi_az": True}, zone=["eu-west-1a", "eu-west-1b"]
    )
    derived, _ = apply_expansions([db], catalog, ZONES)
    assert derived[0].placement.zone.value == ["eu-west-1a", "eu-west-1b"]


def test_single_az_db_adds_nothing(catalog: Catalog) -> None:
    db = make_resource("aws_db_instance.main", {"multi_az": False}, zone="eu-west-1a")
    assert apply_expansions([db], catalog, ZONES) == ([], [])


def test_unknown_condition_adds_a_conditional_node(catalog: Catalog) -> None:
    flag = AttrValue.unknown("variable has no value: multi_az")
    db = make_resource("aws_db_instance.main", {"multi_az": flag}, zone="eu-west-1a")
    derived, _ = apply_expansions([db], catalog, ZONES)
    assert derived[0].conditional is True
    assert derived[0].attributes["multi_az"].is_unknown


def test_lb_adds_node_per_subnet_zone(catalog: Catalog) -> None:
    lb = make_resource(
        "aws_lb.api",
        {"load_balancer_type": "application"},
        zone=["eu-west-1a", "eu-west-1b"],
        subnet=["aws_subnet.public_a", "aws_subnet.public_b"],
    )
    derived, edges = apply_expansions([lb], catalog, ZONES)
    assert [r.address for r in derived] == [
        'aws_lb.api#node["eu-west-1a"]',
        'aws_lb.api#node["eu-west-1b"]',
    ]
    assert [r.placement.zone.value for r in derived] == ["eu-west-1a", "eu-west-1b"]
    assert all(r.placement.subnet_id.is_unknown for r in derived)
    assert {e.source for e in edges} == {"aws_lb.api"}
    assert len(edges) == 2


def test_lb_with_unknown_zones_gets_one_node(catalog: Catalog) -> None:
    lb = make_resource("aws_lb.api", {})
    derived, _ = apply_expansions([lb], catalog, ZONES)
    assert [r.address for r in derived] == ["aws_lb.api#node"]
    assert derived[0].placement.zone.is_unknown


def test_same_placement_copies_parent_zone(catalog: Catalog) -> None:
    vm = make_resource("aws_instance.api", {}, zone="eu-west-1a", subnet="aws_subnet.a")
    derived, _ = apply_expansions([vm], catalog, ZONES)
    volume = derived[0]
    assert volume.address == "aws_instance.api#root_volume"
    assert volume.type == "aws_ebs_volume"
    assert volume.placement.zone.value == "eu-west-1a"
    assert volume.placement.subnet_id.value == "aws_subnet.a"


def test_expansion_cost_parent_marks_derived_unpriced_by_design(catalog: Catalog) -> None:
    db = make_resource("aws_db_instance.main", {"multi_az": True}, zone="eu-west-1a")
    vm = make_resource("aws_instance.api", {}, zone="eu-west-1a")
    derived, _ = apply_expansions([db, vm], catalog, ZONES)
    standby, volume = derived
    rule = expansion_rule_for(standby, catalog)
    assert rule is not None and rule.cost == "parent"
    assert COST_CARRIED_BY_PARENT == "cost carried by parent"
    volume_rule = expansion_rule_for(volume, catalog)
    assert volume_rule is not None and volume_rule.cost == "self"
    assert expansion_rule_for(db, catalog) is None


def test_derived_and_data_resources_are_not_expanded(catalog: Catalog) -> None:
    already = make_resource(
        "aws_db_instance.x", {"multi_az": True}, derived_from="aws_db_instance.y"
    )
    data = make_resource("aws_instance.d", {}, mode="data")
    assert apply_expansions([already, data], catalog, ZONES) == ([], [])


def test_failing_condition_is_conditional(catalog: Catalog) -> None:
    # The condition reads attrs.multi_az through has(); a non-bool value fails the && test.
    db = make_resource("aws_db_instance.main", {"multi_az": "yes"}, zone="eu-west-1a")
    derived, _ = apply_expansions([db], catalog, ZONES)
    assert derived[0].conditional is True


def test_lb_nodes_take_the_subnet_in_each_zone(catalog: Catalog) -> None:
    subnets = [
        make_resource("aws_subnet.a", {}, zone="eu-west-1a"),
        make_resource("aws_subnet.b", {}, zone="eu-west-1b"),
        make_resource("aws_subnet.c", {}, zone="eu-west-1a"),
    ]
    lb = make_resource("aws_lb.api", {}, subnet=["aws_subnet.b", "aws_subnet.a", "aws_subnet.c"])
    derived, _ = apply_expansions([*subnets, lb], catalog, ZONES)
    assert [(r.placement.zone.value, r.placement.subnet_id.value) for r in derived] == [
        ("eu-west-1a", ["aws_subnet.a", "aws_subnet.c"]),
        ("eu-west-1b", "aws_subnet.b"),
    ]


def test_lb_nodes_fall_back_to_parent_zones_when_a_subnet_zone_is_unknown(
    catalog: Catalog,
) -> None:
    subnets = [
        make_resource("aws_subnet.a", {}),
        make_resource("aws_subnet.b", {}, zone="eu-west-1b"),
    ]
    lb = make_resource(
        "aws_lb.api", {}, zone=["eu-west-1a", "eu-west-1b"], subnet=["aws_subnet.a", "aws_subnet.b"]
    )
    derived, _ = apply_expansions([*subnets, lb], catalog, ZONES)
    assert [r.placement.zone.value for r in derived] == ["eu-west-1a", "eu-west-1b"]


def test_standby_needs_a_known_region(catalog: Catalog) -> None:
    db = make_resource("aws_db_instance.main", {"multi_az": True}, zone="z1", region=None)
    derived, _ = apply_expansions([db], catalog, ZONES)
    assert derived[0].placement.zone.reason == "region not known"
    unplaced = make_resource("aws_db_instance.other", {"multi_az": True})
    derived, _ = apply_expansions([unplaced], catalog, ZONES)
    assert derived[0].placement.zone.is_unknown
