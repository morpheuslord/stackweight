"""Facts a mapping needs that no single property holds.

Azure spreads over several properties what the canonical resource keeps in one: the size of a
database is ``sku.name`` with ``sku.capacity``, and whether a site runs Linux depends on its
plan. Each function here works such a fact out and stores it under ``_`` for the mapping
files. A part that is not known makes the fact unknown, never a guess.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError, has_token
from stackweight.parsers.azure.evaluator import failed
from stackweight.parsers.azure.inline import default_pool
from stackweight.parsers.azure.items import Item, read
from stackweight.parsers.azure.roles import ROLES

__all__ = ["FactFunction", "Facts"]

type FactFunction = Callable[[Facts, Item], None]

_GIB: Final = 1024**3
_FACTS: Final[dict[str, FactFunction]] = {}


def _facts(*types: str) -> Callable[[FactFunction], FactFunction]:
    def wrap(function: FactFunction) -> FactFunction:
        for type_ in types:
            _FACTS[type_] = function
        return function

    return wrap


class Facts:
    """Works out the facts of every item of a stack."""

    def __init__(self, items: list[Item]) -> None:
        """Index the items by id."""
        self.items = items
        self.by_id = {i.id.lower(): i for i in items if not i.existing}
        self.settings: dict[str, dict[str, Any]] = {}
        self.guessed: list[tuple[Item, str]] = []
        for item in items:
            if item.kind == "microsoft.web/sites/config" and item.parent is not None:
                self._site_settings(item)

    def _site_settings(self, item: Item) -> None:
        values = item.get("properties")
        if item.short_name.lower() == "appsettings" and isinstance(values, Mapping):
            self.settings.setdefault((item.parent or "").lower(), {}).update(values)

    def add(self, item: Item) -> None:
        """Store the facts of one item in its ``extra``."""
        known = _FACTS.get(item.kind)
        if known is not None:
            known(self, item)

    def find(self, id_: object) -> Item | None:
        """Return the item an id names."""
        return self.by_id.get(id_.lower()) if isinstance(id_, str) else None

    def children(self, item: Item, kind: str) -> list[Item]:
        """Return the children of an item that have a type ending in ``kind``."""
        wanted = f"{item.kind}/{kind.lower()}"
        return [i for i in self.items if i.kind == wanted and _same(i.parent, item.id)]

    def assume(self, item: Item, message: str) -> None:
        """Report a choice the template does not settle."""
        self.guessed.append((item, message))


def _same(left: str | None, right: str) -> bool:
    return left is not None and left.lower() == right.lower()


def _set(item: Item, name: str, value: Any, *paths: str) -> None:  # noqa: ANN401
    """Store a fact with the parameters behind the properties it was worked out from."""
    if value is None:
        return
    item.extra[name] = value
    trace = {p: d for path in paths for p, d in item.traces.get(path, {}).items()}
    if trace:
        item.traces[f"_.{name}"] = trace


def _calc(item: Item, function: str, *args: Any) -> Any:  # noqa: ANN401
    """Apply a template function, so unknown parts stay unknown."""
    try:
        return item.deployment.engine.evaluator.call(function, [_number(a) for a in args])
    except EvalError as exc:
        return failed(str(exc))


def _number(value: Any) -> Any:  # noqa: ANN401
    """Return a whole number written as text as the number, as Azure takes it."""
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) < 20:
        return int(value)
    return value


def _is(value: Any, flag: bool) -> bool:  # noqa: ANN401
    """Whether a property is ``flag``, also written as text (``"true"``)."""
    return value is flag or _lower(value) == str(flag).lower()


def _join(item: Item, *parts: Any) -> Any:  # noqa: ANN401
    """Join texts with underscores, as Terraform's combined SKU names are."""
    unknown = [p for p in parts if isinstance(p, Blank)]
    if unknown:
        return item.deployment.engine.evaluator.unknown("sku", parts, unknown)
    return "_".join(str(p) for p in parts)


def _lower(value: Any) -> str:  # noqa: ANN401
    return value.lower() if isinstance(value, str) else ""


# Virtual machines


@_facts("microsoft.compute/virtualmachines", "microsoft.compute/virtualmachinescalesets")
def _machine(facts: Facts, item: Item) -> None:
    base: tuple[str, ...] = ("properties",)
    if item.kind.endswith("scalesets"):
        base = ("properties", "virtualMachineProfile")
        count = item.get("sku", "capacity")
        _set(item, "instances", count, "sku.capacity")
    _set(item, "os", _os_of(facts, item, base))


