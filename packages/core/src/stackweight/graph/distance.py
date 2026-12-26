"""How long a call between two regions takes, whichever clouds they belong to.

Only one large provider publishes its round trips as a table: Microsoft, measured between Azure
regions every minute. Two Azure regions take that figure. Two regions of other clouds in the
same cities take it too, but as an assumption, because their traffic runs on another network.
What is left is worked out from the distance: over the published pairs, a round trip takes
between 1.6 and 3.4 ms for each 100 km, less per kilometre the further it goes.

The figures are for the network alone. The time the other side needs to answer is on top.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from itertools import pairwise
from typing import Any, Final, Literal

from stackweight.yamlsafe import load_yaml

__all__ = ["MEASURED_BY", "RoundTrip", "city_of", "round_trip"]

MEASURED_BY: Final = "https://learn.microsoft.com/en-us/azure/networking/azure-network-latency"
"""Where the measured round trips are published."""

type Basis = Literal["measured", "same_cities", "distance"]

_EARTH_KM: Final = 6371.0
_NEAR_KM: Final = 60.0
"""Regions closer than this are in one city; no pair this close is published."""
_LEAST_MS: Final = 2.0
"""Two clouds in one city still meet at an exchange somewhere in it."""
_CURVE: Final = ((250, 3.4), (650, 2.6), (1700, 2.13), (3600, 1.9), (6800, 1.71), (13000, 1.56))
"""Median milliseconds per 100 km of the published pairs, by distance in kilometres."""


@dataclass(frozen=True, slots=True)
class RoundTrip:
    """The time a message and its answer spend on the way between two regions.

    Attributes:
        ms: Milliseconds, there and back.
        basis: ``measured`` when the figure is published for exactly these regions,
            ``same_cities`` when it is published for another cloud's regions there, and
            ``distance`` when it was worked out.
        reason: Where it comes from, in plain words.
    """

    ms: float
    basis: Basis
    reason: str

    @property
    def assumed(self) -> bool:
        """Whether the figure is an assumption."""
        return self.basis != "measured"


@dataclass(frozen=True, slots=True)
class _Map:
    cities: Mapping[tuple[str, str], str]
    places: Mapping[str, tuple[float, float]]
    azure: Mapping[str, tuple[str, ...]]
    ms: Mapping[tuple[str, str], float]


@functools.cache
def _load() -> _Map:
    text = resources.files(__package__).joinpath("region_distance.yaml").read_text("utf-8")
    data: Any = load_yaml(text)
    cities: dict[tuple[str, str], str] = {}
    places: dict[str, tuple[float, float]] = {}
    azure: dict[str, tuple[str, ...]] = {}
    for city, entry in data["cities"].items():
        latitude, longitude = entry["at"]
        places[city] = (float(latitude), float(longitude))
        azure[city] = tuple(entry.get("azure", ()))
        for provider in ("aws", "azure", "gcp"):
            cities.update({(provider, region): city for region in entry.get(provider, ())})
    ms: dict[tuple[str, str], float] = {}
    seen: list[str] = []
    for region, row in data["round_trip_ms"].items():
        for other, value in zip(seen, row or [], strict=True):
            if value:
                ms[region, other] = ms[other, region] = float(value)
        seen.append(region)
    return _Map(cities, places, azure, ms)


def known_regions(provider: str) -> list[str]:
    """Return the regions of a cloud whose place is known; empty for a platform without any."""
    return sorted(region for name, region in _load().cities if name == provider)


def city_of(provider: str, region: str) -> str | None:
    """Return the city a region is in, when it is known."""
    return _load().cities.get((provider, region.lower()))


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    one, two = math.radians(a[0]), math.radians(b[0])
    turn = math.radians(b[1] - a[1])
    cosine = math.sin(one) * math.sin(two) + math.cos(one) * math.cos(two) * math.cos(turn)
    return _EARTH_KM * math.acos(max(-1.0, min(1.0, cosine)))


def _from_distance(km: float) -> float:
    per_100 = _CURVE[0][1] if km <= _CURVE[0][0] else _CURVE[-1][1]
    for (near, high), (far, low) in pairwise(_CURVE):
        if near <= km <= far:
            per_100 = high + (low - high) * math.log(km / near) / math.log(far / near)
    return max(_LEAST_MS, km / 100 * per_100)


@functools.lru_cache(maxsize=4096)
def round_trip(a: tuple[str, str], b: tuple[str, str]) -> RoundTrip | None:
    """Return the round trip between two regions, each given as ``(provider, region)``.

    None inside one region, and when a region's place is not known.
    """
    one, two = (a[0], a[1].lower()), (b[0], b[1].lower())
    if one == two:
        return None
    known = _load()
    here, there = known.cities.get(one), known.cities.get(two)
    if here is None or there is None:
        return None
    if one[0] == two[0] == "azure" and (one[1], two[1]) in known.ms:
        reason = "median round trip between these Azure regions, as Microsoft measures it"
        return RoundTrip(known.ms[one[1], two[1]], "measured", reason)
    for x in known.azure[here]:
        for y in known.azure[there]:
            if here != there and (x, y) in known.ms:
                reason = f"assumed: what Microsoft measures between Azure in {here} and {there}"
                return RoundTrip(known.ms[x, y], "same_cities", reason)
    km = _km(known.places[here], known.places[there])
    if km <= _NEAR_KM:
        reason = f"assumed: two regions in or near {here}, joined at an exchange there"
        return RoundTrip(_LEAST_MS, "distance", reason)
    ms = round(_from_distance(km), 1)
    reason = f"assumed from the distance: about {round(km, -1):,.0f} km from {here} to {there}"
    return RoundTrip(ms, "distance", reason)
