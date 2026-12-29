from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_prices import FixturePriceSource

from stackweight.pricing.matcher import TierError, filters_match, select_price, tiered_cost
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery
from stackweight.providers import region_code

FIXTURES = Path(__file__).parent.parent / "fixtures" / "pricing"


@pytest.fixture
def fixture_prices() -> FixturePriceSource:
    return FixturePriceSource(FIXTURES)


def point(sku: str, price: str, unit: str = "Hrs", **attrs: str) -> PricePoint:
    return PricePoint(
        sku=sku, usd_per_unit=Decimal(price), unit=unit, attributes=attrs, snapshot_id="s1"
    )


def test_exact_filter_match():
    candidates = [
        point("a", "0.10", instanceType="m5.large", operatingSystem="Linux"),
        point("b", "0.20", instanceType="m5.large", operatingSystem="Windows"),
    ]
    sel = PriceSelector(
        service="AmazonEC2", filters={"instanceType": "m5.large", "operatingSystem": "Linux"}
    )
    picked = select_price(candidates, sel)
    assert picked is not None
    assert [t.sku for t in picked.tiers] == ["a"]
    assert picked.alternatives == []


def test_no_filter_match_returns_none():
    sel = PriceSelector(service="AmazonEC2", filters={"instanceType": "m6.large"})
    assert select_price([point("a", "0.1", instanceType="m5.large")], sel) is None


def test_suffix_and_prefix_filters():
    attrs = {"usagetype": "USE1-NatGateway-Hours"}
    assert filters_match(attrs, {"usagetype_suffix": "NatGateway-Hours"})
    assert filters_match(attrs, {"usagetype_prefix": "USE1-"})
    assert not filters_match(attrs, {"usagetype_suffix": "NatGateway-Bytes"})
    assert not filters_match(attrs, {"missing": "x"})
    # an attribute literally named with an operator suffix is matched exactly first
    assert filters_match({"name_suffix": "a"}, {"name_suffix": "a"})


def test_tie_break_lowest_value():
    candidates = [
        point("big", "0.30", memory="16", vcpu="4"),
        point("small", "0.20", memory="8", vcpu="4"),
        point("smaller-cpu", "0.25", memory="8", vcpu="2"),
    ]
    sel = PriceSelector(service="s", filters={}, tie_break=["memory", "vcpu"])
    picked = select_price(candidates, sel)
    assert picked is not None
    assert picked.tiers[0].sku == "smaller-cpu"


def test_tie_break_numeric_not_lexical():
    candidates = [point("ten", "1", size="10"), point("nine", "1", size="9")]
    picked = select_price(candidates, PriceSelector(service="s", filters={}, tie_break=["size"]))
    assert picked is not None
    assert picked.tiers[0].sku == "nine"


def test_tie_break_missing_attribute_sorts_last():
    candidates = [point("none", "0.01"), point("has", "1", size="9")]
    picked = select_price(candidates, PriceSelector(service="s", filters={}, tie_break=["size"]))
    assert picked is not None
    assert picked.tiers[0].sku == "has"


def test_alternatives_recorded():
    candidates = [point("b", "0.2"), point("a", "0.2"), point("c", "0.1")]
    picked = select_price(candidates, PriceSelector(service="s", filters={}))
    assert picked is not None
    # no tie-break: the lowest first-tier price wins, then the SKU in order
    assert picked.tiers[0].sku == "c"
    assert picked.alternatives == ["a", "b"]


def test_unit_mismatch_rejected():
    candidates = [point("a", "0.1", unit="GB-Mo")]
    assert select_price(candidates, PriceSelector(service="s", filters={}, unit="Hrs")) is None
    picked = select_price(candidates, PriceSelector(service="s", filters={}, unit="GB-Mo"))
    assert picked is not None


def test_tiers_grouped_by_sku():
    tiers = [
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("0.085"),
            unit="GB",
            tier_start=Decimal(10240),
            attributes={},
            snapshot_id="s",
        ),
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("0.09"),
            unit="GB",
            tier_end=Decimal(10240),
            attributes={},
            snapshot_id="s",
        ),
    ]
    picked = select_price(tiers, PriceSelector(service="s", filters={}))
    assert picked is not None
    assert [t.tier_start for t in picked.tiers] == [0, 10240]
    assert picked.alternatives == []


def test_tiers_with_open_ends_take_next_start():
    tiers = [
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("2"),
            unit="GB",
            tier_start=Decimal(0),
            attributes={},
            snapshot_id="s",
        ),
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("1"),
            unit="GB",
            tier_start=Decimal(100),
            attributes={},
            snapshot_id="s",
        ),
    ]
    picked = select_price(tiers, PriceSelector(service="s", filters={}))
    assert picked is not None
    assert picked.tiers[0].tier_end == 100
    assert picked.tiers[1].tier_end is None
    assert tiered_cost(Decimal(150), picked.tiers) == Decimal(250)


