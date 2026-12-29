"""Find the services outside the stack that its compute talks to, from its own settings.

A function's environment, a container definition, a hosting project's variables and an
instance's start script name the addresses the application calls. :func:`outside_hosts` reads
them and keeps only the host name: the path, the user and the password of an address are
never kept, and neither is any other setting.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from stackweight.characters import load_json
from stackweight.endpoints import Endpoints
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.links import service_names
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.providers import GLOBAL_REGION, OUTSIDE

__all__ = [
    "DECLARED_PRICE",
    "OUTSIDE_PREFIX",
    "OUTSIDE_TYPE",
    "known_service",
    "outside_hosts",
    "outside_resource",
    "settings_of",
]

OUTSIDE_TYPE: Final = "outside_service"
"""The resource type of a service the stack's code does not declare."""
DECLARED_PRICE: Final = "declared_price"
"""The attribute that holds a price written in the definitions."""
OUTSIDE_PREFIX: Final = "outside."
"""Addresses of services found in settings start with this."""

_SETTINGS: Final[Mapping[str, tuple[str, ...]]] = {
    "aws_lambda_function": ("environment",),
    "aws_ecs_task_definition": ("container_definitions",),
    "aws_apprunner_service": ("source_configuration",),
    "aws_batch_job_definition": ("container_properties",),
    "aws_instance": ("user_data",),
    "aws_launch_template": ("user_data",),
    "azurerm_linux_function_app": ("app_settings", "connection_string"),
    "azurerm_windows_function_app": ("app_settings", "connection_string"),
    "azurerm_linux_web_app": ("app_settings", "connection_string"),
    "azurerm_windows_web_app": ("app_settings", "connection_string"),
    "azurerm_container_app": ("template",),
    "google_cloud_run_v2_service": ("template",),
    "google_cloudfunctions_function": ("environment_variables",),
    "google_cloudfunctions2_function": ("service_config",),
    "google_compute_instance": ("metadata_startup_script",),
    "cloudflare_workers_script": ("bindings", "plain_text_binding"),
    "cloudflare_pages_project": ("deployment_configs",),
    "vercel_project": ("environment",),
    "vercel_project_environment_variable": ("value",),
    "netlify_environment_variable": ("values",),
    "kubernetes_config_map": ("connections",),
    "kubernetes_service": ("external_name",),
    **dict.fromkeys(sorted(WORKLOAD_TYPES), ("connections",)),
}
"""Where each type keeps the settings of the code it runs."""

_PROJECT_KEYS: Final = ("project_id", "site_id")
_RUNS: Final = frozenset(
    {
        ("aws_ecs_service", "aws_ecs_task_definition"),
        ("aws_autoscaling_group", "aws_launch_template"),
        ("aws_instance", "aws_launch_template"),
        *((workload, "kubernetes_config_map") for workload in WORKLOAD_TYPES),
    }
)
"""What runs with settings that another resource holds."""

_URL: Final = re.compile(
    r"\b([a-z][a-z0-9+.-]{1,30})://(?:[^\s/@\"']*@)?([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,24})",
    re.IGNORECASE,
)
_ASSIGNED: Final = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\s*=\s*[\"']?([a-z][a-z0-9+.-]{1,30}://\S+)")
_HOST: Final = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)*\.[a-z]{2,24}", re.I)
_HOST_KEY: Final = re.compile(
    r"(HOST|HOSTNAME|SERVER|ENDPOINT|ADDR|ADDRESS|BROKER|URL|URI)S?$", re.I
)
_OWN: Final = (
    *(".internal", ".local", ".localhost", ".svc", ".amazonaws.com", ".amazonaws.com.cn"),
    *(".example.com", ".windows.net", ".azure.com", ".googleapis.com", ".run.app"),
)
_SCRIPTS: Final = frozenset({"user_data", "metadata_startup_script"})
_MAX_HOSTS: Final = 40