def _os_of(facts: Facts, item: Item, base: tuple[str, ...]) -> str:
    """Tell Linux from Windows: Azure charges a licence with Windows."""
    if item.get(*base, "osProfile", "windowsConfiguration") is not None:
        return "Windows"
    if item.get(*base, "osProfile", "linuxConfiguration") is not None:
        return "Linux"
    told = _lower(item.get(*base, "storageProfile", "osDisk", "osType"))
    if told in ("windows", "linux"):
        return told.capitalize()
    image = item.get(*base, "storageProfile", "imageReference")
    if isinstance(image, Mapping):
        words = " ".join(_lower(read(image, k)) for k in ("publisher", "offer", "sku"))
        if any(w in words for w in ("windows", "sqlserver", "visualstudio", "sharepoint")):
            return "Windows"
        if isinstance(read(image, "publisher"), str):
            return "Linux"
    if item.get(*base, "licenseType") is not None:
        licence = _lower(item.get(*base, "licenseType"))
        if licence.startswith("windows"):
            return "Windows"
    if not item.existing and item.get(*base, "storageProfile") is not None:
        facts.assume(item, "the template does not say whether it runs Linux or Windows; Linux used")
    return "Linux"


# Kubernetes


@_facts("microsoft.containerservice/managedclusters")
def _cluster(_facts: Facts, item: Item) -> None:
    tier = item.get("sku", "tier")
    # "Paid" is the name the Standard tier had in older API versions.
    _set(item, "tier", "Standard" if _lower(tier) == "paid" else tier, "sku.tier")
    position = default_pool(item)
    pools = item.get("properties", "agentPoolProfiles")
    if position is not None:
        _set(item, "pool", _pool(item, pools[position]))
    elif isinstance(pools, Blank):
        _set(item, "pool", pools)


@_facts("microsoft.containerservice/managedclusters/agentpools")
def _node_pool(_facts: Facts, item: Item) -> None:
    body = item.get("properties")
    if isinstance(body, Mapping):
        for name, value in _pool(item, body).items():
            _set(item, name, value, f"properties.{name}")


def _pool(_item: Item, body: Mapping[str, Any]) -> dict[str, Any]:
    """Azure counts nodes in ``count``; an autoscaled pool may give only the smallest number.

    An ``osDiskSizeGB`` of 0 asks for the default size of the machine, as leaving it out does.
    https://learn.microsoft.com/en-us/azure/templates/microsoft.containerservice/managedclusters
    """
    count = read(body, "count")
    left_out = {"count"} | ({"osdisksizegb"} if _number(read(body, "osDiskSizeGB")) == 0 else set())
    kept = {k: v for k, v in body.items() if k.lower() not in left_out}
    return {**kept, "count": read(body, "minCount") if count is None else count}


# App Service


@_facts("microsoft.web/serverfarms")
def _plan(_facts: Facts, item: Item) -> None:
    kind = _lower(item.get("kind"))
    system = "Windows"
    if _is(item.get("properties", "reserved"), True) or "linux" in kind:
        system = "Linux"
    elif _is(item.get("properties", "hyperV"), True) or "xenon" in kind:
        system = "WindowsContainer"
    _set(item, "os", system)
    sku = item.get("sku")
    if isinstance(sku, str | Blank):
        _set(item, "sku", sku, "sku")
    else:
        size = item.get("sku", "name")
        _set(item, "sku", size if size is not None else item.get("sku", "size"), "sku.name")
    _set(item, "workers", item.get("sku", "capacity"), "sku.capacity")


