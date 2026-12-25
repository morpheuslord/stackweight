import json
from decimal import Decimal

import pytest
from support.estimating import (
    MemoryPrices,
    SimpleGraph,
    attr,
    component,
    cost_model,
    make_catalog,
    resource,
)
from support.fixture_snapshot import DATING_APP_STACK, DATING_APP_USAGE, dating_app_snapshot

from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import CostModel
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_usage
from stackweight.estimate.model import ResourceState, estimate_json
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.pricing.source import InstanceSpec

DATING_APP_PARSED = DATING_APP_STACK / "expected.parsed.json"
DATING_APP_GOLDEN = DATING_APP_STACK / "expected.estimate.json"

NO_ADJ = PricingAdjustments()

INSTANCE = cost_model(
    "aws_instance",
    component(
        "hours",
        "730",
        filters={"instanceType": "${attrs.instance_type}", "usagetype": "*BoxUsage*"},
        unit="Hrs",
    ),
)
BUCKET = cost_model(
    "aws_s3_bucket",
    component(
        "storage",
        "usage.storage_bytes / unit_bytes",
        service="AmazonS3",
        filters={"usagetype": "*TimedStorage-ByteHrs"},
        unit="GB-Mo",
        qty_unit="GB",
        unit_bytes=1073741824,
        usage_keys=["storage_bytes"],
    ),
)


def prices() -> MemoryPrices:
    return (
        MemoryPrices()
        .add("T9", "0.0416", instanceType="t9.fictional", usagetype="BoxUsage:t9.fictional")
        .add("M9", "0.2", instanceType="m9.fictional", usagetype="BoxUsage:m9.fictional")
        .add(
            "S3STD",
            "0.023",
            service="AmazonS3",
            unit="GB-Mo",
            tier_end="51200",
            usagetype="TimedStorage-ByteHrs",
        )
        .add(
            "S3STD",
            "0.022",
            service="AmazonS3",
            unit="GB-Mo",
            tier_start="51200",
            usagetype="TimedStorage-ByteHrs",
        )
    )


def run(items, *, models=(INSTANCE, BUCKET), usage=None, excluded=frozenset(), **catalog_kw):
    engine = EstimateEngine(make_catalog(models, **catalog_kw), prices())
    return engine.estimate(SimpleGraph(items), usage or {}, NO_ADJ, excluded=excluded)


def web(instance_type: str | AttrValue = "t9.fictional", **kw):
    return resource("aws_instance.web", attrs={"instance_type": instance_type}, **kw)


def test_priced_component_math():
    est = run([web()])
    (item,) = est.line_items
    assert item.priced
    assert item.quantity == Decimal(730)
    assert item.unit_price_usd == Decimal("0.0416")
    assert item.monthly_usd == Decimal("30.3680")
    assert item.price_skus == ["T9"]
    assert item.snapshot_id == "snap-aws"
    assert item.category == "fixed"
    assert item.input_sources == {"instance_type": Source.CODE}
    assert est.resource_states == {"aws_instance.web": ResourceState.PRICED}
    assert est.totals.total_usd == Decimal("30.3680")
    assert est.totals.by_provider == {"aws": Decimal("30.3680")}
    assert est.totals.by_service == {"AmazonEC2": Decimal("30.3680")}
    assert est.totals.by_category == {"fixed": Decimal("30.3680")}
    assert est.snapshot_ids == {"aws": "snap-aws"}


def test_usage_component_with_tiers():
    usage = {"aws_s3_bucket.logs": {"storage_bytes": 60_000 * 1073741824.0}}
    est = run([resource("aws_s3_bucket.logs")], usage=usage)
    (item,) = est.line_items
    assert item.category == "usage"
    assert item.quantity == Decimal("60000.0")
    expected = Decimal(51200) * Decimal("0.023") + Decimal(8800) * Decimal("0.022")
    assert item.monthly_usd == expected
    assert item.unit_price_usd == expected / Decimal("60000.0")
    assert item.input_sources == {"usage.storage_bytes": Source.USAGE}


def test_assumed_input_marks_resource_priced_with_assumptions():
    assumed = AttrValue(value="t9.fictional", source=Source.ASSUMED, reason="AMI not known")
    est = run([web(assumed)])
    assert est.resource_states["aws_instance.web"] is ResourceState.PRICED_WITH_ASSUMPTIONS
    assert est.line_items[0].input_sources == {"instance_type": Source.ASSUMED}


