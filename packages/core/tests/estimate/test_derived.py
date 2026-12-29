"""Usage the estimate engine derives before pricing (stackweight.estimate.derived)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from support.estimating import SimpleGraph, resource
from support.fixture_snapshot import realistic_snapshot

from stackweight.catalog import Catalog
from stackweight.catalog.filters import cached_expression
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import (
    BACKUP_KEY,
    CHANGED_KEY,
    DAYS_PER_MONTH,
    DURATION_KEY,
    GROWTH_KEY,
    LCU_KEY,
    LOG_COMPRESSION_RATIO,
    SERVING_KEY,
    UsageContext,
    derive_usage,
)
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem, ResourceState
from stackweight.load.drivers import LoadInputs
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.edge import EDGE_GEOGRAPHY, check_viewers, edge_geography
from stackweight.pricing.snapshot_source import SnapshotPriceSource

GIB = 1024**3
CDN = "aws_cloudfront_distribution.web"
NOW = UsageContext()


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> EstimateEngine:
    path = realistic_snapshot(tmp_path_factory.mktemp("prices"))
    return EstimateEngine(Catalog.load_builtin(), SnapshotPriceSource.load([path]))


def _cdn_estimate(
    engine: EstimateEngine, figures: dict[str, float], context: UsageContext | None = None
) -> Estimate:
    graph = SimpleGraph([resource(CDN, region="ap-south-1")])
    return engine.estimate(graph, {CDN: figures}, PricingAdjustments(), context=context)


def _lines(estimate: Estimate) -> dict[str, LineItem]:
    return {li.component_id: li for li in estimate.line_items if li.address == CDN}


def test_data_sent_to_the_origin_is_priced_from_bytes_in(engine: EstimateEngine) -> None:
    lines = _lines(
        _cdn_estimate(
            engine,
            {
                "bytes_out_per_month": 100 * GIB,
                "requests_per_month": 1e6,
                "bytes_to_origin_per_month": 10 * GIB,
            },
        )
    )
    origin = lines["data_to_origin"]
    assert origin.priced and origin.quantity == Decimal(10)
    assert origin.monthly_usd == Decimal("1.6")
    assert set(lines) == {"data_out", "https_requests", "data_to_origin"}


def test_no_origin_line_without_uploads(engine: EstimateEngine) -> None:
    estimate = _cdn_estimate(engine, {"bytes_out_per_month": GIB, "requests_per_month": 10})
    assert set(_lines(estimate)) == {"data_out", "https_requests"}
    assert all(li.priced for li in estimate.line_items)


def test_viewers_elsewhere_are_priced_in_their_own_edge_geography(
    engine: EstimateEngine,
) -> None:
    context = UsageContext(viewers={"india": 0.4, "united_states": 0.6})
    figures = {
        "bytes_out_per_month": 100 * GIB,
        "requests_per_month": 1e6,
        "bytes_to_origin_per_month": 10 * GIB,
    }
    lines = _lines(_cdn_estimate(engine, figures, context))
    assert lines["data_out"].quantity == Decimal(40)
    assert lines["data_out_united_states"].quantity == Decimal(60)
    assert lines["data_out_united_states"].monthly_usd == Decimal("5.1")
    assert lines["https_requests_united_states"].quantity == Decimal(600000)
    assert lines["data_to_origin_united_states"].monthly_usd == Decimal("0.12")
    assert lines["data_to_origin"].quantity == Decimal(4)
    assert not [c for c in lines if c.endswith("_europe")]


def test_viewer_shares_fill_only_cdn_distributions() -> None:
    graph = SimpleGraph(
        [resource(CDN, region="ap-south-1"), resource("aws_s3_bucket.b", region="ap-south-1")]
    )
    out = derive_usage(graph, {}, UsageContext(viewers={"europe": 1.0})).usage
    assert out == {CDN: {"viewer_share_home": 0.0, "viewer_share_europe": 1.0}}


def test_viewer_mix_is_checked() -> None:
    assert check_viewers({"india": 0.5, "europe": 0.5}) == {"india": 0.5, "europe": 0.5}
    with pytest.raises(ValueError, match="add up to 1"):
        check_viewers({"india": 0.5})
    with pytest.raises(ValueError, match="unknown viewer geography 'mars'"):
        check_viewers({"mars": 1.0})
    with pytest.raises(ValueError, match="add up to 1"):
        LoadInputs(viewers={"europe": 0.7})


@pytest.mark.parametrize(
    "region",
    sorted({p + "1" for p, _ in EDGE_GEOGRAPHY} | {"ap-south-2", "cn-north-1", "il-central-1"}),
)
def test_the_cost_model_picks_the_home_geography_like_the_fetcher(region: str) -> None:
    model = Catalog.load_builtin().cost_model("aws_cloudfront_distribution")
    assert model is not None
    data_out = next(c for c in model.components if c.id == "data_out")
    template = data_out.price.filters["usagetype_prefix"]
    code = cached_expression(template.removeprefix("${").removesuffix("}-")).evaluate(
        {"region": region}
    )
    assert code == (edge_geography(region) or "none")


def test_stored_data_is_the_starting_figure_plus_growth_for_each_month() -> None:
    graph = SimpleGraph([resource("aws_s3_bucket.b"), resource("aws_dynamodb_table.t")])
    usage = {
        "aws_s3_bucket.b": {"stored_bytes": 900 * GIB, GROWTH_KEY: 50 * GIB},
        "aws_dynamodb_table.t": {GROWTH_KEY: 2 * GIB},
    }
    month1 = derive_usage(graph, usage, UsageContext()).usage
    # Half of the month's 50 GiB is there on average.
    assert month1["aws_s3_bucket.b"] == {"stored_bytes": 925 * GIB}
    assert month1["aws_dynamodb_table.t"] == {"stored_bytes": 1 * GIB}
    month12 = derive_usage(graph, usage, UsageContext(month=12)).usage
    assert month12["aws_s3_bucket.b"]["stored_bytes"] == 1475 * GIB


@pytest.mark.parametrize(
    ("retention", "month", "months_kept"),
    [
        # Kept longer than the month: from nothing to a month's worth, half of it on average.
        (0, 1, 0.5),
        (0, 6, 5.5),
        (365, 3, 2.5),
        # Kept half a month: it fills up for half of the first month and then stays full.
        (DAYS_PER_MONTH / 2, 1, 0.5 * 0.25 + 0.5 * 0.5),
        (DAYS_PER_MONTH / 2, 2, 0.5),
        # Kept a month and a half: the second month starts with one and ends with one and a half.
        (DAYS_PER_MONTH * 1.5, 2, 0.5 * 1.25 + 0.5 * 1.5),
        (30, 6, 30 / DAYS_PER_MONTH),
    ],
)
def test_log_storage_follows_retention_and_compression(
    retention: float, month: int, months_kept: float
) -> None:
    group = resource("aws_cloudwatch_log_group.api", attrs={"retention_in_days": retention})
    usage = {group.address: {"log_bytes_ingested_per_month": 10 * GIB}}
    derived = derive_usage(SimpleGraph([group]), usage, UsageContext(month=month))
    stored = derived.usage[group.address]["log_stored_bytes"]
    assert stored == pytest.approx(10 * GIB * months_kept * LOG_COMPRESSION_RATIO)
    assert derived.assumed == {(group.address, "log_stored_bytes")}


def test_a_given_log_figure_is_kept() -> None:
    group = resource("aws_cloudwatch_log_group.api", attrs={"retention_in_days": 30})
    usage = {group.address: {"log_bytes_ingested_per_month": GIB, "log_stored_bytes": 5.0}}
    derived = derive_usage(SimpleGraph([group]), usage, UsageContext())
    assert derived.usage[group.address]["log_stored_bytes"] == 5.0
    assert not derived.assumed


def test_backups_beyond_the_regions_free_allowance_are_shared_by_need() -> None:
    primary = resource(
        "aws_db_instance.primary",
        attrs={"allocated_storage": 100, "backup_retention_period": 7},
    )
    other = resource(
        "aws_db_instance.other", attrs={"allocated_storage": 50, "backup_retention_period": 14}
    )
    replica = resource(
        "aws_db_instance.replica",
        attrs={"allocated_storage": 100, "replicate_source_db": "primary"},
    )
    given = resource("aws_db_instance.given", attrs={"allocated_storage": 500})
    usage = {
        primary.address: {CHANGED_KEY: 30 * DAYS_PER_MONTH * GIB},  # 30 GiB a day
        other.address: {CHANGED_KEY: 10 * DAYS_PER_MONTH * GIB},
        given.address: {"backup_stored_bytes": 7.0},
    }
    derived = derive_usage(SimpleGraph([primary, other, replica, given]), usage, UsageContext())
    out = derived.usage
    # Needs: primary 100 + 7 x 30 = 310, other 50 + 14 x 10 = 190, replica none (no backups).
    # Free: 100 + 50 + 100 = 250 GiB of database storage; 500 - 250 = 250 GiB is charged.
    assert out[primary.address][BACKUP_KEY] == pytest.approx(250 * GIB * 310 / 500)
    assert out[other.address][BACKUP_KEY] == pytest.approx(250 * GIB * 190 / 500)
    assert out[replica.address][BACKUP_KEY] == 0.0
    assert out[given.address][BACKUP_KEY] == 7.0
    assert (given.address, BACKUP_KEY) not in derived.assumed


def test_backups_inside_the_allowance_cost_nothing() -> None:
    db = resource("aws_db_instance.db", attrs={"allocated_storage": 200})
    derived = derive_usage(SimpleGraph([db]), {}, UsageContext())
    assert derived.usage[db.address] == {BACKUP_KEY: 0.0}


def test_a_disk_that_has_grown_raises_the_free_backup_allowance() -> None:
    """Backups are free up to the storage provisioned, and that has grown from 100 to 121 GiB."""
    grown = resource(
        "aws_db_instance.grown",
        attrs={
            "allocated_storage": 100,
            "max_allocated_storage": 1000,
            "backup_retention_period": 0,
        },
    )
    other = resource(
        "aws_db_instance.other", attrs={"allocated_storage": 100, "backup_retention_period": 1}
    )
    given = {
        grown.address: {"stored_bytes": 100 * GIB},
        other.address: {CHANGED_KEY: (100 + 30) * DAYS_PER_MONTH * GIB},
    }
    usage = derive_usage(SimpleGraph([grown, other]), given, UsageContext()).usage
    # Needed: a copy of 100 and one day of 130. Free: 121 and 100.
    assert usage[other.address][BACKUP_KEY] == pytest.approx((230 - 221) * GIB)


def test_settings_written_as_text_count_as_numbers() -> None:
    def usage_of(days: object, gib: object) -> object:
        db = resource(
            "aws_db_instance.db", attrs={"allocated_storage": gib, "backup_retention_period": days}
        )
        given = {db.address: {CHANGED_KEY: 300 * GIB}}
        return derive_usage(SimpleGraph([db]), given, UsageContext()).usage

    assert usage_of("7", "100") == usage_of(7, 100)
    assert usage_of("0", "100")["aws_db_instance.db"][BACKUP_KEY] == 0.0


def test_assumed_derived_figures_mark_their_line_items(engine: EstimateEngine) -> None:
    group = resource(
        "aws_cloudwatch_log_group.api", attrs={"retention_in_days": 30}, region="ap-south-1"
    )
    estimate = engine.estimate(
        SimpleGraph([group]),
        {group.address: {"log_bytes_ingested_per_month": 10 * GIB}},
        PricingAdjustments(),
    )
    storage = next(li for li in estimate.line_items if li.component_id == "storage")
    assert storage.input_sources["usage.log_stored_bytes"] is Source.ASSUMED
    assert estimate.resource_states[group.address] is ResourceState.PRICED_WITH_ASSUMPTIONS


def test_function_duration_and_cloud_run_instance_time() -> None:
    fn = resource("aws_lambda_function.f")
    run = resource(
        "google_cloud_run_v2_service.r",
        attrs={"template": [{"max_instance_request_concurrency": 40}]},
    )
    usage = {
        fn.address: {"invocations_per_month": 1000.0, DURATION_KEY: 250_000.0},
        run.address: {"requests_per_month": 1000.0, SERVING_KEY: 2_000_000.0},
    }
    derived = derive_usage(SimpleGraph([fn, run]), usage, UsageContext())
    assert derived.usage[fn.address] == {"invocations_per_month": 1000.0, "avg_duration_ms": 250.0}
    # 2,000 seconds of requests, ten at once (a quarter of 40).
    assert derived.usage[run.address]["instance_seconds_per_month"] == pytest.approx(200.0)
    assert derived.assumed == {(run.address, "instance_seconds_per_month")}


def test_capacity_units_are_billed_hour_by_hour() -> None:
    lb = resource("aws_lb.edge", attrs={"load_balancer_type": "application"})
    # Load-driven: 730 GB a month is 1 GB an hour on average. Fixed: 3,000 connections (1 LCU).
    usage = {
        lb.address: {
            "bytes_processed_per_month": 730 * GIB,
            "active_connections": 3000.0,
            "new_connections_per_s": 0.0,
            "rule_evaluations_per_s": 0.0,
        }
    }
    fixed = frozenset({(lb.address, "active_connections")})
    profile = (3.0,) * 6 + (0.2,) * 18  # averages 0.9; padded below to average 1.0
    profile = (*profile[:-1], 24 - sum(profile[:-1]))
    flat = derive_usage(SimpleGraph([lb]), usage, UsageContext(fixed=fixed)).usage
    hourly = derive_usage(
        SimpleGraph([lb]), usage, UsageContext(time_profile=profile, fixed=fixed)
    ).usage
    # Flat: every hour is max(1 GB, 1 LCU of connections) = 1 LCU, 730 a month.
    assert flat[lb.address][LCU_KEY] == pytest.approx(730)
    # Hourly: six hours at 3 LCU, the quiet hours still pay for the connections.
    expected = sum(max(s, 1.0) for s in profile) * 730 / 24
    assert hourly[lb.address][LCU_KEY] == pytest.approx(expected)
    assert expected > 730


def test_new_connections_follow_requests_when_not_given() -> None:
    lb = resource("aws_lb.edge", attrs={"load_balancer_type": "application"})
    usage = {lb.address: {"requests_per_month": 1000.0 * 730 * 3600}}
    derived = derive_usage(SimpleGraph([lb]), usage, UsageContext())
    assert derived.usage[lb.address]["new_connections_per_s"] == pytest.approx(100.0)
    assert (lb.address, "new_connections_per_s") in derived.assumed


def test_rule_evaluations_count_the_rules_beyond_ten() -> None:
    lb = resource(
        "aws_lb.edge", attrs={"load_balancer_type": "application", "listener_rule_count": 60}
    )
    # 100 requests a second against 50 billed rules: 5 capacity units of 1,000 evaluations.
    usage = {
        lb.address: {
            "requests_per_month": 100.0 * 730 * 3600,
            "new_connections_per_s": 0.0,
            "active_connections": 0.0,
            "bytes_processed_per_month": 0.0,
        }
    }
    derived = derive_usage(SimpleGraph([lb]), usage, UsageContext())
    assert derived.usage[lb.address][LCU_KEY] == pytest.approx(5 * 730)


def test_capacity_units_follow_the_hours_of_the_month() -> None:
    lb = resource("aws_lb.inspect", attrs={"load_balancer_type": "gateway"})
    usage = {
        lb.address: {
            "bytes_processed_per_month": 720 * GIB,
            "active_connections": 120_000.0,
            "new_connections_per_s": 0.0,
        }
    }
    derived = derive_usage(SimpleGraph([lb]), usage, UsageContext(month_hours=720))
    # 120,000 connections are two units of a gateway load balancer, more than its 1 GB an hour.
    assert derived.usage[lb.address][LCU_KEY] == pytest.approx(2 * 720)


def test_a_cloud_nat_serves_the_machines_without_an_address() -> None:
    public = [{"network": "default", "access_config": [{}]}]
    nat = resource("google_compute_router_nat.out")
    stack = SimpleGraph(
        [
            nat,
            resource("google_compute_instance.private"),
            resource("google_compute_instance.public", attrs={"network_interface": public}),
            resource("google_compute_instance_group_manager.web", attrs={"target_size": 4}),
            resource(
                "google_container_node_pool.main",
                attrs={"node_count": 2, "node_locations": ["us-central1-a", "us-central1-b"]},
            ),
        ]
    )
    derived = derive_usage(stack, {}, UsageContext())
    assert derived.usage[nat.address]["vm_count"] == 1 + 4 + 2 * 2
    assert (nat.address, "vm_count") in derived.assumed
    given = derive_usage(stack, {nat.address: {"vm_count": 3.0}}, UsageContext())
    assert given.usage[nat.address]["vm_count"] == 3


def test_a_burstable_machine_is_assumed_to_stay_within_its_baseline() -> None:
    key = "cpu_credit_vcpu_hours_per_month"
    items = [
        resource("aws_instance.a", attrs={"instance_type": "t3.medium"}),
        resource("aws_instance.hot", attrs={"instance_type": "t4g.medium"}),
        resource("aws_instance.steady", attrs={"instance_type": "m5.large"}),
    ]
    given = {"aws_instance.hot": {key: 90.0}}
    derived = derive_usage(SimpleGraph(items), given, UsageContext())
    assert derived.usage == {"aws_instance.a": {key: 0.0}, "aws_instance.hot": {key: 90.0}}
    assert derived.assumed == {("aws_instance.a", key)}


def test_a_load_that_changes_no_charge_leaves_the_figures_of_servers_alone() -> None:
    # The points of a sweep price a resource again only when its figures change.
    group = {"instance_type": "t3.medium", "desired_capacity": 2}
    items = [
        resource("aws_autoscaling_group.web", attrs=group),
        resource("aws_instance.steady", attrs={"instance_type": "m5.large"}),
    ]

    def figures(cpu_ms: float) -> dict[str, float]:
        cpu = {item.address: {"cpu_ms_per_s": cpu_ms} for item in items}
        usage = derive_usage(SimpleGraph(items), cpu, UsageContext()).usage
        assert usage["aws_instance.steady"] == {}
        return dict(usage["aws_autoscaling_group.web"])

    # Two machines of two vCPUs each, 20% of which are theirs to keep: 0.8 vCPUs.
    assert figures(100) == figures(700) == {"cpu_credit_vcpu_hours_per_month": 0.0}
    assert figures(1800)["cpu_credit_vcpu_hours_per_month"] == pytest.approx(730)


@pytest.mark.parametrize(
    ("mix", "hours", "is_told"),
    [
        (None, 10.0, False),
        ({"on_demand_base_capacity": 2, "on_demand_percentage_above_base_capacity": 25}, 4.0, True),
        ({"on_demand_percentage_above_base_capacity": 0}, 0.0, True),
        ({"on_demand_base_capacity": 12, "on_demand_percentage_above_base_capacity": 0}, 10.0,
         False),
        ({"spot_allocation_strategy": "price-capacity-optimized"}, 10.0, False),
    ],
)  # fmt: skip
def test_a_mixed_group_pays_the_price_on_demand_for_that_share_only(
    engine: EstimateEngine, mix: dict[str, object] | None, hours: float, is_told: bool
) -> None:
    group: dict[str, object] = {
        "instance_type": "m6i.large", "operating_system": "Linux", "desired_capacity": 10,
        "min_size": 2, "root_volume_size": 8, "root_volume_type": "gp3",
    }  # fmt: skip
    if mix is not None:
        group["mixed_instances_policy"] = [{"instances_distribution": [mix]}]
    address = "aws_autoscaling_group.web"
    graph = SimpleGraph([resource(address, attrs=group, region="ap-south-1")])
    found = engine.estimate(graph, {}, PricingAdjustments())
    line = next(li for li in found.line_items if li.component_id == "instance_hours")
    assert float(line.quantity or 0) == pytest.approx(hours * 730)
    text = found.model_dump_json()
    assert ("runs on Spot capacity (instances_distribution)" in text) == is_told


LOGS = "log_bytes_ingested_per_month"


def test_a_function_that_is_never_called_runs_for_no_time_and_writes_no_logs() -> None:
    fn = resource("aws_lambda_function.f")
    usage = {fn.address: {"invocations_per_month": 0.0}}
    derived = derive_usage(SimpleGraph([fn]), usage, UsageContext())
    assert derived.usage[fn.address] == {
        "invocations_per_month": 0.0,
        "avg_duration_ms": 0.0,
        LOGS: 0.0,
    }
    assert not derived.assumed


def test_a_function_that_is_called_still_needs_its_run_time_and_its_logs() -> None:
    fn = resource("aws_lambda_function.f")
    usage = {fn.address: {"invocations_per_month": 10.0}}
    derived = derive_usage(SimpleGraph([fn]), usage, UsageContext())
    assert derived.usage[fn.address] == {"invocations_per_month": 10.0}


def _writers() -> list[tuple[Resource, Resource]]:
    """Return what writes logs with the group it writes to, for each way the code says so."""
    group = "aws_cloudwatch_log_group"
    return [
        (
            resource("aws_lambda_function.f", attrs={"function_name": "resize"}),
            resource(f"{group}.g", attrs={"name": "/aws/lambda/resize", "retention_in_days": 0}),
        ),
        (
            resource(
                "aws_lambda_function.f",
                attrs={"function_name": "resize", "logging_config": [{"log_group": "/shop/f"}]},
            ),
            resource(f"{group}.g", attrs={"name": "/shop/f", "retention_in_days": 0}),
        ),
        (
            resource(
                "module.net.aws_flow_log.vpc",
                attrs={
                    "log_destination": AttrValue(
                        value=f"${{{group}.g.arn}}",
                        source=Source.UNKNOWN,
                        reason=f"known after apply: {group}.g.arn",
                    )
                },
            ),
            resource(f"module.net.{group}.g", attrs={"name": "/vpc", "retention_in_days": 0}),
        ),
    ]


@pytest.mark.parametrize("pair", range(3))
def test_the_logs_of_a_group_are_not_asked_for_again_where_they_come_from(pair: int) -> None:
    source, group = _writers()[pair]
    derived = derive_usage(SimpleGraph([source, group]), {group.address: {LOGS: GIB}}, NOW)
    assert derived.usage[source.address][LOGS] == 0.0
    assert derived.usage[group.address][LOGS] == GIB


@pytest.mark.parametrize("pair", range(3))
def test_a_group_stores_the_logs_whose_source_has_the_figure(pair: int) -> None:
    source, group = _writers()[pair]
    derived = derive_usage(SimpleGraph([source, group]), {source.address: {LOGS: GIB}}, NOW)
    assert derived.usage[source.address][LOGS] == GIB
    found = derived.usage[group.address]
    # Its ingestion is paid once, at the source. That nothing else writes there is assumed.
    assert found[LOGS] == 0.0
    assert found["log_stored_bytes"] == pytest.approx(GIB * 0.5 * LOG_COMPRESSION_RATIO)
    assert derived.assumed == {(group.address, LOGS), (group.address, "log_stored_bytes")}


def test_a_group_with_a_source_that_has_no_figure_stays_unknown() -> None:
    group = resource("aws_cloudwatch_log_group.g", attrs={"name": "/shop"})
    known, other = (
        resource(f"aws_lambda_function.{n}", attrs={"logging_config": [{"log_group": "/shop"}]})
        for n in ("known", "other")
    )
    usage = {known.address: {LOGS: GIB}}
    derived = derive_usage(SimpleGraph([group, known, other]), usage, UsageContext())
    assert derived.usage == usage


def test_a_name_that_two_groups_have_links_neither() -> None:
    fn = resource("aws_lambda_function.f", attrs={"function_name": "f"})
    groups = [
        resource(f"aws_cloudwatch_log_group.{n}", attrs={"name": "/aws/lambda/f"}) for n in "ab"
    ]
    usage = {groups[0].address: {LOGS: GIB}}
    assert derive_usage(SimpleGraph([fn, *groups]), usage, NOW).usage == usage
