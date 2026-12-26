"""The spellings Azure takes give the same resources, and so the same prices, as its own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.azure import arm, only, parse, write

from stackweight.parsers.azure.spelling import machine_size
from stackweight.pricing.published_specs import load_published_specs

DISK = {"diskSizeGB": 128, "managedDisk": {"storageAccountType": "Premium_LRS"}}
CASES: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {
    "azurerm_linux_virtual_machine": (
        "Microsoft.Compute/virtualMachines",
        {
            "properties": {
                "hardwareProfile": {"vmSize": "Standard_NC24ads_A100_v4"},
                "osProfile": {"linuxConfiguration": {}},
                "storageProfile": {"osDisk": DISK, "dataDisks": [{"lun": 0, **DISK}]},
            }
        },
        {"size": "Standard_NC24ads_A100_v4", "os_disk.storage_account_type": "Premium_LRS"},
    ),
    "azurerm_linux_virtual_machine_scale_set": (
        "Microsoft.Compute/virtualMachineScaleSets",
        {
            "sku": {"name": "Standard_D2s_v5", "capacity": 2},
            "properties": {
                "virtualMachineProfile": {
                    "osProfile": {"linuxConfiguration": {}},
                    "storageProfile": {"osDisk": DISK},
                }
            },
        },
        {"sku": "Standard_D2s_v5", "os_disk.storage_account_type": "Premium_LRS"},
    ),
    "azurerm_managed_disk": (
        "Microsoft.Compute/disks",
        {"sku": {"name": "StandardSSD_LRS"}, "properties": {"diskSizeGB": 64}},
        {"storage_account_type": "StandardSSD_LRS"},
    ),
    "azurerm_kubernetes_cluster": (
        "Microsoft.ContainerService/managedClusters",
        {
            "sku": {"name": "Base", "tier": "Standard"},
            "properties": {"agentPoolProfiles": [{"name": "a", "vmSize": "Standard_D2s_v5"}]},
        },
        {"sku_tier": "Standard", "default_node_pool.vm_size": "Standard_D2s_v5"},
    ),
    "azurerm_lb": (
        "Microsoft.Network/loadBalancers",
        {"sku": {"name": "Standard", "tier": "Global"}},
        {"sku": "Standard", "sku_tier": "Global"},
    ),
    "azurerm_public_ip": (
        "Microsoft.Network/publicIPAddresses",
        {"sku": {"name": "Standard"}, "properties": {"publicIPAllocationMethod": "Static"}},
        {"sku": "Standard", "allocation_method": "Static"},
    ),
    "azurerm_storage_account": (
        "Microsoft.Storage/storageAccounts",
        {"sku": {"name": "Standard_RAGRS"}, "kind": "StorageV2"},
        {
            "account_tier": "Standard",
            "account_replication_type": "RAGRS",
            "account_kind": "StorageV2",
        },
    ),
    "azurerm_postgresql_flexible_server": (
        "Microsoft.DBforPostgreSQL/flexibleServers",
        {
            "sku": {"name": "Standard_D2ds_v5", "tier": "GeneralPurpose"},
            "properties": {"highAvailability": {"mode": "ZoneRedundant"}},
        },
        {"sku_name": "GP_Standard_D2ds_v5", "high_availability.mode": "ZoneRedundant"},
    ),
    "azurerm_mssql_database": (
        "Microsoft.Sql/servers/databases",
        {"sku": {"name": "GP_S_Gen5", "capacity": 2}},
        {"sku_name": "GP_S_Gen5_2"},
    ),
    "azurerm_redis_cache": (
        "Microsoft.Cache/redis",
        {"properties": {"sku": {"name": "Premium", "family": "P", "capacity": 1}}},
        {"sku_name": "Premium", "family": "P"},
    ),
    "azurerm_service_plan": (
        "Microsoft.Web/serverfarms",
        {"sku": {"name": "P1mv3"}, "kind": "linux"},
        {"sku_name": "P1mv3"},
    ),
    "azurerm_container_registry": (
        "Microsoft.ContainerRegistry/registries",
        {"sku": {"name": "Premium"}},
        {"sku": "Premium"},
    ),
    "azurerm_servicebus_namespace": (
        "Microsoft.ServiceBus/namespaces",
        {"sku": {"name": "Standard"}},
        {"sku": "Standard"},
    ),
}


def _cased(value: Any, change: str) -> Any:
    if isinstance(value, dict):
        return {k: _cased(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [_cased(v, change) for v in value]
    return getattr(value, change)() if isinstance(value, str) else value


def _read(directory: Path, type_: str, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    name = "a/b" if kind.endswith("/databases") else "a"
    resource = {"type": kind, "apiVersion": "2024-01-01", "name": name, "location": "eastus"}
    write(directory, {"main.json": arm([{**resource, **body}])})
    found: dict[str, Any] = {}
    for key, value in only(parse(directory, "main.json"), type_).attributes.items():
        inner = value.value[0] if isinstance(value.value, list) and value.value else value.value
        found[key] = value.value
        if isinstance(inner, dict):
            found.update({f"{key}.{k}": v for k, v in inner.items()})
    return found


@pytest.mark.parametrize("change", ["lower", "upper", "title"])
@pytest.mark.parametrize("type_", CASES)
def test_choices_come_back_as_azure_writes_them(tmp_path: Path, type_: str, change: str) -> None:
    kind, body, wanted = CASES[type_]
    found = _read(tmp_path, type_, kind, _cased(body, change))
    assert {k: found.get(k) for k in wanted} == wanted


def test_the_disk_of_a_machine_keeps_its_kind(tmp_path: Path) -> None:
    kind, body, _ = CASES["azurerm_linux_virtual_machine"]
    found = _read(tmp_path, "azurerm_managed_disk", kind, _cased(body, "lower"))
    assert found["storage_account_type"] == "Premium_LRS"


def test_every_published_size_is_found_in_any_case() -> None:
    names = [
        *("Standard_D2s_v5", "Standard_DS2_v2", "Standard_M64-32ms", "Standard_NC4as_T4_v3"),
        *("Standard_NV6ads_A10_v5", "Standard_E32-8ads_v5", "Basic_A1", "Standard_B1ls"),
        *("Standard_ND96isr_H100_v5", "Standard_A2m_v2"),
    ]
    assert [machine_size(n.lower()) for n in names] == names
    assert [machine_size(n.upper()) for n in names] == names
    for name in load_published_specs("azure"):
        assert machine_size(name).lower() == name


@pytest.mark.parametrize("name", ["Standard_DC4as_cc_v5", "Standard_E4s_v4_ADHType1", "mine"])
def test_a_name_of_another_form_is_left_alone(name: str) -> None:
    assert machine_size(name) == name


def test_a_shared_value_is_not_changed_for_others(tmp_path: Path) -> None:
    """Two resources read one variable; the second is of a type with its own spelling."""
    sku = {"name": "standard"}
    base = {"apiVersion": "2024-01-01", "location": "eastus", "sku": "[variables('sku')]"}
    template = arm(
        [
            {**base, "type": "Microsoft.Network/loadBalancers", "name": "lb"},
            {**base, "type": "Microsoft.Search/searchServices", "name": "search"},
        ],
        variables={"sku": sku},
    )
    stack = parse(write(tmp_path, {"main.json": template}), "main.json")
    assert only(stack, "azurerm_lb").attributes["sku"].value == "Standard"
    assert only(stack, "azurerm_search_service").attributes["sku"].value == "standard"


def test_property_names_are_read_in_any_case(tmp_path: Path) -> None:
    pools = [
        {"Name": "user", "Count": 3, "VmSize": "Standard_D4s_v5", "Mode": "User"},
        {"Name": "main", "COUNT": 5, "VmSize": "Standard_D2s_v5", "Mode": "System"},
    ]
    disk = {"Lun": 0, "DiskSizeGB": 256, "ManagedDisk": {"StorageAccountType": "Premium_LRS"}}
    base = {"apiVersion": "2024-01-01", "location": "eastus"}
    cluster = "Microsoft.ContainerService/managedClusters"
    machine = "Microsoft.Compute/virtualMachines"
    template = arm(
        [
            {**base, "type": cluster, "name": "aks", "Properties": {"AgentPoolProfiles": pools}},
            {
                **base,
                "type": machine,
                "name": "vm",
                "properties": {
                    "storageProfile": {
                        "imageReference": {"Publisher": "MicrosoftWindowsServer"},
                        "DataDisks": [disk],
                    }
                },
            },
        ]
    )
    stack = parse(write(tmp_path, {"main.json": template}), "main.json")
    main = only(stack, "azurerm_kubernetes_cluster").attributes["default_node_pool"].value[0]
    assert (main["name"], main["node_count"], main["vm_size"]) == ("main", 5, "Standard_D2s_v5")
    user = only(stack, "azurerm_kubernetes_cluster_node_pool")
    assert (user.name, user.attributes["node_count"].value) == ("aks/user", 3)
    made = only(stack, "azurerm_managed_disk").attributes
    assert (made["disk_size_gb"].value, made["storage_account_type"].value) == (256, "Premium_LRS")
    assert only(stack, "azurerm_windows_virtual_machine").name == "vm"


def test_numbers_and_flags_may_be_written_as_text(tmp_path: Path) -> None:
    """Azure takes ``"128"`` for a number and ``"true"`` for a flag."""
    base = {"apiVersion": "2024-01-01", "location": "eastus"}
    server = "Microsoft.DBforPostgreSQL/flexibleServers"
    template = arm(
        [
            {
                **base,
                "type": server,
                "name": "pg",
                "sku": {"name": "Standard_D2ds_v5", "tier": "GeneralPurpose"},
                "properties": {"storage": {"storageSizeGB": "128"}},
            },
            {
                **base,
                "type": "Microsoft.Sql/servers/databases",
                "name": "a/b",
                "sku": {"name": "Standard", "capacity": "50"},
                "properties": {"maxSizeBytes": "268435456000"},
            },
            {
                **base,
                "type": "Microsoft.Web/serverfarms",
                "name": "plan",
                "sku": {"name": "P1v3"},
                "properties": {"reserved": "true"},
            },
        ]
    )
    stack = parse(write(tmp_path, {"main.json": template}), "main.json")
    storage = only(stack, "azurerm_postgresql_flexible_server").attributes["storage_mb"]
    assert storage.value == 131072
    database = only(stack, "azurerm_mssql_database").attributes
    assert (database["sku_name"].value, database["max_size_gb"].value) == ("S2", 250)
    assert only(stack, "azurerm_service_plan").attributes["os_type"].value == "Linux"
