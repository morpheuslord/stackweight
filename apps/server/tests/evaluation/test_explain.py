"""Plain reasons for unpriced items, from the engine's reason and the server's price status."""

import pytest

from stackweight_server.evaluation.explain import PriceStatus, explain_reason, provider_of

NOT_FOUND = "price_not_found: AmazonEC2 {instanceType=t3.medium} in ap-south-1"
PRICED = PriceStatus(active=frozenset({"aws", "azure"}))


@pytest.mark.parametrize(
    ("address", "provider"),
    [
        ("aws_instance.api[0]", "aws"),
        ('module.net.aws_lb.edge#node["a"]', "aws"),
        ("azurerm_linux_virtual_machine.vm", "azure"),
        ("google_compute_instance.vm", "gcp"),
        ("infra/prod:aws_lb.edge", "aws"),
        ("cloudformation.net/vpc.yaml:aws_vpc.Main", "aws"),
        ("cdk.aws_instance.Shop/Api/Server0", "aws"),
        ("adjustment.aws", "aws"),
        ("cloudflare_zone.shop", "cloudflare"),
        ("mongodbatlas_advanced_cluster.catalogue", "mongodbatlas"),
        ("adjustment.vercel", "vercel"),
        ("service.payments", "outside"),
        ("something.else", None),
    ],
)
def test_provider_of(address: str, provider: str | None) -> None:
    assert provider_of(address) == provider


@pytest.mark.parametrize(
    ("status", "address", "code", "message"),
    [
        (
            PriceStatus(),
            "aws_instance.a",
            "prices_not_downloaded",
            "AWS prices have not been downloaded yet.",
        ),
        (
            PriceStatus(downloading=frozenset({"aws"})),
            "aws_instance.a",
            "price_download_running",
            "AWS prices are still downloading. This updates by itself when they finish.",
        ),
        (
            PriceStatus(active=frozenset({"aws"}), regions=frozenset({"us-east-1"})),
            "aws_instance.a",
            "region_not_downloaded",
            "This server does not download prices for ap-south-1.",
        ),
        (
            PRICED,
            "aws_instance.a",
            "no_price_in_region",
            "AWS lists no price for this in ap-south-1.",
        ),
        (
            PriceStatus(active=frozenset({"aws"})),
            "google_compute_instance.a",
            "provider_needs_key",
            "Google Cloud prices need a free Cloud Billing API key, which this server does not "
            "have yet.",
        ),
        (
            PriceStatus(gcp_key=True),
            "google_compute_instance.a",
            "prices_not_downloaded",
            "Google Cloud prices have not been downloaded yet.",
        ),
    ],
)
def test_price_gaps(status: PriceStatus, address: str, code: str, message: str) -> None:
    note = explain_reason(NOT_FOUND, address, status)
    assert note is not None and note.code == code and note.message == message


def test_missing_usage_names_the_figures() -> None:
    reason = (
        "unknown_input: usage figure new_connections_per_s is not set for aws_lb.edge; "
        "usage figure active_connections is not set for aws_lb.edge"
    )
    note = explain_reason(reason, "aws_lb.edge", PRICED)
    assert note is not None and note.code == "usage_not_set"
    assert note.usage_keys == ["active_connections", "new_connections_per_s"]
    assert note.message == (
        "Needs a usage figure to be priced: active connections and new connections per s."
    )


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("unknown_input: known after apply: aws_subnet.a.id", "value_unknown"),
        ("region_unknown: region is not set", "region_unknown"),
        ("no_cost_model: the catalog has no cost model for aws_thing", "not_in_catalog"),
        ("unknown_type: aws_made_up", "not_in_catalog"),
        ("price_tiers: tiers overlap", "cannot_compute"),
        ("commitment_price_not_found: AmazonEC2 {} in eu-west-1", "no_price_in_region"),
    ],
)
def test_other_reasons(reason: str, code: str) -> None:
    note = explain_reason(reason, "aws_instance.a", PRICED)
    assert note is not None and note.code == code and note.message


def test_empty_reason_has_no_note() -> None:
    assert explain_reason("", "aws_instance.a", PRICED) is None


def test_explain_covers_items_and_resources_without_items() -> None:
    from decimal import Decimal

    from stackweight.estimate.model import Coverage, Estimate, LineItem, ResourceState, Totals
    from stackweight_server.evaluation.explain import explain

    item = LineItem(
        address="aws_instance.a",
        component_id="instance_hours",
        category="fixed",
        quantity=Decimal(730),
        unit="hour",
        unit_price_usd=None,
        monthly_usd=None,
        priced=False,
        reason=NOT_FOUND,
    )
    estimate = Estimate(
        line_items=[item],
        resource_states={
            "aws_instance.a": ResourceState.UNPRICED,
            "aws_thing.b": ResourceState.UNPRICED,
            "aws_vpc.c": ResourceState.FREE,
        },
        resource_reasons={
            "aws_instance.a": NOT_FOUND,
            "aws_thing.b": "no_cost_model: no cost model for aws_thing",
            "aws_vpc.c": "free: the catalog lists aws_vpc as free",
        },
        totals=Totals(total_usd=Decimal(0), by_provider={}, by_category={}, by_service={}),
        coverage=Coverage(counts=dict.fromkeys(ResourceState, 0), unpriced_reasons={}, score=0.0),
        snapshot_ids={},
    )
    notes = explain(estimate, PRICED)
    assert [(n.address, n.component_id, n.code) for n in notes] == [
        ("aws_instance.a", "instance_hours", "no_price_in_region"),
        ("aws_thing.b", None, "not_in_catalog"),
    ]


def test_a_price_nobody_publishes_says_where_to_give_it() -> None:
    reason = "not_published: there is no published price to read"
    outside = explain_reason(reason, "service.payments", PRICED)
    assert outside is not None and outside.code == "price_not_published"
    assert "monthly fee" in outside.message
    known = explain_reason(reason, "rediscloud_subscription.cache", PRICED)
    assert known is not None and known.message.startswith("Redis Cloud publishes no price")
    on_request = explain_reason(reason, "cloudflare_zone.shop", PRICED)
    assert on_request is not None and "only on request" in on_request.message


def test_a_service_that_stands_for_a_platform_names_that_platform() -> None:
    reason = "price_not_found: Supabase {price=pro_plan} in global"
    note = explain_reason(reason, "service.db", PRICED)
    assert note is not None and note.code == "prices_not_downloaded"
    assert note.message == "Supabase prices have not been downloaded yet."
    pulled = explain_reason(reason, "service.db", PriceStatus(active=frozenset({"supabase"})))
    assert pulled is not None and pulled.message == "Supabase lists no price for this."