def test_malformed_tier_group_skipped():
    bad = [
        PricePoint(sku="bad", usd_per_unit=Decimal("1"), unit="u", attributes={}, snapshot_id="s"),
        PricePoint(sku="bad", usd_per_unit=Decimal("2"), unit="u", attributes={}, snapshot_id="s"),
    ]
    good = point("good", "5", unit="u")
    picked = select_price([*bad, good], PriceSelector(service="s", filters={}))
    assert picked is not None
    assert picked.tiers[0].sku == "good"
    assert select_price(bad, PriceSelector(service="s", filters={})) is None


def test_tier_group_must_start_at_zero():
    gap = [
        PricePoint(
            sku="g",
            usd_per_unit=Decimal("1"),
            unit="u",
            tier_start=Decimal(5),
            attributes={},
            snapshot_id="s",
        ),
    ]
    assert select_price(gap, PriceSelector(service="s", filters={})) is None


def test_tiered_cost_spans_tiers():
    tiers = [
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("0.09"),
            unit="GB",
            tier_end=Decimal(10240),
            attributes={},
            snapshot_id="s",
        ),
        PricePoint(
            sku="t",
            usd_per_unit=Decimal("0.085"),
            unit="GB",
            tier_start=Decimal(10240),
            attributes={},
            snapshot_id="s",
        ),
    ]
    cost = tiered_cost(Decimal(15000), tiers)
    assert cost == Decimal(10240) * Decimal("0.09") + Decimal(4760) * Decimal("0.085")
    assert isinstance(cost, Decimal)


def test_tiered_cost_single_tier_and_zero():
    tiers = [point("a", "0.5", unit="GB")]
    assert tiered_cost(Decimal(3), tiers) == Decimal("1.5")
    assert tiered_cost(Decimal(0), tiers) == Decimal(0)


def test_tiered_cost_rejects_negative_and_gaps_and_overflow():
    with pytest.raises(TierError):
        tiered_cost(Decimal(-1), [point("a", "1")])
    with pytest.raises(TierError):
        tiered_cost(Decimal(1), [])
    gap = [
        PricePoint(
            sku="t",
            usd_per_unit=Decimal(1),
            unit="u",
            tier_end=Decimal(10),
            attributes={},
            snapshot_id="s",
        ),
        PricePoint(
            sku="t",
            usd_per_unit=Decimal(1),
            unit="u",
            tier_start=Decimal(20),
            attributes={},
            snapshot_id="s",
        ),
    ]
    with pytest.raises(TierError):
        tiered_cost(Decimal(15), gap)
    capped = [
        PricePoint(
            sku="t",
            usd_per_unit=Decimal(1),
            unit="u",
            tier_end=Decimal(10),
            attributes={},
            snapshot_id="s",
        ),
    ]
    with pytest.raises(TierError):
        tiered_cost(Decimal(11), capped)


def test_price_point_rejects_float_money():
    with pytest.raises(ValueError, match="float"):
        PricePoint(sku="a", usd_per_unit=0.1, unit="u", attributes={}, snapshot_id="s")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="finite"):
        PricePoint(sku="a", usd_per_unit=Decimal("NaN"), unit="u", attributes={}, snapshot_id="s")
    with pytest.raises(ValueError, match="negative"):
        PricePoint(sku="a", usd_per_unit=Decimal("-1"), unit="u", attributes={}, snapshot_id="s")


def test_price_point_tier_bounds_ordered():
    with pytest.raises(ValueError, match="tier_end"):
        PricePoint(
            sku="a",
            usd_per_unit=Decimal(1),
            unit="u",
            tier_start=Decimal(5),
            tier_end=Decimal(5),
            attributes={},
            snapshot_id="s",
        )


def test_fixture_source_finds_by_filters(fixture_prices):
    q = PriceQuery(
        provider="aws",
        service="AmazonEC2",
        region="us-east-1",
        unit="Hrs",
        filters={"instanceType": "x9.fictional"},
        term="on_demand",
    )
    found = fixture_prices.find(q)
    assert [p.sku for p in found] == ["FIXTURE-X9-USE1.JRTCKXETXF"]
    assert found[0].usd_per_unit == Decimal("0.1234")
    assert found[0].snapshot_id == fixture_prices.snapshot_id("aws")


def test_fixture_source_term_and_unit(fixture_prices):
    q = PriceQuery(
        provider="aws",
        service="AmazonEC2",
        region="us-east-1",
        unit="GB",
        filters={"instanceType": "x9.fictional"},
        term="on_demand",
    )
    assert fixture_prices.find(q) == []
    q2 = q.model_copy(update={"unit": "Hrs", "term": "reserved"})
    assert fixture_prices.find(q2) == []


