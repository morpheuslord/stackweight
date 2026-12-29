"""Services of Azure and Google Cloud that have a switch and a list of their own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.running import asset, edge, write

from stackweight.security import read_cloudg
from stackweight.security.gates import Doors

SUBSCRIPTION = "/subscriptions/1/resourceGroups/shop/providers"
OPEN = {"public_network_access": "Enabled", "properties": {"state": "Ready"}}
OFFICE = "203.0.113.0/24"
COMPUTE = "//compute.googleapis.com/projects/shop"


def answer(folder: Path, provider: str, kind: str, data: dict[str, Any]) -> tuple[str, str, str]:
    """Return whether the internet gets to a resource, on which ports, and why."""
    where = (
        {"identifier": f"{SUBSCRIPTION}/{kind}/it", "resource_type": kind}
        if provider == "azure"
        else {"identifier": f"//{kind.partition('/')[0]}/projects/shop/it", "gcp_asset_type": kind}
    )
    identifier = where.pop("identifier")
    live = read_cloudg(write(folder, [asset(provider, identifier, "it", **where, **data)]))
    found = Doors(live).verdict(live.resources[0])
    assert found is not None
    return found.internet, found.ports.text(), found.because


AZURE: list[tuple[str, dict[str, Any], str, str]] = [
    ("Microsoft.Storage/storageAccounts", {"properties": {"kind": "x"}}, "yes", "443"),
    ("Microsoft.Storage/storageAccounts", {}, "unknown", ""),
    ("Microsoft.Storage/storageAccounts", {"public_network_access": "Disabled"}, "no", ""),
    ("Microsoft.Storage/storageAccounts", {**OPEN, "network_default_action": "Deny"}, "no", ""),
    (
        "Microsoft.KeyVault/vaults",
        {**OPEN, "network_default_action": "Deny", "ip_rules": [OFFICE]},
        *("no", ""),
    ),
    ("Microsoft.DocumentDB/databaseAccounts", {**OPEN}, "yes", "443"),
    ("Microsoft.DocumentDB/databaseAccounts", {**OPEN, "ip_rules": [OFFICE]}, "no", ""),
    ("Microsoft.DocumentDB/databaseAccounts", {**OPEN, "vnet_filter": True}, "no", ""),
    ("Microsoft.ServiceBus/namespaces", OPEN, "unknown", ""),
    ("Microsoft.Cache/redis", OPEN, "unknown", ""),
    ("Microsoft.Web/sites", {**OPEN, "access_restrictions": []}, "yes", "80, 443"),
    (
        "Microsoft.Web/sites",
        {**OPEN, "https_only": True, "access_restrictions": [{"ip": "Any", "action": "Allow"}]},
        *("yes", "443"),
    ),
    (
        "Microsoft.Web/sites",
        {
            **OPEN,
            "access_restrictions": [
                {"ip": OFFICE, "action": "Allow"},
                {"ip": "Any", "action": "Deny"},
                {"ip": "Any", "action": "Allow", "scm": True},
            ],
        },
        *("no", ""),
    ),
    ("Microsoft.Web/sites", OPEN, "unknown", ""),
    ("Microsoft.App/containerApps", {}, "unknown", ""),
    ("Microsoft.App/containerApps", {"properties": {"a": 1}}, "no", ""),
    (
        "Microsoft.App/containerApps",
        {"properties": {"a": 1}, "ingress_external": True},
        "unknown",
        "",
    ),
    ("Microsoft.ContainerService/managedClusters", {}, "unknown", ""),
    ("Microsoft.ContainerService/managedClusters", {"properties": {"a": 1}}, "yes", "443"),
    (
        "Microsoft.ContainerService/managedClusters",
        {"properties": {"a": 1}, "api_server_authorized_ip_ranges": [OFFICE]},
        *("no", ""),
    ),
    (
        "Microsoft.ContainerService/managedClusters",
        {"properties": {"apiServerAccessProfile": {"enablePrivateCluster": True}}},
        *("no", ""),
    ),
    ("Microsoft.Cdn/profiles", {}, "yes", "80, 443"),
    ("Microsoft.Network/loadBalancers", {"frontend_public_ip_ids": []}, "no", ""),
    ("Microsoft.Network/loadBalancers", {"frontend_public_ip_ids": ["ip"]}, "unknown", ""),
    ("Microsoft.Network/applicationGateways", {}, "unknown", ""),
    ("Microsoft.Compute/virtualMachineScaleSets", {}, "unknown", ""),
]
PUBLIC = {"public_endpoint": True, "master_authorized_networks_enabled": True}
GOOGLE: list[tuple[str, dict[str, Any], str, str]] = [
    ("storage.googleapis.com/Bucket", {"public_access": [{"member": "allUsers"}]}, "yes", "443"),
    (
        "storage.googleapis.com/Bucket",
        {"public_access": [{"member": "allUsers"}], "public_access_prevention": "enforced"},
        *("no", ""),
    ),
    ("storage.googleapis.com/Bucket", {}, "no", ""),
    ("redis.googleapis.com/Instance", {}, "no", ""),
    ("run.googleapis.com/Service", {"ingress": "all"}, "yes", "443"),
    ("run.googleapis.com/Service", {}, "unknown", ""),
    ("sqladmin.googleapis.com/Instance", {}, "unknown", ""),
    (
        "sqladmin.googleapis.com/Instance",
        {"public_ip_enabled": True, "authorized_networks": [OFFICE]},
        *("no", ""),
    ),
    ("container.googleapis.com/Cluster", {}, "unknown", ""),
    (
        "container.googleapis.com/Cluster",
        {**PUBLIC, "master_authorized_networks": ["0.0.0.0/0"]},
        *("yes", "443"),
    ),
    (
        "container.googleapis.com/Cluster",
        {**PUBLIC, "master_authorized_networks": [OFFICE]},
        *("unknown", ""),
    ),
    ("compute.googleapis.com/ForwardingRule", {}, "unknown", ""),
    ("compute.googleapis.com/ForwardingRule", {"load_balancing_scheme": "INTERNAL"}, "no", ""),
    ("compute.googleapis.com/ForwardingRule", {"load_balancing_scheme": "EXTERNAL"}, "unknown", ""),
    (
        "compute.googleapis.com/ForwardingRule",
        {"load_balancing_scheme": "EXTERNAL", "ports": ["53-53"], "ip_protocol": "UDP"},
        *("yes", "udp 53"),
    ),
]


@pytest.mark.parametrize(
    ("provider", "kind", "data", "internet", "ports"),
    [("azure", *row) for row in AZURE] + [("gcp", *row) for row in GOOGLE],
)
def test_a_service_says_whom_it_lets_in(
    tmp_path: Path, provider: str, kind: str, data: dict[str, Any], internet: str, ports: str
) -> None:
    found, on, because = answer(tmp_path, provider, kind, data)
    assert (found, on) == (internet, ports), because


@pytest.mark.parametrize(
    ("hop", "internet"), [("VirtualAppliance", "unknown"), ("Internet", "yes")]
)
def test_replies_that_go_through_another_machine_are_not_certain(
    tmp_path: Path, hop: str, internet: str
) -> None:
    here = f"{SUBSCRIPTION}/Microsoft.Network"
    ids = {n: f"{here}/{n}" for n in ("card", "group", "table", "subnet", "ip")}
    rule = {
        "access": "Allow",
        "priority": 100,
        "protocol": "Tcp",
        "source_address_prefixes": ["*"],
        "destination_port_ranges": ["22"],
        "destination_address_prefixes": ["10.0.0.0/8"],
    }

    def of(kind: str, name: str, **more: Any) -> dict[str, Any]:
        return asset("azure", ids[name], name, resource_type=f"Microsoft.Network/{kind}", **more)

    rows = [
        asset(
            "azure",
            f"{SUBSCRIPTION}/Microsoft.Compute/web",
            "web",
            resource_type="Microsoft.Compute/virtualMachines",
            network_interfaces=[ids["card"]],
        ),
        of(
            "networkInterfaces",
            "card",
            subnet_id=ids["subnet"],
            public_ip_ids=[ids["ip"]],
            private_ips=["10.0.0.4"],
        ),
        of("networkSecurityGroups", "group", ingress_rules=[rule]),
        of(
            "routeTables",
            "table",
            routes=[{"address_prefix": "0.0.0.0/0", "next_hop_type": hop}],
        ),
        of("virtualNetworks/subnets", "subnet", nsg_id=ids["group"], route_table=ids["table"]),
    ]
    live = read_cloudg(write(tmp_path, rows))
    [web] = [r for r in live.resources if r.name == "web"]
    found = Doors(live).verdict(web)
    assert found is not None
    assert found.internet == internet


def test_a_policy_of_the_network_leaves_the_answer_open(tmp_path: Path) -> None:
    network, policy = f"{COMPUTE}/networks/shop", f"{COMPUTE}/firewallPolicies/all"
    machine, route = f"{COMPUTE}/instances/web", f"{COMPUTE}/routes/default"

    def of(kind: str, identifier: str, name: str, **more: Any) -> dict[str, Any]:
        whole = f"compute.googleapis.com/{kind}"
        return asset("gcp", identifier, name, gcp_asset_type=whole, **more)

    rows = [
        of("Network", network, "shop"),
        of("NetworkFirewallPolicy", policy, "all", ingress_rules=[{"action": "deny"}]),
        of("Route", route, "default", to_internet=True),
        of("Instance", machine, "web", public_ips=["198.51.100.7"], networks=[network]),
    ]
    links = [edge(policy, network, "GOVERNS"), edge(route, network, "ATTACHED_TO")]
    live = read_cloudg(write(tmp_path, rows, links))
    [web] = [r for r in live.resources if r.name == "web"]
    found = Doors(live).verdict(web)
    assert found is not None
    assert found.internet == "unknown"
    assert found.because == "the firewall policy of its network was not read"