@_facts("microsoft.web/sites", "microsoft.web/sites/slots")
def _site(facts: Facts, item: Item) -> None:
    owner = item
    if item.kind.endswith("/slots"):
        owner = facts.find(item.parent) or item
    kind = _lower(item.get("kind")) or _lower(owner.get("kind"))
    plan = facts.find(item.get("properties", "serverFarmId")) or facts.find(
        owner.get("properties", "serverFarmId")
    )
    linux = (
        "linux" in kind
        or _is(item.get("properties", "reserved"), True)
        or bool(item.get("properties", "siteConfig", "linuxFxVersion"))
        or (plan is not None and _plan_is_linux(plan))
    )
    system = "linux" if linux else "windows"
    if "workflowapp" in kind:
        role = "logic"
    elif item.get("properties", "functionAppConfig") is not None:
        role = "flex"
    elif "functionapp" in kind:
        role = f"{system}-function"
    else:
        role = f"{system}-web"
    slot = item.kind.endswith("/slots")
    _set(item, "role", f"{role}-slot" if slot else role)
    if slot:
        functions = "function" in role or role in ("logic", "flex")
        _set(item, "functionParent" if functions else "webParent", item.parent)
    else:
        plan_id = item.get("properties", "serverFarmId")
        _set(item, "logicPlan" if role == "logic" else "plan", plan_id)
    settings: dict[str, Any] = {}
    listed = item.get("properties", "siteConfig", "appSettings")
    for entry in listed if isinstance(listed, list) else []:
        if isinstance(entry, Mapping) and isinstance(read(entry, "name"), str):
            settings[read(entry, "name")] = read(entry, "value")
    settings.update(facts.settings.get(item.id.lower(), {}))
    _set(item, "settings", settings or (listed if isinstance(listed, Blank) else None))


def _plan_is_linux(plan: Item) -> bool:
    kind = _lower(plan.get("kind"))
    return _is(plan.get("properties", "reserved"), True) or "linux" in kind


# Databases

_DTU_SIZES: Final = {
    "standard": {10: "S0", 20: "S1", 50: "S2", 100: "S3", 200: "S4", 400: "S6", 800: "S7"}
    | {1600: "S9", 3000: "S12"},
    "premium": {125: "P1", 250: "P2", 500: "P4", 1000: "P6", 1750: "P11", 4000: "P15"},
}
"""The service objective behind a number of DTUs, from
https://learn.microsoft.com/en-us/azure/azure-sql/database/resource-limits-dtu-single-databases"""


@_facts("microsoft.sql/servers/databases")
def _sql_database(_facts: Facts, item: Item) -> None:
    name, capacity = item.get("sku", "name"), _number(item.get("sku", "capacity"))
    if name is None:
        older = item.get("properties", "requestedServiceObjectiveName")
        name = older if older is not None else item.get("properties", "edition")
    sku = name
    if isinstance(name, str) and not has_token(name):
        folded = name.lower()
        if folded in _DTU_SIZES:
            sizes = _DTU_SIZES[folded]
            if isinstance(capacity, int):
                sku = sizes.get(capacity, name)
            elif isinstance(capacity, Blank):
                sku = capacity
            elif capacity is None:
                sku = {"standard": "S0", "premium": "P1"}[folded]
        elif (capacity is not None and "_" in name and not name[-1:].isdigit()) or (
            capacity is not None and folded.endswith(("gen4", "gen5", "_fsv2", "_dc", "_m"))
        ):
            sku = _join(item, name, capacity)
    _set(item, "sku", sku, "sku.name", "sku.capacity")
    size = item.get("properties", "maxSizeBytes")
    if size is not None:
        _set(item, "gigabytes", _calc(item, "div", size, _GIB), "properties.maxSizeBytes")


_TIERS: Final = {"burstable": "B", "generalpurpose": "GP", "memoryoptimized": "MO"}
"""The short names Terraform puts before the size of a flexible server."""


@_facts("microsoft.dbforpostgresql/flexibleservers", "microsoft.dbformysql/flexibleservers")
def _flexible_server(_facts: Facts, item: Item) -> None:
    name, tier = item.get("sku", "name"), item.get("sku", "tier")
    if name is not None:
        short = _TIERS.get(_lower(tier)) or (tier if isinstance(tier, Blank) else None)
        if short is None:  # the size itself tells: B series, E series, or D series
            family = _lower(name).removeprefix("standard_")[:1]
            short = {"b": "B", "e": "MO"}.get(family, "GP")
        _set(item, "sku", _join(item, short, name), "sku.name", "sku.tier")
    size = item.get("properties", "storage", "storageSizeGB")
    if size is not None:
        megabytes = _calc(item, "mul", size, 1024)
        _set(item, "megabytes", megabytes, "properties.storage.storageSizeGB")
    mode = item.get("properties", "highAvailability", "mode")
    if mode is not None and _lower(mode) != "disabled":
        _set(item, "ha", mode, "properties.highAvailability.mode")
        zone = item.get("properties", "highAvailability", "standbyAvailabilityZone")
        _set(item, "haZone", zone or None)
    for name, fact in (("autoGrow", "autoGrow"), ("autoIoScaling", "ioScaling")):
        flag = item.get("properties", "storage", name)
        _set(item, fact, _lower(flag) == "enabled" if isinstance(flag, str) else flag)