_SERVICES: Final[tuple[tuple[str, str, str], ...]] = (
    ("supabase.co", "Supabase", "database"),
    ("supabase.com", "Supabase", "database"),
    ("neon.tech", "Neon", "database"),
    ("mongodb.net", "MongoDB Atlas", "database"),
    ("planetscale.com", "PlanetScale", "database"),
    ("psdb.cloud", "PlanetScale", "database"),
    ("cockroachlabs.cloud", "CockroachDB Cloud", "database"),
    ("aivencloud.com", "Aiven", "database"),
    ("tidbcloud.com", "TiDB Cloud", "database"),
    ("turso.io", "Turso", "database"),
    ("firebaseio.com", "Firebase", "database"),
    ("upstash.io", "Upstash", "cache"),
    ("redis-cloud.com", "Redis Cloud", "cache"),
    ("redislabs.com", "Redis Cloud", "cache"),
    ("redns.redis-cloud.com", "Redis Cloud", "cache"),
    ("cloudamqp.com", "CloudAMQP", "queue"),
    ("confluent.cloud", "Confluent Cloud", "queue"),
    ("r2.cloudflarestorage.com", "Cloudflare R2", "storage"),
    ("r2.dev", "Cloudflare R2", "storage"),
    ("backblazeb2.com", "Backblaze B2", "storage"),
    ("wasabisys.com", "Wasabi", "storage"),
    ("snowflakecomputing.com", "Snowflake", "warehouse"),
    ("cloud.databricks.com", "Databricks", "warehouse"),
    ("azuredatabricks.net", "Databricks", "warehouse"),
    ("clickhouse.cloud", "ClickHouse Cloud", "warehouse"),
    ("motherduck.com", "MotherDuck", "warehouse"),
    ("stripe.com", "Stripe", "api"),
    ("razorpay.com", "Razorpay", "api"),
    ("paypal.com", "PayPal", "api"),
    ("twilio.com", "Twilio", "api"),
    ("sendgrid.com", "SendGrid", "api"),
    ("sendgrid.net", "SendGrid", "api"),
    ("mailgun.net", "Mailgun", "api"),
    ("resend.com", "Resend", "api"),
    ("openai.com", "OpenAI", "api"),
    ("anthropic.com", "Anthropic", "api"),
    ("openrouter.ai", "OpenRouter", "api"),
    ("algolia.net", "Algolia", "api"),
    ("auth0.com", "Auth0", "api"),
    ("clerk.dev", "Clerk", "api"),
    ("sentry.io", "Sentry", "api"),
    ("datadoghq.com", "Datadog", "api"),
    ("slack.com", "Slack", "api"),
    ("github.com", "GitHub", "api"),
)
_SCHEME_KINDS: Final = {
    "postgres": "database",
    "postgresql": "database",
    "mysql": "database",
    "mariadb": "database",
    "mongodb": "database",
    "mongodb+srv": "database",
    "sqlserver": "database",
    "redis": "cache",
    "rediss": "cache",
    "memcached": "cache",
    "amqp": "queue",
    "amqps": "queue",
    "kafka": "queue",
    "nats": "queue",
    "s3": "storage",
    "clickhouse": "warehouse",
}


def known_service(host: str) -> tuple[str, str] | None:
    """Return the name and kind of the service behind a host, when it is a well-known one."""
    lowered = host.lower()
    for suffix, name, kind in _SERVICES:
        if lowered == suffix or lowered.endswith("." + suffix):
            return name, kind
    return None


def settings_of(value: JSONValue, key: str = "") -> Iterator[tuple[str, str]]:
    """Yield ``(name, text)`` for every string of a setting; ``[{name, value}]`` lists too."""
    if isinstance(value, str):
        if value.lstrip().startswith(("[", "{")):
            try:
                yield from settings_of(load_json(value), key)
            except ValueError:
                yield key, value
            return
        yield key, value
    elif isinstance(value, list):
        for item in value:
            yield from settings_of(item, key)
    elif isinstance(value, dict):
        named = value.get("name") or value.get("key")
        for name, item in value.items():
            own = isinstance(named, str) and name in ("value", "text", "values")
            yield from settings_of(item, str(named) if own else str(name))


def _own(host: str, stack_names: frozenset[str]) -> bool:
    lowered = host.lower()
    return lowered == "example.com" or lowered.endswith(_OWN) or lowered in stack_names


def _found(resource: Resource) -> Iterator[tuple[str, str | None]]:
    """Yield ``(host, scheme)`` for each address in a resource's settings."""
    for attribute in _SETTINGS.get(resource.type, ()):
        value = resource.attributes.get(attribute)
        if value is None:
            continue
        for key, text in settings_of(value.value, resource_key(resource) or attribute):
            texts = _ASSIGNED.findall(text) if attribute in _SCRIPTS else [text]
            for part in texts:
                for scheme, host in _URL.findall(part):
                    yield host.lower(), scheme.lower()
            bare = text.strip().rpartition(":")[0] if text.strip()[-1:].isdigit() else text.strip()
            named = _HOST_KEY.search(key) is not None and _HOST.fullmatch(bare) is not None
            named = named or (attribute == "external_name" and _HOST.fullmatch(bare) is not None)
            if attribute not in _SCRIPTS and named:
                yield bare.lower(), None


