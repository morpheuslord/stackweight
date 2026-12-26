"""Write the choices in a template as Azure's reference does.

Azure takes ``premium_lrs`` for ``Premium_LRS`` and ``Standard_D2S_v5`` for ``Standard_D2s_v5``;
its prices and the cost models know one spelling. Only values whose meaning is certain are
rewritten: anything else stays as the template has it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.parsers.azure.items import Item

__all__ = ["machine_size", "settle"]

type _Speller = Callable[[str], str]

_SIZE: Final = re.compile(
    r"^(standard|basic)_([a-z]+)(\d+)(-\d+)?([a-z]*)((?:_(?:v\d{1,2}|[at]\d{1,3}|h\d{3}))*)$",
    re.IGNORECASE,
)
"""``Standard_NC24-6ads_A100_v4``: series, vCPUs, the vCPUs in use, features, GPU and version."""
_PLAN: Final = re.compile(r"^([bcdfipsy]|ep|fc|ws)(\d{1,2})(m?v\d)?$", re.IGNORECASE)
_DTU: Final = re.compile(r"^[sp]\d{1,2}$", re.IGNORECASE)


def machine_size(name: str) -> str:
    """Return the size of a virtual machine as Azure's price list writes it."""
    match = _SIZE.match(name)
    if match is None:
        return name
    parts = [
        p.lower() if p[:1] in "vV" and len(p) < 4 else p.upper() for p in match[6].split("_")[1:]
    ]
    head = f"{match[1].capitalize()}_{match[2].upper()}{match[3]}{match[4] or ''}"
    return "_".join([head + match[5].lower(), *parts])


def _one_of(*values: str) -> _Speller:
    known = {v.lower(): v for v in values}
    return lambda text: known.get(text.lower(), text)


def _plan(name: str) -> str:
    match = _PLAN.match(name)
    return name if match is None else f"{match[1]}{match[2]}".upper() + (match[3] or "").lower()


_SQL_TIERS: Final = _one_of("Basic", "Standard", "Premium", "Free", "ElasticPool")
_SQL_PARTS: Final = _one_of(
    *("GP", "BC", "HS", "S", "Gen4", "Gen5", "Gen8IM", "Gen8IH", "Fsv2", "DC", "M"),
)


def _sql(name: str) -> str:
    """``S0``, ``Standard`` or ``GP_S_Gen5_2``."""
    if _DTU.match(name):
        return name.upper()
    if "_" in name:
        return "_".join(_SQL_PARTS(p) for p in name.split("_"))
    return _SQL_TIERS(name)


_DISK: Final = _one_of(
    *("Standard_LRS", "StandardSSD_LRS", "StandardSSD_ZRS", "Premium_LRS", "Premium_ZRS"),
    *("PremiumV2_LRS", "UltraSSD_LRS"),
)
_STORAGE: Final = _one_of(
    *(f"{t}_{c}" for t in ("Standard", "StandardV2") for c in ("LRS", "ZRS", "GRS", "GZRS")),
    *("Standard_RAGRS", "Standard_RAGZRS", "Premium_LRS", "Premium_ZRS"),
    *("PremiumV2_LRS", "PremiumV2_ZRS"),
)
_TIERS: Final = _one_of("Free", "Basic", "Standard", "Premium", "Paid")
_NETWORK: Final = _one_of("Basic", "Standard", "StandardV2", "Gateway")
_REACH: Final = _one_of("Regional", "Global")
_SPOT: Final = _one_of("Spot", "Low", "Regular")
_LICENCE: Final = _one_of("Windows_Server", "Windows_Client", "None")

_PROFILE: Final[Mapping[str, _Speller]] = {
    "storageProfile.osDisk.managedDisk.storageAccountType": _DISK,
    "storageProfile.dataDisks.*.managedDisk.storageAccountType": _DISK,
    "priority": _SPOT,
    "licenseType": _LICENCE,
}
_POOL: Final[Mapping[str, _Speller]] = {
    "vmSize": machine_size,
    "osDiskType": _one_of("Managed", "Ephemeral"),
    "osType": _one_of("Linux", "Windows"),
    "scaleSetPriority": _SPOT,
}
_FLEXIBLE: Final[Mapping[str, _Speller]] = {
    "sku.name": machine_size,
    "properties.storage.type": _DISK,
    "properties.highAvailability.mode": _one_of("Disabled", "SameZone", "ZoneRedundant"),
}


