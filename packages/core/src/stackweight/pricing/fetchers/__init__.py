"""Fetchers that read public price lists from AWS, Azure and GCP."""

from stackweight.pricing.fetchers.aws import AwsBulkFetcher
from stackweight.pricing.fetchers.azure import AzureRetailFetcher
from stackweight.pricing.fetchers.base import PriceFetcher, PriceRow, build_client
from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher

__all__ = [
    "AwsBulkFetcher",
    "AzureRetailFetcher",
    "GcpCatalogFetcher",
    "PriceFetcher",
    "PriceRow",
    "build_client",
]