@_facts("microsoft.documentdb/databaseaccounts")
def _cosmos(_facts: Facts, item: Item) -> None:
    if item.get("properties", "locations") is None:
        own = {"locationName": item.get("location"), "failoverPriority": 0}
        _set(item, "locations", [own], "location")
    else:
        _set(item, "locations", item.get("properties", "locations"))


# Storage


@_facts("microsoft.storage/storageaccounts")
def _storage(_facts: Facts, item: Item) -> None:
    sku = item.get("sku", "name")
    if sku is None:
        sku = item.get("properties", "accountType")
    if isinstance(sku, Blank):
        _set(item, "tier", sku, "sku.name")
        _set(item, "replication", sku, "sku.name")
    elif isinstance(sku, str) and "_" in sku:
        tier, _, copies = sku.partition("_")
        _set(item, "tier", tier, "sku.name")
        _set(item, "replication", copies.upper().replace("V2_", ""), "sku.name")


# Names made of a size and a number


@_facts("microsoft.apimanagement/service")
def _api_management(_facts: Facts, item: Item) -> None:
    name, count = item.get("sku", "name"), item.get("sku", "capacity")
    if name is not None:
        if count is None:
            count = 0 if _lower(name) == "consumption" else 1
        _set(item, "sku", _join(item, name, count), "sku.name", "sku.capacity")


@_facts("microsoft.network/publicipaddresses")
def _public_ip(_facts: Facts, item: Item) -> None:
    method = item.get("properties", "publicIPAllocationMethod")
    if method is None and _lower(item.get("sku", "name")) == "standard":
        method = "Static"  # the only method a Standard address allows
    _set(item, "method", method, "properties.publicIPAllocationMethod")


@_facts("microsoft.insights/diagnosticsettings")
def _diagnostics(_facts: Facts, item: Item) -> None:
    logs = item.get("properties", "logs")
    _set(item, "logs", [e for e in logs if _enabled(e)] if isinstance(logs, list) else logs)
    metrics = item.get("properties", "metrics")
    kept = [e for e in metrics if _enabled(e)] if isinstance(metrics, list) else metrics
    _set(item, "metrics", kept)


def _enabled(entry: Any) -> bool:  # noqa: ANN401
    return not isinstance(entry, Mapping) or not _is(read(entry, "enabled"), False)


# Networks


@_facts("microsoft.network/virtualnetworks/subnets")
def _subnet(_facts: Facts, item: Item) -> None:
    prefix = item.get("properties", "addressPrefix")
    if prefix is not None:
        _set(item, "prefixes", [prefix], "properties.addressPrefix")


@_facts("microsoft.network/loadbalancers/loadbalancingrules")
def _balancing_rule(_facts: Facts, item: Item) -> None:
    frontend = item.get("properties", "frontendIPConfiguration", "id")
    if isinstance(frontend, str):
        _set(item, "frontend", frontend.rpartition("/")[2])
    pool = item.get("properties", "backendAddressPool", "id")
    if pool is not None:
        _set(item, "pools", [pool])


@_facts("microsoft.network/privateendpoints")
def _private_endpoint(_facts: Facts, item: Item) -> None:
    found: list[Any] = []
    for name in ("privateLinkServiceConnections", "manualPrivateLinkServiceConnections"):
        listed = item.get("properties", name)
        if isinstance(listed, Blank):
            _set(item, "connections", listed)
            return
        found.extend(listed if isinstance(listed, list) else [])
    _set(item, "connections", found or None)


@_facts("microsoft.network/virtualhubs")
def _hub(_facts: Facts, item: Item) -> None:
    """A route server is a hub of the Standard kind that belongs to no virtual WAN.

    https://learn.microsoft.com/en-us/azure/route-server/quickstart-create-route-server-template
    """
    if not item.existing and item.get("properties", "virtualWan") is None:
        _set(item, "role", "RouteServer")


@_facts("microsoft.cdn/profiles")
def _cdn(_facts: Facts, item: Item) -> None:
    sku = item.get("sku", "name")
    _set(item, "edgeSku" if "frontdoor" in _lower(sku) else "cdnSku", sku, "sku.name")


# Children that need more than their parent