def test_no_cross_region_fallback(fixture_prices):
    q = PriceQuery(
        provider="aws",
        service="AmazonEC2",
        region="ap-south-2",
        unit="Hrs",
        filters={"instanceType": "x9.fictional"},
        term="on_demand",
    )
    assert fixture_prices.find(q) == []  # the SKU exists only in us-east-1 in the fixture
    # the same type exists elsewhere, so the empty result is about the region alone
    q_home = q.model_copy(update={"region": "us-east-1"})
    assert fixture_prices.find(q_home) != []
    assert fixture_prices.instance_spec("aws", "x9.fictional", "ap-south-2") is None


def test_fixture_source_tiers_end_to_end(fixture_prices):
    q = PriceQuery(
        provider="aws",
        service="AWSDataTransfer",
        region="us-east-1",
        unit="GB",
        filters={"transferType": "AWS Outbound"},
        term="on_demand",
    )
    picked = select_price(
        fixture_prices.find(q), PriceSelector(service="AWSDataTransfer", filters={}, unit="GB")
    )
    assert picked is not None
    assert tiered_cost(Decimal(15000), picked.tiers) == Decimal("1326.20")


def test_fixture_source_instance_spec(fixture_prices):
    spec = fixture_prices.instance_spec("aws", "x9.fictional", "us-east-1")
    assert spec == InstanceSpec(vcpu=4, memory_gib=16, network_gbps=10, ebs_mbps=4750)
    assert fixture_prices.instance_spec("aws", "nope", "us-east-1") is None


def test_price_query_is_frozen():
    q = PriceQuery(provider="aws", service="s", region="r", unit=None, filters={}, term="on_demand")
    with pytest.raises(ValueError):
        q.region = "x"  # type: ignore[misc]


def test_selector_forbids_extra_fields():
    with pytest.raises(ValueError):
        PriceSelector(service="s", filters={}, extra="x")  # type: ignore[call-arg]


@pytest.mark.parametrize("bad", [True, "abc", None, [1]])
def test_price_point_rejects_non_numbers(bad):
    with pytest.raises(ValueError):
        PricePoint(sku="a", usd_per_unit=bad, unit="u", attributes={}, snapshot_id="s")


def test_price_point_accepts_int_and_string():
    two = PricePoint(sku="a", usd_per_unit=2, unit="u", attributes={}, snapshot_id="s")
    assert two.usd_per_unit == 2
    assert PricePoint(
        sku="a", usd_per_unit="0.5", unit="u", attributes={}, snapshot_id="s"
    ).usd_per_unit == Decimal("0.5")


def test_contains_filter_and_non_numeric_tie_break():
    assert filters_match({"d": "abc"}, {"d_contains": "b"})
    candidates = [
        point("y", "1", tier="beta"),
        point("x", "1", tier="alpha"),
        point("z", "1", tier="Infinity"),
    ]
    picked = select_price(candidates, PriceSelector(service="s", filters={}, tie_break=["tier"]))
    assert picked is not None
    # non-numbers compare as text after every number; "Infinity" is not a number here
    assert [picked.tiers[0].sku, *picked.alternatives] == ["z", "x", "y"]


def test_not_contains_filter_excludes_variants():
    regular = {"productName": "Virtual Machines Dv3 Series", "skuName": "D2s v3"}
    windows = {"productName": "Virtual Machines Dv3 Series Windows", "skuName": "D2s v3"}
    spot = {"productName": "Virtual Machines Dv3 Series", "skuName": "D2s v3 Spot"}
    linux = {"productName_not_contains": "Windows", "skuName_not_contains": "Spot"}
    assert filters_match(regular, linux)
    assert not filters_match(windows, linux)
    assert not filters_match(spot, linux)
    assert not filters_match({}, {"skuName_not_contains": "Spot"})


@pytest.mark.parametrize(
    ("pattern", "actual", "expected"),
    [
        ("*NatGateway-Hours", "EU-NatGateway-Hours", True),
        ("*NatGateway-Hours", "NatGateway-Bytes", False),
        ("BoxUsage:*", "BoxUsage:t3.micro", True),
        ("BoxUsage:*", "EU-BoxUsage:t3.micro", False),
        ("*Usage*", "EU-BoxUsage:t3", True),
        ("*Usage*", "EU-Box", False),
        ("exact", "exact", True),
        ("exact", "exactly", False),
        ("*", "anything", True),
    ],
)
def test_wildcard_filter_values(pattern, actual, expected):
    assert filters_match({"usagetype": actual}, {"usagetype": pattern}) is expected


