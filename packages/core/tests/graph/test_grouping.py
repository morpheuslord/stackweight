from collections import Counter

from support.resources import make_resource, ref, stack_of

from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.graph.grouping import GroupNode, group_tree, security_group_hulls


def walk(nodes: list[GroupNode]) -> list[GroupNode]:
    out: list[GroupNode] = []
    for node in nodes:
        out.append(node)
        out.extend(walk(node.children))
    return out


def group_of(tree: list[GroupNode], address: str) -> GroupNode:
    (found,) = [g for g in walk(tree) if address in g.members]
    return found


def test_tree_nests_provider_region_network_zone_subnet(dating_graph: StackGraph) -> None:
    tree = group_tree(dating_graph)
    assert [(g.kind, g.label) for g in tree] == [("provider", "AWS")]
    (region,) = tree[0].children
    assert (region.kind, region.label) == ("region", "eu-west-1")
    network = next(g for g in region.children if g.kind == "network")
    assert network.label == "aws_vpc.main"
    zones = [g.label for g in network.children if g.kind == "zone"]
    assert zones == ["eu-west-1a", "eu-west-1b"]
    vm = group_of(tree, "aws_instance.api[0]")
    assert (vm.kind, vm.label) == ("subnet", "aws_subnet.private_a")
    assert vm.id.endswith("/zone:eu-west-1a/subnet:aws_subnet.private_a")


def test_alb_spans_zones_in_network_group(dating_graph: StackGraph) -> None:
    tree = group_tree(dating_graph)
    lb = group_of(tree, "aws_lb.api")
    assert (lb.kind, lb.label) == ("network", "aws_vpc.main")
    node = group_of(tree, 'aws_lb.api#node["eu-west-1a"]')
    assert (node.kind, node.label) == ("subnet", "aws_subnet.public_a")
    assert group_of(tree, "aws_db_instance.main").kind == "network"
    assert group_of(tree, "aws_vpc.main").kind == "network"
    assert group_of(tree, "aws_s3_bucket.media").kind == "region"


def test_security_group_hull_members(dating_graph: StackGraph) -> None:
    hulls = security_group_hulls(dating_graph)
    assert hulls["aws_security_group.api"] == [
        "aws_instance.api[0]",
        "aws_instance.api[1]",
        "aws_instance.api[2]",
    ]
    assert hulls["aws_security_group.alb"] == ["aws_lb.api"]
    assert hulls["aws_security_group.db"] == ["aws_db_instance.main"]


def test_free_types_still_in_tree(dating_graph: StackGraph) -> None:
    members = Counter(m for g in walk(group_tree(dating_graph)) for m in g.members)
    assert set(members) == set(dating_graph.resources)
    assert set(members.values()) == {1}
    assert group_of(group_tree(dating_graph), "aws_subnet.private_a").kind == "subnet"
    assert group_of(group_tree(dating_graph), "data.aws_ami.ubuntu").kind == "region"


def test_unknown_zone_grouped_under_unplaced(fixture_catalog: Catalog) -> None:
    vm = make_resource("aws_instance.lost", {}, network="aws_vpc.v")
    bucket = make_resource("aws_s3_bucket.b", {})
    graph = build_graph(stack_of([vm, bucket], []), fixture_catalog)
    tree = group_tree(graph)
    group = group_of(tree, "aws_instance.lost")
    assert group.id.endswith("/zone:unknown")
    assert (group.kind, group.label) == ("zone", "Zone not known")
    assert group_of(tree, "aws_s3_bucket.b").kind == "region"


def test_unknown_region_and_several_providers(fixture_catalog: Catalog) -> None:
    a = make_resource("aws_s3_bucket.b", {}, region=None)
    g = make_resource("google_storage_bucket.g", {}, provider="gcp", region="europe-west1")
    graph = build_graph(stack_of([a, g], []), fixture_catalog)
    tree = group_tree(graph)
    assert [n.label for n in tree] == ["AWS", "Google Cloud"]
    assert group_of(tree, "aws_s3_bucket.b").label == "Region not known"
    assert [n.id for n in tree] == ["provider:aws", "provider:gcp"]


def test_subnet_with_literal_id_and_zone_without_network(fixture_catalog: Catalog) -> None:
    vm = make_resource("aws_instance.a", {}, zone="eu-west-1a", subnet="subnet-0abc")
    other = make_resource("aws_instance.b", {}, zone="eu-west-1a")
    graph = build_graph(stack_of([vm, other], []), fixture_catalog)
    tree = group_tree(graph)
    subnet = group_of(tree, "aws_instance.a")
    assert (subnet.kind, subnet.label) == ("subnet", "subnet-0abc")
    zone = group_of(tree, "aws_instance.b")
    assert zone.kind == "zone" and "/network:" not in zone.id


def test_hulls_ignore_other_edges(fixture_catalog: Catalog) -> None:
    vm = make_resource("aws_instance.a", {})
    sg = make_resource("aws_security_group.s", {})
    graph = build_graph(
        stack_of([vm, sg], [ref(vm.address, sg.address, "vpc_security_group_ids")]),
        fixture_catalog,
    )
    assert security_group_hulls(graph) == {"aws_security_group.s": ["aws_instance.a"]}
