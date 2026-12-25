from __future__ import annotations

import statistics

from stackweight.graph import distance
from stackweight.graph.distance import city_of, round_trip


def test_azure_regions_take_the_published_figure() -> None:
    # The table of 30 July 2026: Central India to South India 20 ms, and 19 ms back.
    found = round_trip(("azure", "centralindia"), ("azure", "southindia"))
    assert found is not None
    assert 19 <= found.ms <= 20
    assert not found.assumed


def test_other_clouds_in_the_same_cities_take_it_as_an_assumption() -> None:
    found = round_trip(("aws", "eu-west-2"), ("gcp", "europe-west3"))
    azure = round_trip(("azure", "uksouth"), ("azure", "germanywestcentral"))
    assert found is not None
    assert azure is not None
    assert found.ms == azure.ms
    assert found.assumed
    assert "London" in found.reason


def test_the_rest_follows_the_distance() -> None:
    near = round_trip(("aws", "ap-south-1"), ("azure", "centralindia"))  # Mumbai to Pune
    assert near is not None
    assert near.basis == "distance"
    assert 3 <= near.ms <= 6
    same_city = round_trip(("aws", "ap-south-1"), ("gcp", "asia-south1"))
    assert same_city is not None
    assert same_city.ms == 2


def test_one_region_or_an_unknown_one_has_no_round_trip() -> None:
    assert round_trip(("aws", "us-east-1"), ("aws", "us-east-1")) is None
    assert round_trip(("aws", "us-east-1"), ("aws", "moon-1")) is None
    assert city_of("gcp", "asia-south1") == "Mumbai"


def test_both_ways_are_the_same() -> None:
    a, b = ("aws", "us-west-2"), ("azure", "westeurope")
    one, two = round_trip(a, b), round_trip(b, a)
    assert one is not None
    assert two is not None
    assert one.ms == two.ms


def test_the_distance_rule_is_close_to_what_is_measured() -> None:
    """Over every published pair the rule is off by 15% in the middle and rarely by half."""
    known = distance._load()
    off = []
    for (a, b), ms in known.ms.items():
        here, there = known.cities["azure", a], known.cities["azure", b]
        km = distance._km(known.places[here], known.places[there])
        if a < b and km > 150:
            off.append(abs(distance._from_distance(km) - ms) / ms)
    assert len(off) > 1300
    assert statistics.median(off) < 0.15
    assert statistics.quantiles(off, n=10)[-1] < 0.45
