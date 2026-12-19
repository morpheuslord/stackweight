from support.resources import make_resource, ref, stack_of

from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.models.graph import EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Source


def test_instances_placed_in_subnet_zone(dating_graph: StackGraph) -> None:
    assert dating_graph.zone_of("aws_instance.api[0]") == "eu-west-1a"
    assert dating_graph.zone_of("aws_instance.api[1]") == "eu-west-1b"
    assert dating_graph.region_of("aws_instance.api[0]") == "eu-west-1"


def test_zone_resolved_through_placement_edges(fixture_catalog: Catalog) -> None:
    pending = AttrValue.unknown("known after apply: aws_subnet.a.id")
    subnet = make_resource("aws_subnet.a", {"availability_zone": "eu-west-1c"})
    vm = make_resource("aws_instance.web", {"subnet_id": pending})
    graph = build_graph(
        stack_of([vm, subnet], [ref(vm.address, subnet.address, "subnet_id")]), fixture_catalog
    )
    assert graph.zone_of("aws_instance.web") == "eu-west-1c"
    zone = graph.resources["aws_instance.web"].placement.zone
    assert zone.source is Source.DERIVED
    assert graph.resources["aws_instance.web#root_volume"].placement.zone.value == "eu-west-1c"


def test_zone_resolved_through_a_chain(fixture_catalog: Catalog) -> None:
    a = make_resource("aws_subnet.a", {"availability_zone": "eu-west-1a"}, network="aws_vpc.v")
    b = make_resource("aws_subnet.b", {}, zone="eu-west-1b", network="aws_vpc.v")
    group = make_resource("aws_db_subnet_group.g", {"subnet_ids": AttrValue.unknown("later")})
    db = make_resource("aws_db_instance.d", {"db_subnet_group_name": "g"})
    edges = [
        ref(db.address, group.address, "db_subnet_group_name"),
        ref(group.address, a.address, "subnet_ids"),
        ref(group.address, b.address, "subnet_ids"),
    ]
    graph = build_graph(stack_of([db, group, a, b], edges), fixture_catalog)
    assert graph.resources["aws_db_subnet_group.g"].placement.zone.value == [
        "eu-west-1a",
        "eu-west-1b",
    ]
    assert graph.resources["aws_db_instance.d"].placement.zone.value == [
        "eu-west-1a",
        "eu-west-1b",
    ]
    assert graph.resources["aws_db_instance.d"].placement.network_id.value == "aws_vpc.v"
    assert graph.zone_of("aws_db_instance.d") is None
    assert graph.zones_of("aws_db_instance.d") == ["eu-west-1a", "eu-west-1b"]


def test_zone_stays_unknown_when_a_target_zone_is_unknown(fixture_catalog: Catalog) -> None:
    subnet = make_resource("aws_subnet.a", {})
    vm = make_resource("aws_instance.web", {})
    graph = build_graph(
        stack_of([vm, subnet], [ref(vm.address, subnet.address, "subnet_id")]), fixture_catalog
    )
    assert graph.zone_of("aws_instance.web") is None
    assert graph.resources["aws_instance.web"].placement.zone.is_unknown


def test_edge_rules_add_typed_edges(dating_graph: StackGraph) -> None:
    kinds = {(e.target, e.kind) for e in dating_graph.edges if e.source == "aws_instance.api[0]"}
    assert ("aws_security_group.api", EdgeKind.SECURITY_GROUP) in kinds
    assert ("aws_subnet.private_a", EdgeKind.PLACEMENT) in kinds
    assert ("aws_subnet.private_a", EdgeKind.REFERENCE) in kinds
    assert dating_graph.neighbours("aws_instance.api[0]", EdgeKind.SECURITY_GROUP) == [
        "aws_security_group.api"
    ]
    assert "aws_instance.api[0]" in dating_graph.neighbours("aws_security_group.api")


def test_defaults_and_expansions_applied(dating_graph: StackGraph) -> None:
    vm = dating_graph.resources["aws_instance.api[0]"]
    assert vm.attributes["tenancy"].source is Source.DEFAULT
    standby = dating_graph.resources["aws_db_instance.main#standby"]
    assert standby.derived_from == "aws_db_instance.main"
    assert standby.placement.zone.value == ["eu-west-1a", "eu-west-1b"]
    nodes = [a for a in dating_graph.resources if a.startswith("aws_lb.api#node")]
    assert nodes == ['aws_lb.api#node["eu-west-1a"]', 'aws_lb.api#node["eu-west-1b"]']
    assert dating_graph.resources[nodes[0]].placement.subnet_id.value == "aws_subnet.public_a"
    assert dating_graph.neighbours("aws_lb.api", EdgeKind.DERIVED) == nodes


def test_graph_is_deterministic(dating_stack: ParsedStack, fixture_catalog: Catalog) -> None:
    first = build_graph(dating_stack, fixture_catalog)
    second = build_graph(dating_stack, fixture_catalog)
    assert first.model_dump_json() == second.model_dump_json()
    assert list(first.resources) == sorted(first.resources)


def test_lookups_on_unknown_address(dating_graph: StackGraph) -> None:
    assert dating_graph.zone_of("nope") is None
    assert dating_graph.region_of("nope") is None
    assert dating_graph.zones_of("nope") == []
    assert dating_graph.neighbours("nope") == []


def test_region_of_unknown_region(fixture_catalog: Catalog) -> None:
    graph = build_graph(
        stack_of([make_resource("aws_s3_bucket.b", {}, region=None)], []), fixture_catalog
    )
    assert graph.region_of("aws_s3_bucket.b") is None