def test_unknown_quantity_unpriced_with_reason():
    est = run([resource("aws_s3_bucket.logs")])
    (item,) = est.line_items
    assert not item.priced
    assert item.monthly_usd is None
    assert item.reason == (
        "unknown_input: usage figure storage_bytes is not set for aws_s3_bucket.logs"
    )
    assert est.resource_states["aws_s3_bucket.logs"] is ResourceState.UNPRICED
    assert est.resource_reasons["aws_s3_bucket.logs"] == item.reason
    assert est.coverage.unpriced_reasons == {"unknown_input": 1}


def test_unknown_attribute_in_filter_unpriced():
    est = run([web(AttrValue.unknown("var.size has no value"))])
    (item,) = est.line_items
    assert item.reason == "unknown_input: var.size has no value"
    assert item.quantity == Decimal(730)


def test_unknown_usage_value_unpriced():
    usage = {"aws_s3_bucket.logs": {"storage_bytes": Unknown.of("load not evaluated")}}
    est = run([resource("aws_s3_bucket.logs")], usage=usage)
    assert est.line_items[0].reason == "unknown_input: load not evaluated"


def test_no_cost_model_unpriced():
    est = run([resource("aws_mystery.thing")])
    assert est.line_items == []
    assert est.resource_states["aws_mystery.thing"] is ResourceState.UNPRICED
    assert est.resource_reasons["aws_mystery.thing"] == "no_cost_model: aws_mystery"
    assert est.coverage.unpriced_reasons == {"no_cost_model": 1}


def test_free_type_state_free():
    est = run([resource("aws_vpc.main")], free=["aws_vpc"])
    assert est.resource_states["aws_vpc.main"] is ResourceState.FREE
    assert est.resource_reasons["aws_vpc.main"] == "free: the catalog lists aws_vpc as free"
    assert est.line_items == []


def test_excluded_resource_zero_and_state_excluded():
    est = run([web()], excluded=frozenset({"aws_instance.web"}))
    assert est.resource_states["aws_instance.web"] is ResourceState.EXCLUDED
    assert est.line_items == []
    assert est.totals.total_usd == 0
    assert est.coverage.score == 1.0


def test_component_when_false_skipped():
    model = cost_model(
        "aws_instance",
        component("hours", "730", filters={"instanceType": "${attrs.instance_type}"}),
        component(
            "detailed_monitoring",
            "7",
            service="AmazonCloudWatch",
            filters={"usagetype": "*Metrics"},
            when="attrs.monitoring == true",
        ),
    )
    item = resource(
        "aws_instance.web", attrs={"instance_type": "t9.fictional", "monitoring": False}
    )
    est = run([item], models=[model])
    assert [i.component_id for i in est.line_items] == ["hours"]


def test_component_when_unknown_unpriced():
    model = cost_model(
        "aws_instance",
        component("hours", "730", filters={"usagetype": "*BoxUsage*"}, when="attrs.monitoring"),
    )
    item = resource(
        "aws_instance.web", attrs={"monitoring": AttrValue.unknown("var.monitoring unset")}
    )
    est = run([item], models=[model])
    assert est.line_items[0].reason == "unknown_input: var.monitoring unset"


def test_price_not_found_names_filters_and_region():
    est = run([web("q9.none")])
    assert est.line_items[0].reason == (
        "price_not_found: AmazonEC2 {instanceType=q9.none, usagetype=*BoxUsage*} in us-east-1"
    )
    assert est.line_items[0].quantity == Decimal(730)


def test_no_cross_region_price():
    est = run([web(region="ap-south-2")])
    assert est.line_items[0].reason is not None
    assert est.line_items[0].reason.startswith("price_not_found")
    assert est.line_items[0].reason.endswith("in ap-south-2")


def test_region_unknown_unpriced():
    est = run([web(region=None)])
    assert est.line_items[0].reason == "region_unknown: region not set"


@pytest.mark.parametrize(
    ("quantity", "reason"),
    [
        ("-1", "invalid_quantity: quantity is -1"),
        ("'many'", "invalid_quantity: quantity is 'many'"),
        ("attrs.missing * 2", "unknown_input: missing is not set in the code"),
    ],
)
def test_bad_quantity_unpriced(quantity, reason):
    model = cost_model("aws_instance", component("hours", quantity))
    est = run([web()], models=[model])
    assert est.line_items[0].reason is not None
    assert est.line_items[0].reason.startswith(reason)


def test_tiers_that_end_early_unpriced():
    p = MemoryPrices().add("X", "1", unit="GB", tier_end="10", usagetype="Out")
    model = cost_model(
        "aws_instance", component("out", "20", filters={"usagetype": "Out"}, unit="GB")
    )
    est = EstimateEngine(make_catalog([model]), p).estimate(SimpleGraph([web()]), {}, NO_ADJ)
    assert est.line_items[0].reason is not None
    assert est.line_items[0].reason.startswith("price_tiers")