def test_case_insensitive_suffix_filter():
    attrs = {"usagetype": "APS3-Kafka.m5.large"}
    assert filters_match(attrs, {"usagetype_isuffix": "-kafka.m5.large"})
    assert not filters_match(attrs, {"usagetype_isuffix": "-kafka.m5.xlarge"})
    assert not filters_match(attrs, {"usagetype_suffix": "-kafka.m5.large"})
    assert not filters_match({}, {"usagetype_isuffix": "x"})


def test_name_filter_ignores_only_the_region_code():
    """The end of a usage type is not enough: ``IA-ReadCapacityUnit-Hrs`` is another price."""
    wanted = {"usagetype_name": "ReadCapacityUnit-Hrs"}
    for usagetype in (
        "ReadCapacityUnit-Hrs",
        "APS3-ReadCapacityUnit-Hrs",
        "EU-ReadCapacityUnit-Hrs",
    ):
        assert filters_match({"usagetype": usagetype}, wanted), usagetype
    for usagetype in ("IA-ReadCapacityUnit-Hrs", "USE1-IA-ReadCapacityUnit-Hrs"):
        assert not filters_match({"usagetype": usagetype}, wanted), usagetype
    assert filters_match({"usagetype": "us-east-1-KMS-Keys"}, {"usagetype_name": "KMS-Keys"})
    assert not filters_match({}, wanted)


def test_row_that_is_free_in_every_tier_loses_to_one_that_charges():
    """A price list files waived twins of a charge under the same filters."""
    candidates = [point("waived", "0"), point("charged", "0.6")]
    picked = select_price(candidates, PriceSelector(service="awswaf", filters={}))
    assert picked is not None
    assert [t.sku for t in picked.tiers] == ["charged"]


def test_selector_takes_a_place_that_is_no_region():
    assert PriceSelector(service="AmazonRoute53", filters={}, region="aws-other").region
    assert PriceSelector(service="Bandwidth", filters={}, region="Zone 1").region
    with pytest.raises(ValueError, match="region"):
        PriceSelector(service="s", filters={}, region="")


def test_meter_listed_twice_at_one_price_is_one_price():
    """Azure lists a meter under each name its size has had."""
    twice = [point("m", "0.27", armSkuName="old"), point("m", "0.27", armSkuName="new")]
    picked = select_price(twice, PriceSelector(service="s", filters={}))
    assert picked is not None
    assert [t.usd_per_unit for t in picked.tiers] == [Decimal("0.27")]


def test_a_capacity_block_is_not_the_on_demand_price() -> None:
    """AWS files machines paid in advance next to the on-demand ones, at the licence's price."""
    rows = [
        point("block", "1.84", instanceType="p5.48xlarge", operation="RunInstances:0010:CB"),
        point("machine", "56.88", instanceType="p5.48xlarge", operation="RunInstances:0010"),
    ]
    sel = PriceSelector(service="AmazonEC2", filters={"instanceType": "p5.48xlarge"})
    picked = select_price(rows, sel)
    assert picked is not None
    assert (picked.tiers[0].sku, picked.alternatives) == ("machine", [])
    assert select_price(rows[:1], sel) is None


def test_a_gp3a_volume_starts_at_the_standard_rate() -> None:
    rows = [
        point(
            "over500", "0.06", volumeApiName="gp3a", usagetype="EBS:VolumeConsumedUsage.gp3a.tier2"
        ),
        point("first500", "0.08", volumeApiName="gp3a", usagetype="EBS:VolumeConsumedUsage.gp3a"),
    ]
    picked = select_price(rows, PriceSelector(service="s", filters={"volumeApiName": "gp3a"}))
    assert picked is not None
    assert picked.tiers[0].sku == "first500"


def test_not_contains_leaves_out_each_of_several_texts():
    linux = {"productName_not_contains": "Windows|Cloud"}
    assert filters_match({"productName": "Virtual Machines Dasv5 Series"}, linux)
    assert not filters_match({"productName": "Virtual Machines Dasv5 Series Windows"}, linux)
    assert not filters_match({"productName": "Dasv5 Series Cloud Services"}, linux)


@pytest.mark.parametrize(
    ("provider", "name", "filed"),
    [
        ("azure", "West Europe", "westeurope"),
        ("azure", "Zone 1", "Zone 1"),
        ("azure", "US Gov Zone 2", "US Gov Zone 2"),
        ("gcp", "US-CENTRAL1", "us-central1"),
        ("aws", "eu-west-1", "eu-west-1"),
    ],
)
def test_a_region_is_written_as_its_prices_are_filed(provider: str, name: str, filed: str) -> None:
    assert region_code(provider, name) == filed
