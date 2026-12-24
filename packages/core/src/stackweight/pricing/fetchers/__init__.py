"""Fetchers that read public price lists and published pricing pages."""

from stackweight.pricing.fetchers.aws import AwsBulkFetcher
from stackweight.pricing.fetchers.azure import AzureRetailFetcher
from stackweight.pricing.fetchers.base import PriceFetcher, PriceRow, build_client
from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher
from stackweight.pricing.fetchers.pages import PageFetcher

__all__ = [
    "AwsBulkFetcher",
    "AzureRetailFetcher",
    "GcpCatalogFetcher",
    "PageFetcher",
    "PriceFetcher",
    "PriceRow",
    "build_client",
]