def _above(item: Item, kind: str) -> str | None:
    """Return the id of the resource of ``kind`` that an item is inside."""
    marker = f"/{kind}/"
    at = item.id.lower().find(marker.lower())
    if at < 0:
        return None
    end = item.id.find("/", at + len(marker))
    return item.id if end < 0 else item.id[:end]


def _inside(kind: str) -> FactFunction:
    def add(_facts: Facts, item: Item) -> None:
        id_ = _above(item, kind)
        if id_ is not None:
            _set(item, "account", id_)
            name = item.deployment.engine.blanks.value(id_.rpartition("/")[2])
            _set(item, "accountName", name)

    return add


for _type in ("blobservices/containers", "fileservices/shares", "queueservices/queues"):
    _FACTS[f"microsoft.storage/storageaccounts/{_type}"] = _inside("storageAccounts")
_FACTS["microsoft.storage/storageaccounts/tableservices/tables"] = _inside("storageAccounts")
for _type in ("sqldatabases/containers", "mongodbdatabases/collections", "gremlindatabases/graphs"):
    _FACTS[f"microsoft.documentdb/databaseaccounts/{_type}"] = _inside("databaseAccounts")


@_facts("microsoft.recoveryservices/vaults/backupfabrics/protectioncontainers/protecteditems")
def _protected_item(_facts: Facts, item: Item) -> None:
    id_ = _above(item, "vaults")
    if id_ is not None:
        _set(item, "vault", id_)
        _set(item, "vaultName", item.deployment.engine.blanks.value(id_.rpartition("/")[2]))


@_facts("microsoft.containerregistry/registries", "microsoft.appconfiguration/configurationstores")
def _with_replicas(facts: Facts, item: Item) -> None:
    kind = "replications" if "registries" in item.kind else "replicas"
    copies = facts.children(item, kind)
    _set(item, "replicas", [{"name": c.short_name, **c.body} for c in copies] or None)


# Storage by the terabyte


@_facts("microsoft.netapp/netappaccounts/capacitypools")
def _netapp_pool(_facts: Facts, item: Item) -> None:
    size = item.get("properties", "size")
    if size is not None:
        _set(item, "terabytes", _calc(item, "div", size, _GIB * 1024), "properties.size")


@_facts("microsoft.netapp/netappaccounts/capacitypools/volumes")
def _netapp_volume(_facts: Facts, item: Item) -> None:
    size = item.get("properties", "usageThreshold")
    if size is not None:
        _set(item, "gigabytes", _calc(item, "div", size, _GIB), "properties.usageThreshold")


@_facts("microsoft.sql/servers/elasticpools")
def _elastic_pool(_facts: Facts, item: Item) -> None:
    size = item.get("properties", "maxSizeBytes")
    if size is not None:
        _set(item, "gigabytes", _calc(item, "div", size, _GIB), "properties.maxSizeBytes")


# Messaging