def _under(base: str, paths: Mapping[str, _Speller]) -> dict[str, _Speller]:
    return {f"{base}.{path}": speller for path, speller in paths.items()}


_CHOICES: Final[Mapping[str, Mapping[str, _Speller]]] = {
    "microsoft.compute/virtualmachines": {
        "properties.hardwareProfile.vmSize": machine_size,
        **_under("properties", _PROFILE),
    },
    "microsoft.compute/virtualmachinescalesets": {
        "sku.name": machine_size,
        **_under("properties.virtualMachineProfile", _PROFILE),
    },
    "microsoft.compute/disks": {"sku.name": _DISK},
    "microsoft.containerservice/managedclusters": {
        "sku.name": _one_of("Base", "Automatic", "Basic"),
        "sku.tier": _TIERS,
        **_under("properties.agentPoolProfiles.*", _POOL),
    },
    "microsoft.containerservice/managedclusters/agentpools": _under("properties", _POOL),
    "microsoft.containerregistry/registries": {"sku.name": _TIERS},
    "microsoft.network/publicipaddresses": {
        "sku.name": _NETWORK,
        "sku.tier": _REACH,
        "properties.publicIPAllocationMethod": _one_of("Static", "Dynamic"),
        "properties.publicIPAddressVersion": _one_of("IPv4", "IPv6"),
    },
    "microsoft.network/loadbalancers": {"sku.name": _NETWORK, "sku.tier": _REACH},
    "microsoft.network/natgateways": {"sku.name": _NETWORK},
    "microsoft.storage/storageaccounts": {
        "sku.name": _STORAGE,
        "kind": _one_of("StorageV2", "Storage", "BlobStorage", "BlockBlobStorage", "FileStorage"),
        "properties.accessTier": _one_of("Hot", "Cool", "Cold", "Premium"),
    },
    "microsoft.dbforpostgresql/flexibleservers": _FLEXIBLE,
    "microsoft.dbformysql/flexibleservers": _FLEXIBLE,
    "microsoft.sql/servers/databases": {"sku.name": _sql},
    "microsoft.cache/redis": {
        "properties.sku.name": _TIERS,
        "properties.sku.family": _one_of("C", "P"),
    },
    "microsoft.web/serverfarms": {"sku.name": _plan},
    "microsoft.operationalinsights/workspaces": {
        "properties.sku.name": _one_of("PerGB2018", "CapacityReservation", "Free", "Standalone"),
    },
    "microsoft.servicebus/namespaces": {"sku.name": _TIERS},
    "microsoft.eventhub/namespaces": {"sku.name": _TIERS},
}
"""How each choice that decides a price is written, by type and path. ``*`` is every item."""


def settle(item: Item) -> None:
    """Rewrite the choices of one resource in Azure's own spelling."""
    for path, speller in _CHOICES.get(item.kind, {}).items():
        _rewrite(item.body, path.split("."), speller)


def _rewrite(holder: Any, path: list[str], speller: _Speller) -> None:  # noqa: ANN401
    head, rest = path[0], path[1:]
    keys: list[Any] = []
    if head == "*" and isinstance(holder, list):
        keys = list(range(len(holder)))
    elif isinstance(holder, dict):
        keys = [k for k in holder if isinstance(k, str) and k.lower() == head.lower()]
    for key in keys:
        value = holder[key]
        if not rest:
            if isinstance(value, str):
                holder[key] = speller(value)
        elif isinstance(value, dict | list):
            # A value may be shared with a parameter or another copy, so it is never changed.
            holder[key] = value = value.copy()
            _rewrite(value, rest, speller)
