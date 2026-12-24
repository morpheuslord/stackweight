"""Where a resource really runs: the cloud and region behind each platform.

A database on Supabase or a function on Vercel runs in one of the large clouds, and that
decides what traffic to it costs: an EC2 instance that calls a Supabase project in its own
region pays the regional transfer rate, not internet egress. :func:`hosting_of` gives the
cloud and that cloud's own region name; either is ``None`` when the code does not say.

Cloudflare runs its own network, so its resources are in the cloud ``cloudflare``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from stackweight.catalog.activation import plain_value
from stackweight.models.resource import Resource
from stackweight.providers import CLOUDS, GLOBAL_REGION

__all__ = ["VERCEL_REGIONS", "Hosting", "atlas_region", "hosting_of"]

VERCEL_REGIONS: Final = {
    "arn1": "eu-north-1",
    "bom1": "ap-south-1",
    "cdg1": "eu-west-3",
    "cle1": "us-east-2",
    "cpt1": "af-south-1",
    "dub1": "eu-west-1",
    "fra1": "eu-central-1",
    "gru1": "sa-east-1",
    "hkg1": "ap-east-1",
    "hnd1": "ap-northeast-1",
    "iad1": "us-east-1",
    "icn1": "ap-northeast-2",
    "kix1": "ap-northeast-3",
    "lhr1": "eu-west-2",
    "pdx1": "us-west-2",
    "sfo1": "us-west-1",
    "sin1": "ap-southeast-1",
    "syd1": "ap-southeast-2",
    "yul1": "ca-central-1",
}
"""AWS region behind each Vercel region (https://vercel.com/docs/regions)."""

_ATLAS_GCP: Final = {
    "CENTRAL_US": "us-central1",
    "EASTERN_US": "us-east1",
    "US_EAST_4": "us-east4",
    "US_EAST_5": "us-east5",
    "WESTERN_US": "us-west1",
    "US_WEST_2": "us-west2",
    "US_WEST_3": "us-west3",
    "US_WEST_4": "us-west4",
    "US_SOUTH_1": "us-south1",
    "NORTH_AMERICA_NORTHEAST_1": "northamerica-northeast1",
    "NORTH_AMERICA_NORTHEAST_2": "northamerica-northeast2",
    "SOUTH_AMERICA_EAST_1": "southamerica-east1",
    "WESTERN_EUROPE": "europe-west1",
    "EUROPE_NORTH_1": "europe-north1",
    "EUROPE_WEST_2": "europe-west2",
    "EUROPE_WEST_3": "europe-west3",
    "EUROPE_WEST_4": "europe-west4",
    "EUROPE_WEST_6": "europe-west6",
    "EUROPE_CENTRAL_2": "europe-central2",
    "EASTERN_ASIA_PACIFIC": "asia-east1",
    "ASIA_EAST_2": "asia-east2",
    "NORTHEASTERN_ASIA_PACIFIC": "asia-northeast1",
    "ASIA_NORTHEAST_2": "asia-northeast2",
    "ASIA_NORTHEAST_3": "asia-northeast3",
    "SOUTHEASTERN_ASIA_PACIFIC": "asia-southeast1",
    "ASIA_SOUTHEAST_2": "asia-southeast2",
    "ASIA_SOUTH_1": "asia-south1",
    "ASIA_SOUTH_2": "asia-south2",
    "AUSTRALIA_SOUTHEAST_1": "australia-southeast1",
}
"""Google Cloud region behind each Atlas region name."""

_ATLAS_AZURE: Final = {
    "US_CENTRAL": "centralus",
    "US_EAST": "eastus",
    "US_EAST_2": "eastus2",
    "US_NORTH_CENTRAL": "northcentralus",
    "US_WEST": "westus",
    "US_WEST_2": "westus2",
    "US_WEST_3": "westus3",
    "US_SOUTH_CENTRAL": "southcentralus",
    "EUROPE_NORTH": "northeurope",
    "EUROPE_WEST": "westeurope",
    "UK_SOUTH": "uksouth",
    "UK_WEST": "ukwest",
    "FRANCE_CENTRAL": "francecentral",
    "GERMANY_WEST_CENTRAL": "germanywestcentral",
    "SWEDEN_CENTRAL": "swedencentral",
    "SWITZERLAND_NORTH": "switzerlandnorth",
    "NORWAY_EAST": "norwayeast",
    "POLAND_CENTRAL": "polandcentral",
    "INDIA_CENTRAL": "centralindia",
    "INDIA_SOUTH": "southindia",
    "INDIA_WEST": "westindia",
    "ASIA_EAST": "eastasia",
    "ASIA_SOUTH_EAST": "southeastasia",
    "JAPAN_EAST": "japaneast",
    "JAPAN_WEST": "japanwest",
    "KOREA_CENTRAL": "koreacentral",
    "AUSTRALIA_EAST": "australiaeast",
    "AUSTRALIA_SOUTH_EAST": "australiasoutheast",
    "CANADA_CENTRAL": "canadacentral",
    "CANADA_EAST": "canadaeast",
    "BRAZIL_SOUTH": "brazilsouth",
    "SOUTH_AFRICA_NORTH": "southafricanorth",
    "UAE_NORTH": "uaenorth",
}
"""Azure region behind each Atlas region name."""

_CLOUD_PREFIX: Final = re.compile(r"^(aws|azure|gcp)-(.+)$")


@dataclass(frozen=True, slots=True)
class Hosting:
    """The cloud a resource runs in and the region there, each ``None`` when not known."""

    cloud: str | None
    region: str | None


def _text(resource: Resource, name: str) -> str | None:
    value = resource.attributes.get(name)
    plain = plain_value(value) if value is not None else None
    return plain if isinstance(plain, str) and plain else None


def atlas_region(cloud: str | None, name: str) -> str | None:
    """Return the cloud's own name for an Atlas region: ``AP_SOUTH_1`` is ``ap-south-1``."""
    if cloud == "aws":
        return name.lower().replace("_", "-")
    if cloud == "gcp":
        return _ATLAS_GCP.get(name)
    if cloud == "azure":
        return _ATLAS_AZURE.get(name)
    return None


def hosting_of(resource: Resource, region: str | None) -> Hosting:
    """Return where ``resource`` runs.

    Args:
        resource: The resource, with its platform attributes filled
            (:mod:`stackweight.graph.platforms`).
        region: Its known region (``StackGraph.region_of``), or ``None``.
    """
    provider = resource.provider
    if provider in CLOUDS:
        return Hosting(provider, region)
    if provider == "cloudflare":
        return Hosting("cloudflare", None)
    if provider == "vercel":
        return Hosting("aws", VERCEL_REGIONS.get(region or ""))
    if provider == "supabase":
        return Hosting("aws", region)
    named = _text(resource, "cloud_provider") or _text(resource, "cloud")
    known = region if region != GLOBAL_REGION else None
    if named is not None:
        return Hosting(named if named in CLOUDS else None, known)
    match = _CLOUD_PREFIX.match(known or "")
    if match is not None:
        return Hosting(match[1], match[2])
    if provider == "upstash" and known is not None:
        return Hosting("aws", known)
    return Hosting(None, known)