@_facts("microsoft.eventhub/namespaces/eventhubs")
def _event_hub(_facts: Facts, item: Item) -> None:
    days = item.get("properties", "messageRetentionInDays")
    hours = _number(item.get("properties", "retentionDescription", "retentionTimeInHours"))
    if days is None and isinstance(hours, int):
        days = -(-hours // 24)
    _set(item, "retentionDays", days, "properties.messageRetentionInDays")


@_facts("microsoft.eventhub/clusters")
def _event_hub_cluster(_facts: Facts, item: Item) -> None:
    count = item.get("sku", "capacity")
    _set(item, "sku", _join(item, "Dedicated", 1 if count is None else count), "sku.capacity")


_TARGETS: Final = {
    "azurefunction": "functionTarget",
    "servicebusqueue": "queueTarget",
    "servicebustopic": "topicTarget",
    "eventhub": "hubTarget",
    "storagequeue": "storageTarget",
}
"""The fact that keeps the target of each kind of event subscription."""


@_facts(
    "microsoft.eventgrid/eventsubscriptions",
    "microsoft.eventgrid/systemtopics/eventsubscriptions",
)
def _event_subscription(_facts: Facts, item: Item) -> None:
    for name in ("destination", "deliveryWithResourceIdentity"):
        target = item.get("properties", name)
        if name != "destination" and isinstance(target, Mapping):
            target = item.get("properties", name, "destination")
        if not isinstance(target, Mapping):
            continue
        fact = _TARGETS.get(_lower(read(target, "endpointType")))
        inner = read(target, "properties")
        if fact is not None and isinstance(inner, Mapping):
            _set(item, fact, read(inner, "resourceId"))


# Analytics


@_facts("microsoft.datafactory/factories", "microsoft.synapse/workspaces")
def _managed_network(facts: Facts, item: Item) -> None:
    named = _lower(item.get("properties", "managedVirtualNetwork"))
    inside = facts.children(item, "managedVirtualNetworks")
    _set(item, "managedNetwork", True if named or inside else None)


@_facts("microsoft.datafactory/factories/integrationruntimes")
def _integration_runtime(_facts: Facts, item: Item) -> None:
    runtime = "azure"
    if _lower(item.get("properties", "type")) == "selfhosted":
        runtime = "selfhosted"
    elif item.get("properties", "typeProperties", "ssisProperties") is not None:
        runtime = "ssis"
    _set(item, "runtime", runtime)


@_facts("microsoft.datafactory/factories/linkedservices")
def _linked_service(_facts: Facts, item: Item) -> None:
    _set(item, "details", item.get("properties", "typeProperties"))


@_facts("microsoft.datafactory/factories/triggers")
def _factory_trigger(_facts: Facts, item: Item) -> None:
    if _lower(item.get("properties", "type")) == "blobeventstrigger":
        _set(item, "storageScope", item.get("properties", "typeProperties", "scope"))


@_facts("microsoft.datafactory/factories/managedvirtualnetworks/managedprivateendpoints")
def _factory_endpoint(_facts: Facts, item: Item) -> None:
    _set(item, "factory", _above(item, "factories"))


@_facts("microsoft.synapse/workspaces/bigdatapools")
def _spark_pool(_facts: Facts, item: Item) -> None:
    if not _is(item.get("properties", "autoScale", "enabled"), False):
        _set(item, "minNodes", item.get("properties", "autoScale", "minNodeCount"))
        _set(item, "maxNodes", item.get("properties", "autoScale", "maxNodeCount"))
    if not _is(item.get("properties", "autoPause", "enabled"), False):
        _set(item, "pauseDelay", item.get("properties", "autoPause", "delayInMinutes"))


@_facts("microsoft.databricks/workspaces")
def _databricks(_facts: Facts, item: Item) -> None:
    group = item.get("properties", "managedResourceGroupId")
    if isinstance(group, str):
        name = item.deployment.engine.blanks.value(group.rpartition("/")[2])
        _set(item, "managedGroup", name)


@_facts("microsoft.hdinsight/clusters")
def _hdinsight(_facts: Facts, item: Item) -> None:
    names = {"headnode": "head", "workernode": "worker", "zookeepernode": "zookeeper"}
    roles = item.get("properties", "computeProfile", "roles")
    for role in roles if isinstance(roles, list) else []:
        if isinstance(role, Mapping) and _lower(read(role, "name")) in names:
            _set(item, names[_lower(read(role, "name"))], dict(role))


@_facts("microsoft.machinelearningservices/workspaces/computes")
def _learning_compute(_facts: Facts, item: Item) -> None:
    if _lower(item.get("properties", "computeType")) == "computeinstance":
        _set(item, "instanceSize", item.get("properties", "properties", "vmSize"))


@_facts("microsoft.keyvault/vaults")
def _key_vault(_facts: Facts, item: Item) -> None:
    sku = item.get("properties", "sku", "name")
    _set(item, "sku", sku.lower() if isinstance(sku, str) else sku, "properties.sku.name")


@_facts("microsoft.cache/redisenterprise")
def _managed_redis(_facts: Facts, item: Item) -> None:
    name, count = item.get("sku", "name"), item.get("sku", "capacity")
    if name is not None and count is not None and _lower(name).startswith("enterprise"):
        joined = _join(item, name, count)
        name = joined.replace(f"_{count}", f"-{count}") if isinstance(joined, str) else joined
    _set(item, "sku", name, "sku.name", "sku.capacity")


@_facts("microsoft.authorization/roleassignments")
def _role_assignment(_facts: Facts, item: Item) -> None:
    role = item.get("properties", "roleDefinitionId")
    if isinstance(role, str):
        blanks = item.deployment.engine.blanks
        guid = blanks.show(role).rpartition("/")[2].lower()
        _set(item, "role", ROLES.get(guid), "properties.roleDefinitionId")
    _set(item, "scope", item.parent if item.parent is not None else item.deployment.place.id)