def resource_key(resource: Resource) -> str | None:
    """Return the variable's name for a resource that is one setting."""
    value = resource.attributes.get("key")
    return value.value if value is not None and isinstance(value.value, str) else None


def outside_resource(host: str, kind: str, *, label: str | None, address: str) -> Resource:
    """Return the graph node of a service outside the stack."""
    attributes = {
        "host": AttrValue(value=host, source=Source.CODE),
        "kind": AttrValue(value=kind, source=Source.DERIVED),
    }
    if label is not None:
        attributes["service"] = AttrValue(value=label, source=Source.DERIVED)
    return Resource(
        address=address,
        provider=OUTSIDE,
        type=OUTSIDE_TYPE,
        name=label or host,
        attributes=attributes,
        placement=Placement(region=AttrValue(value=GLOBAL_REGION, source=Source.DEFAULT)),
    )


def _text(resource: Resource, name: str) -> str | None:
    value = resource.attributes.get(name)
    return value.value if value is not None and isinstance(value.value, str) else None


def _owners(types: Mapping[str, str], edges: Iterable[Edge]) -> dict[str, list[str]]:
    """Return, for settings kept apart from what runs with them, what that is."""
    owners: dict[str, list[str]] = {}
    for edge in edges:
        if edge.kind is not EdgeKind.REFERENCE:
            continue
        source, target = types.get(edge.source), types.get(edge.target)
        if target in ("vercel_project", "netlify_site") and edge.attribute in _PROJECT_KEYS:
            owners.setdefault(edge.source, []).append(edge.target)
        elif (source, target) in _RUNS:
            owners.setdefault(edge.target, []).append(edge.source)
    return {a: list(dict.fromkeys(found)) for a, found in owners.items()}


def outside_hosts(
    resources: Iterable[Resource], edges: Iterable[Edge]
) -> tuple[list[Resource], list[Edge]]:
    """Return a node for each outside host the stack's compute calls, and the calls as edges.

    A variable that belongs to a project (``vercel_project_environment_variable``) counts for
    the project, and a task definition or launch template for what runs it. A host a cloud
    gave to one of the stack's own databases, caches or buckets becomes an edge to that
    resource. Other hosts of the clouds' own services and of the stack's zones are left out.
    """
    listed = list(resources)
    names = {
        str(value.value).lower().rstrip(".")
        for r in listed
        if r.type.endswith(("_zone", "_record", "_domain", "_custom_domain"))
        for n in ("name", "zone", "hostname", "domain", "domain_name")
        if (value := r.attributes.get(n)) is not None and isinstance(value.value, str)
    }
    names |= {
        name
        for r in listed
        if r.type == "kubernetes_service"
        for name in service_names(_text(r, "namespace") or "default", _text(r, "name") or r.name)
    }
    owners = _owners({r.address: r.type for r in listed}, edges)
    nodes: dict[str, Resource] = {}
    calls: dict[tuple[str, str], Edge] = {}
    endpoints = Endpoints(listed)
    stack_names = frozenset(names)
    for resource in listed:
        if resource.type not in _SETTINGS or resource.derived_from is not None:
            continue
        for host, scheme in _found(resource):
            inside = endpoints.find(host)
            if inside is None and _own(host, stack_names):
                continue
            address = inside or OUTSIDE_PREFIX + host
            if inside is None and address not in nodes:
                if len(nodes) >= _MAX_HOSTS:
                    continue
                service = known_service(host)
                kind = _SCHEME_KINDS.get(scheme or "") or (service[1] if service else "api")
                label = service[0] if service else None
                nodes[address] = outside_resource(host, kind, label=label, address=address)
            for source in owners.get(resource.address, [resource.address]):
                if source == address:
                    continue  # a web app's own address among its settings
                calls[source, address] = Edge(
                    source=source, target=address, kind=EdgeKind.DATA_FLOW, attribute="settings"
                )
    return list(nodes.values()), list(calls.values())