def test_alternatives_recorded():
    p = (
        MemoryPrices()
        .add("A", "0.5", usagetype="BoxUsage:x", instanceType="x")
        .add("B", "0.4", usagetype="EU-BoxUsage:x", instanceType="x")
    )
    model = cost_model(
        "aws_instance", component("hours", "1", filters={"usagetype": "*BoxUsage:x"})
    )
    est = EstimateEngine(make_catalog([model]), p).estimate(SimpleGraph([web()]), {}, NO_ADJ)
    assert est.line_items[0].price_skus == ["B"]
    assert est.line_items[0].alternatives == ["A"]


def test_spec_available_to_quantity():
    model = cost_model(
        "aws_instance",
        component("vcpu_hours", "spec.vcpu * 730.0", filters={"usagetype": "*BoxUsage*"}),
    )
    p = prices()
    p.specs[("aws", "t9.fictional", "us-east-1")] = InstanceSpec(
        vcpu=2, memory_gib=4, network_gbps=None, ebs_mbps=None
    )
    est = EstimateEngine(make_catalog([model]), p).estimate(SimpleGraph([web()]), {}, NO_ADJ)
    assert est.line_items[0].quantity == Decimal("1460.0")
    unknown = EstimateEngine(make_catalog([model]), p).estimate(
        SimpleGraph([web("m9.fictional")]), {}, NO_ADJ
    )
    assert unknown.line_items[0].reason == (
        "unknown_input: no published size for m9.fictional in us-east-1"
    )


def test_spec_without_machine_type_or_region():
    model = cost_model("aws_nat_gateway", component("x", "spec.vcpu"))
    est = run([resource("aws_nat_gateway.a")], models=[model])
    assert est.line_items[0].reason == "unknown_input: aws_nat_gateway names no machine type"
    model = cost_model("aws_instance", component("x", "spec.vcpu"))
    est = run([web(region=None)], models=[model])
    assert est.line_items[0].reason == "unknown_input: region not set"


def test_gcp_cloud_sql_tier_names_the_machine_type():
    model = cost_model(
        "google_sql_database_instance",
        component("vcpu_hours", "spec.vcpu * 730.0", filters={"usagetype": "*BoxUsage*"}),
    )
    p = prices()
    p.specs[("gcp", "db-custom-2-7680", "us-east-1")] = InstanceSpec(
        vcpu=2, memory_gib=7.5, network_gbps=None, ebs_mbps=None
    )
    sql = resource(
        "google_sql_database_instance.main",
        attrs={"settings": [{"tier": "db-custom-2-7680", "disk_size": 10}]},
    )
    est = EstimateEngine(make_catalog([model]), p).estimate(SimpleGraph([sql]), {}, NO_ADJ)
    assert est.line_items[0].quantity == Decimal("1460.0")


@pytest.mark.parametrize(
    ("attrs", "reason"),
    [
        ({"settings": []}, "google_sql_database_instance names no machine type"),
        ({"settings": [{"disk_size": 10}]}, "google_sql_database_instance names no machine type"),
        ({"settings": [{"tier": 7}]}, "google_sql_database_instance names no machine type"),
        ({"settings": "not a block"}, "google_sql_database_instance names no machine type"),
        (
            {"settings": attr(None, Source.UNKNOWN, "settings come from a variable")},
            "settings come from a variable",
        ),
        (
            {"settings": [{"tier": "db-custom-9-9999"}]},
            "no published size for db-custom-9-9999 in us-east-1",
        ),
    ],
)
def test_gcp_cloud_sql_tier_missing_or_unknown(attrs, reason):
    model = cost_model("google_sql_database_instance", component("x", "spec.vcpu"))
    sql = resource("google_sql_database_instance.main", attrs=attrs)
    est = run([sql], models=[model])
    assert est.line_items[0].reason == f"unknown_input: {reason}"


def test_machine_type_attribute_wins_over_tier():
    from stackweight.estimate.machine import machine_type_name

    attrs = {"machine_type": "n2-standard-2", "settings": [{"tier": "db-custom-2-7680"}]}
    assert machine_type_name("gcp", attrs) == "n2-standard-2"
    assert machine_type_name("gcp", {"settings": [{"tier": "db-custom-2-7680"}]}) == (
        "db-custom-2-7680"
    )
    assert machine_type_name("gcp", {}) is None
    assert machine_type_name("oracle", {"machine_type": "x"}) is None


