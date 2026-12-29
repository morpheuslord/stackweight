"""The platforms a stack can use: the one list every other module reads.

A platform is a cloud (AWS, Azure, Google Cloud), an edge network (Cloudflare), a hosting
platform (Vercel, Netlify), a managed data service (Supabase, Neon, MongoDB Atlas, Upstash,
Redis Cloud, Snowflake, Databricks), a private access service (Twingate, Tailscale), a
``kubernetes`` cluster, whose nodes, disks and load balancers belong to a cloud, or
``outside``: a service nobody's code declares, named in the load definitions or found in the
application's settings.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, get_args

__all__ = [
    "CLOUDS",
    "GLOBAL_REGION",
    "OUTSIDE",
    "PLATFORMS",
    "PRICED_PROVIDERS",
    "PROVIDERS",
    "Platform",
    "PlatformKind",
    "PricedProvider",
    "ProviderName",
    "canonical_type",
    "provider_label",
    "provider_of_type",
    "region_code",
]

type ProviderName = Literal[
    "aws",
    "azure",
    "gcp",
    "cloudflare",
    "vercel",
    "netlify",
    "supabase",
    "neon",
    "mongodbatlas",
    "upstash",
    "rediscloud",
    "snowflake",
    "databricks",
    "twingate",
    "tailscale",
    "kubernetes",
    "outside",
]
type PricedProvider = Literal[
    "aws",
    "azure",
    "gcp",
    "cloudflare",
    "vercel",
    "netlify",
    "supabase",
    "neon",
    "mongodbatlas",
    "upstash",
    "twingate",
    "tailscale",
]
"""The providers whose prices a program can read, from a price list or published pages."""
type PlatformKind = Literal["cloud", "edge", "hosting", "data", "access", "cluster", "outside"]

GLOBAL_REGION: Final = "global"
"""The region of a resource whose platform has no regions, and of prices that hold everywhere."""

OUTSIDE: Final = "outside"
"""The provider of services that no infrastructure code in the stack declares."""


@dataclass(frozen=True, slots=True)
class Platform:
    """What the parsers, the graph and the price fetchers need to know about one platform.

    Attributes:
        name: The provider name used everywhere (``mongodbatlas``).
        label: The name people see (``MongoDB Atlas``).
        kind: What sort of platform it is.
        prefixes: Terraform resource type prefixes that belong to it.
        local_name: The provider's usual local name in Terraform.
        regional: Whether its resources run in a region that the code chooses. Resources of
            other platforms get the region ``global``.
        prices: Where prices come from: a price ``list`` (an API), its published ``pages``,
            or ``none`` that a program can read.
    """

    name: str
    label: str
    kind: PlatformKind
    prefixes: tuple[str, ...]
    local_name: str
    regional: bool
    prices: Literal["list", "pages", "none"]


_ALL: Final = (
    Platform("aws", "AWS", "cloud", ("aws_",), "aws", True, "list"),
    Platform("azure", "Azure", "cloud", ("azurerm_", "azapi_"), "azurerm", True, "list"),
    Platform("gcp", "Google Cloud", "cloud", ("google_",), "google", True, "list"),
    Platform("cloudflare", "Cloudflare", "edge", ("cloudflare_",), "cloudflare", False, "pages"),
    Platform("vercel", "Vercel", "hosting", ("vercel_",), "vercel", True, "pages"),
    Platform("netlify", "Netlify", "hosting", ("netlify_",), "netlify", False, "pages"),
    Platform("supabase", "Supabase", "data", ("supabase_",), "supabase", True, "pages"),
    Platform("neon", "Neon", "data", ("neon_",), "neon", True, "pages"),
    Platform(
        "mongodbatlas", "MongoDB Atlas", "data", ("mongodbatlas_",), "mongodbatlas", True, "pages"
    ),
    Platform("upstash", "Upstash", "data", ("upstash_",), "upstash", True, "pages"),
    Platform("rediscloud", "Redis Cloud", "data", ("rediscloud_",), "rediscloud", True, "none"),
    Platform("snowflake", "Snowflake", "data", ("snowflake_",), "snowflake", False, "none"),
    Platform("databricks", "Databricks", "data", ("databricks_",), "databricks", False, "none"),
    Platform("twingate", "Twingate", "access", ("twingate_",), "twingate", False, "pages"),
    Platform("tailscale", "Tailscale", "access", ("tailscale_",), "tailscale", False, "pages"),
    Platform(
        "kubernetes",
        "Kubernetes",
        "cluster",
        ("kubernetes_", "helm_", "kubectl_"),
        "kubernetes",
        True,
        "none",
    ),
    Platform(OUTSIDE, "Outside services", "outside", ("outside_",), OUTSIDE, False, "none"),
)

PLATFORMS: Final[Mapping[str, Platform]] = {p.name: p for p in _ALL}
"""Every platform by name, clouds first."""

PROVIDERS: Final[tuple[str, ...]] = get_args(ProviderName.__value__)
"""Every provider name, in the order of :data:`PLATFORMS`."""

PRICED_PROVIDERS: Final[tuple[PricedProvider, ...]] = get_args(PricedProvider.__value__)
"""Every provider whose prices can be downloaded, in the order of :data:`PLATFORMS`."""

CLOUDS: Final[frozenset[str]] = frozenset(p.name for p in _ALL if p.kind == "cloud")


_RENAMED: Final = dict(
    (
        ("cloudflare_record", "cloudflare_dns_record"),
        ("cloudflare_worker_cron_trigger", "cloudflare_workers_cron_trigger"),
        ("cloudflare_worker_domain", "cloudflare_workers_custom_domain"),
        ("cloudflare_worker_route", "cloudflare_workers_route"),
        ("cloudflare_worker_script", "cloudflare_workers_script"),
        ("cloudflare_worker_secret", "cloudflare_workers_secret"),
        ("cloudflare_workers_domain", "cloudflare_workers_custom_domain"),
        ("aws_alb", "aws_lb"),
        ("aws_alb_listener", "aws_lb_listener"),
        ("aws_alb_listener_certificate", "aws_lb_listener_certificate"),
        ("aws_alb_listener_rule", "aws_lb_listener_rule"),
        ("aws_alb_target_group", "aws_lb_target_group"),
        ("aws_alb_target_group_attachment", "aws_lb_target_group_attachment"),
    )
)
_RENAMED_PREFIXES: Final = (
    ("cloudflare_access_", "cloudflare_zero_trust_access_"),
    ("cloudflare_tunnel", "cloudflare_zero_trust_tunnel_cloudflared"),
)
_AZURE_REGION: Final = re.compile(r"[A-Za-z][A-Za-z0-9 ]*")
_AZURE_BILLING_ZONE: Final = re.compile(r"(?:[A-Za-z ]+ )?Zone [0-9]+")
_GOOGLE_REGION: Final = re.compile(r"[A-Za-z][A-Za-z0-9-]*")
_KUBERNETES_VERSION: Final = re.compile(r"_v[0-9]+(?:(?:alpha|beta)[0-9]+)?$")
_KUBERNETES_RENAMED: Final = {"kubernetes_daemon_set": "kubernetes_daemonset"}


def region_code(provider: str, name: str) -> str:
    """Return the short name of a region, which prices and sizes are filed under.

    Azure takes ``West Europe`` for ``westeurope`` and Google Cloud ``US-CENTRAL1`` for
    ``us-central1``. Azure's billing zones (``Zone 1``) are filed under the name as it stands.
    Anything that is no plain name, such as a value known only once deployed, comes back as it is.
    """
    if provider == "azure" and _AZURE_BILLING_ZONE.fullmatch(name):
        return name
    if provider == "azure" and _AZURE_REGION.fullmatch(name):
        return name.replace(" ", "").lower()
    if provider == "gcp" and _GOOGLE_REGION.fullmatch(name):
        return name.lower()
    return name


def canonical_type(resource_type: str) -> str:
    """Return the current name of a resource type that its provider has renamed.

    Cloudflare renamed many types in version 5 of its Terraform provider
    (``cloudflare_worker_script`` became ``cloudflare_workers_script``). Both names stand for
    the same thing, so the catalog knows only the current one; addresses keep the name the
    code uses. The AWS provider keeps ``aws_alb`` as another name of ``aws_lb``.
    """
    if resource_type.startswith("kubernetes_"):
        # kubernetes_deployment_v1 and kubernetes_deployment are one type.
        plain = _KUBERNETES_VERSION.sub("", resource_type)
        return _KUBERNETES_RENAMED.get(plain, plain)
    renamed = _RENAMED.get(resource_type)
    if renamed is not None:
        return renamed
    for old, new in _RENAMED_PREFIXES:
        if resource_type.startswith(old):
            return new + resource_type.removeprefix(old)
    return resource_type


def provider_of_type(resource_type: str) -> ProviderName | None:
    """Return the platform a resource type belongs to, from its prefix, or ``None``."""
    for platform in _ALL:
        if resource_type.startswith(platform.prefixes):
            return platform.name  # type: ignore[return-value]
    return None


def provider_label(provider: str) -> str:
    """Return the name people see for ``provider``; the name itself when it is not known."""
    platform = PLATFORMS.get(provider)
    return provider if platform is None else platform.label
