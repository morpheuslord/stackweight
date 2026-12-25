"""Attributes taken from the resources a resource refers to (``catalog/data/*/links.yaml``)."""

from support.resources import make_resource, ref, stack_of

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.models.values import AttrValue, Source, Unknown

CATALOG = Catalog.load_builtin()


def test_read_replica_takes_engine_and_storage_from_its_source() -> None:
    main = make_resource("aws_db_instance.main", {"engine": "postgres", "allocated_storage": 100})
    replica = make_resource("aws_db_instance.copy", {"instance_class": "db.t3.micro"})
    graph = build_graph(
        stack_of([main, replica], [ref(replica.address, main.address, "replicate_source_db")]),
        CATALOG,
    )
    got = graph.resources["aws_db_instance.copy"].attributes
    assert got["engine"].value == "postgres"
    assert got["engine"].source is Source.DERIVED
    assert got["allocated_storage"].value == 100


def test_replica_of_a_replica_is_followed() -> None:
    main = make_resource("aws_db_instance.a", {"engine": "mysql", "allocated_storage": 20})
    one = make_resource("aws_db_instance.b", {})
    two = make_resource("aws_db_instance.c", {})
    edges = [
        ref(two.address, one.address, "replicate_source_db"),
        ref(one.address, main.address, "replicate_source_db"),
    ]
    graph = build_graph(stack_of([two, one, main], edges), CATALOG)
    assert graph.resources["aws_db_instance.c"].attributes["engine"].value == "mysql"


def test_attribute_set_in_code_is_kept() -> None:
    main = make_resource("aws_db_instance.main", {"engine": "postgres", "allocated_storage": 100})
    replica = make_resource("aws_db_instance.copy", {"allocated_storage": 400})
    graph = build_graph(
        stack_of([main, replica], [ref(replica.address, main.address, "replicate_source_db")]),
        CATALOG,
    )
    assert graph.resources["aws_db_instance.copy"].attributes["allocated_storage"].value == 400


def test_unknown_on_the_target_stays_unknown_with_its_reason() -> None:
    pending = AttrValue.unknown("known after apply")
    main = make_resource("aws_db_instance.main", {"engine": pending})
    replica = make_resource("aws_db_instance.copy", {})
    graph = build_graph(
        stack_of([main, replica], [ref(replica.address, main.address, "replicate_source_db")]),
        CATALOG,
    )
    engine = graph.resources["aws_db_instance.copy"].attributes["engine"]
    assert isinstance(engine.value, Unknown) or engine.source is Source.UNKNOWN
    assert "aws_db_instance.main" in (engine.reason or "")


def test_a_block_taken_from_a_template_keeps_what_is_known_of_it() -> None:
    card = [{"network": "${google_compute_network.main.id}", "access_config": [{}]}]
    partly = AttrValue(value=card, source=Source.UNKNOWN, reason="known after apply")
    template = make_resource("google_compute_instance_template.t", {"network_interface": partly})
    group = make_resource("google_compute_instance_group_manager.g", {"target_size": 2})
    graph = build_graph(
        stack_of([template, group], [ref(group.address, template.address, "version")]), CATALOG
    )
    got = graph.resources[group.address].attributes["network_interface"]
    assert got.value == card
    assert got.is_unknown
    assert got.reason == "known after apply on google_compute_instance_template.t"


def test_a_forwarding_rule_knows_what_it_points_at() -> None:
    later = AttrValue.unknown("known after apply")
    targets = {
        "google_compute_target_http_proxy.web": ("balancer", Source.DERIVED),
        "google_compute_service_attachment.db": ("endpoint", Source.DERIVED),
        "google_compute_network.odd": ("balancer", Source.ASSUMED),
    }
    for address, (kind, source) in targets.items():
        rule = make_resource("google_compute_forwarding_rule.r", {"target": later})
        stack = stack_of([rule, make_resource(address, {})], [ref(rule.address, address, "target")])
        got = build_graph(stack, CATALOG).resources[rule.address].attributes["target_kind"]
        assert (got.value, got.source) == (kind, source)