def test_dotted_default_merged_into_block():
    model = cost_model(
        "aws_instance",
        component(
            "root",
            "attrs.root_block_device[0].volume_size",
            filters={"usagetype": "*BoxUsage*"},
        ),
    )
    item = resource(
        "aws_instance.web",
        attrs={"root_block_device.volume_size": attr(8, Source.DEFAULT)},
    )
    est = run([item], models=[model])
    assert est.line_items[0].quantity == Decimal("8.0")
    assert est.line_items[0].input_sources == {"root_block_device.volume_size": Source.DEFAULT}


def test_derived_node_with_parent_cost_is_free():
    parent = resource("aws_db_instance.main", attrs={"multi_az": True})
    standby = resource("aws_db_instance.main#standby", derived_from="aws_db_instance.main")
    model = cost_model("aws_db_instance", component("hours", "730"))
    est = run(
        [parent, standby],
        models=[model],
        expansions=[
            {
                "id": "aws.rds_standby",
                "type": "aws_db_instance",
                "when": "attrs.multi_az",
                "derived_type": "aws_db_instance",
                "name_suffix": "standby",
            }
        ],
    )
    assert est.resource_states["aws_db_instance.main#standby"] is ResourceState.FREE
    assert est.resource_reasons["aws_db_instance.main#standby"] == (
        "cost carried by parent aws_db_instance.main"
    )
    assert [i.address for i in est.line_items] == ["aws_db_instance.main"]


LB_NODES = {
    "id": "aws.lb_nodes",
    "type": "aws_lb",
    "when": "true",
    "derived_type": "aws_lb",
    "name_suffix": "node",
    "placement": "per_subnet_zone",
}


def test_per_zone_derived_node_with_parent_cost_is_free():
    lb = resource("aws_lb.api")
    node = resource('aws_lb.api#node["us-east-1a"]', "aws_lb", derived_from="aws_lb.api")
    model = cost_model("aws_lb", component("hours", "730"))
    est = run([lb, node], models=[model], expansions=[LB_NODES])
    assert est.resource_states['aws_lb.api#node["us-east-1a"]'] is ResourceState.FREE
    assert [i.address for i in est.line_items] == ["aws_lb.api"]


def test_derived_node_with_own_cost_is_priced():
    parent = resource("aws_instance.web", attrs={"instance_type": "t9.fictional"})
    disk = resource("aws_instance.web#root", "aws_ebs_volume", derived_from="aws_instance.web")
    volume = cost_model(
        "aws_ebs_volume", component("gb", "8", filters={"usagetype": "*BoxUsage:t9*"})
    )
    est = run(
        [parent, disk],
        models=[INSTANCE, volume],
        expansions=[
            {
                "id": "aws.root",
                "type": "aws_instance",
                "when": "true",
                "derived_type": "aws_ebs_volume",
                "name_suffix": "root",
                "cost": "self",
            }
        ],
    )
    assert est.resource_states["aws_instance.web#root"] is ResourceState.PRICED


def test_derived_node_with_missing_parent_priced_normally():
    orphan = resource("aws_instance.web#x", "aws_instance", derived_from="aws_instance.gone")
    est = run([orphan], models=[cost_model("aws_instance", component("h", "1"))])
    assert est.resource_states["aws_instance.web#x"] is ResourceState.PRICED


def test_data_sources_left_out():
    est = run([resource("aws_ami.base", mode="data")])
    assert est.resource_states == {}
    assert est.coverage.score == 1.0


def test_coverage_score_formula():
    items = [
        web(),
        web(AttrValue(value="t9.fictional", source=Source.ASSUMED, reason="r")).model_copy(
            update={"address": "aws_instance.b"}
        ),
        resource("aws_vpc.main"),
        resource("aws_mystery.x"),
        resource("aws_mystery.y"),
        web().model_copy(update={"address": "aws_instance.off"}),
    ]
    est = run(items, free=["aws_vpc"], excluded=frozenset({"aws_instance.off"}))
    counts = est.coverage.counts
    assert counts == {
        ResourceState.PRICED: 1,
        ResourceState.PRICED_WITH_ASSUMPTIONS: 1,
        ResourceState.FREE: 1,
        ResourceState.EXCLUDED: 1,
        ResourceState.UNPRICED: 2,
    }
    assert est.coverage.score == pytest.approx(3 / 5)
    assert est.coverage.unpriced_reasons == {"no_cost_model": 2}


def test_line_items_sorted():
    items = [web().model_copy(update={"address": "aws_instance.z"}), web()]
    est = run(items)
    assert [i.address for i in est.line_items] == ["aws_instance.web", "aws_instance.z"]


def test_deterministic_output():
    items = [web(), resource("aws_s3_bucket.logs"), resource("aws_vpc.main")]
    usage = {"aws_s3_bucket.logs": {"storage_bytes": 5e9}}
    first = run(items, usage=usage, free=["aws_vpc"])
    second = run(list(reversed(items)), usage=usage, free=["aws_vpc"])

    def canonical(e):
        return json.dumps(e.model_dump(mode="json"), sort_keys=True)

    assert canonical(first) == canonical(second)


def test_golden_dating_app_estimate(tmp_path, request):
    """The dating-app stack, priced with the fixture snapshot, matches the reviewed golden.

    Regenerate with ``pytest --update-golden`` and review every changed line against the
    fixture prices and usage.
    """
    catalog = Catalog.load_builtin()
    stack = ParsedStack.model_validate_json(DATING_APP_PARSED.read_bytes())
    prices = SnapshotPriceSource.load([dating_app_snapshot(tmp_path)])
    usage = load_usage(DATING_APP_USAGE.read_text(encoding="utf-8"))
    est = EstimateEngine(catalog, prices).estimate(build_graph(stack, catalog), usage, NO_ADJ)
    if request.config.getoption("--update-golden"):
        DATING_APP_GOLDEN.write_text(estimate_json(est), encoding="utf-8")
    assert estimate_json(est) == DATING_APP_GOLDEN.read_text(encoding="utf-8")


def test_free_allowances_switch_on_the_dating_app(tmp_path):
    """With allowances on, each one is a negative line and the total drops by exactly that."""
    catalog = Catalog.load_builtin()
    stack = ParsedStack.model_validate_json(DATING_APP_PARSED.read_bytes())
    prices = SnapshotPriceSource.load([dating_app_snapshot(tmp_path)])
    usage = load_usage(DATING_APP_USAGE.read_text(encoding="utf-8"))
    engine = EstimateEngine(catalog, prices)
    graph = build_graph(stack, catalog)
    on = engine.estimate(graph, usage, NO_ADJ)
    off = engine.estimate(graph, usage, PricingAdjustments(free_allowances=False))
    free = [i for i in on.line_items if i.component_id == "adjustment:free_allowance"]
    assert {i.rule_id for i in free} >= {"aws.free.cloudfront_data_out"}
    assert all(i.monthly_usd is not None and i.monthly_usd < 0 for i in free)
    assert not any(i.component_id == "adjustment:free_allowance" for i in off.line_items)
    saved = sum((i.monthly_usd or Decimal(0) for i in free), Decimal(0))
    assert on.totals.total_usd == off.totals.total_usd + saved
    assert on.range_usd is not None and off.range_usd is not None
    assert on.range_usd[1] < off.range_usd[1]


def test_estimate_reports_resources_priced():
    engine = EstimateEngine(make_catalog((INSTANCE, BUCKET)), prices())
    items = [
        resource(f"aws_instance.web{i}", attrs={"instance_type": "t9.fictional"}) for i in range(3)
    ]
    calls: list[tuple[int, int]] = []
    est = engine.estimate(
        SimpleGraph(items), {}, NO_ADJ, on_resource=lambda done, total: calls.append((done, total))
    )
    assert calls == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert len(est.line_items) == 3


def test_table_looks_up_a_size_and_names_what_it_does_not_list():
    model = cost_model(
        "aws_instance", component("hours", "tables.units[attrs.instance_type] * 730")
    ).model_copy(update={"tables": {"units": {"t9.fictional": 2.0}}})
    (priced,) = run([web()], models=[model]).line_items
    assert priced.quantity == Decimal(1460)
    (missing,) = run([web("m9.fictional")], models=[model]).line_items
    assert missing.reason == "unknown_input: the catalog does not list 'm9.fictional'"


def test_gap_says_why_there_is_no_price():
    model = CostModel.model_validate(
        {
            "type": "aws_instance",
            "provider": "aws",
            "references": ["https://aws.amazon.com/ec2/pricing/"],
            "components": [],
            "gaps": [
                {
                    "id": "spot",
                    "when": "attrs.instance_type == 't9.fictional'",
                    "reason": "Spot prices change with demand",
                }
            ],
        }
    )
    est = run([web()], models=[model])
    (item,) = est.line_items
    assert item.reason == "no_cost_model: Spot prices change with demand"
    assert item.monthly_usd is None
    assert est.resource_states == {"aws_instance.web": ResourceState.UNPRICED}
