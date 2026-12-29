"""The mapping files against the official schemas and the catalog.

``schema_names.jsonl`` is an extract of property names, and nothing else, from the resource
schemas that Microsoft publishes for Bicep (github.com/Azure/bicep-types-az, main branch, read
2026-12-25). It holds the newest stable version of each mapped type, and an older one where a
mapping also reads properties of that version. A mapping path that is not in it is a typing
mistake or a property that Azure does not have.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest

from stackweight.catalog.loader import Catalog
from stackweight.parsers.azure.build import mappings
from stackweight.parsers.azure.inline import ATTACHED_DISK
from stackweight.parsers.mapped.schema import Lookup, Nested, TypeSpec

HERE = Path(__file__).parent
SCHEMAS = {
    entry["type"].lower(): entry["names"]
    for line in (HERE / "schema_names.jsonl").read_text(encoding="utf-8").splitlines()
    for entry in [json.loads(line)]
}
TERRAFORM_TYPES = {
    line
    for line in (HERE / "azurerm_types.txt").read_text(encoding="utf-8").splitlines()
    if not line.startswith("#")
}
WITHOUT_SCHEMA = {
    f"microsoft.compute/virtualmachines/{ATTACHED_DISK.lower()}",  # made while reading
    "microsoft.network/loadbalancers/inboundnatpools",  # exists only inside a load balancer
}
SHARED = {"location", "tags"}
"""Read from every resource, also from child types that have neither."""
CATALOG = Catalog.load_builtin()
SPECS = {key: spec for key, (_, spec) in mappings()._types.items()}


def _own(spec: Any, base: str) -> Iterator[str]:
    """Yield the paths an attribute reads."""
    if isinstance(spec, str):
        yield _joined(base, spec)
    elif isinstance(spec, list):
        for path in spec:
            yield _joined(base, path)
    elif isinstance(spec, Lookup):
        yield from _own(spec.source, base)
    elif isinstance(spec, Nested):
        inside = base
        if spec.each is not None:
            yield _joined(base, spec.each)
            inside = f"{_joined(base, spec.each)}.*"
        for value in spec.attributes.values():
            yield from _own(value, inside)


def _joined(base: str, path: str) -> str:
    if path.startswith("^"):
        return path[1:]
    if path == ".":
        return base
    return f"{base}.{path}" if base else path


def paths(spec: TypeSpec) -> set[str]:
    """Return every path of the Azure resource that a mapping reads."""
    found = {p for value in spec.attributes.values() for p in _own(value, "")}
    found.update(r.path for r in spec.references)
    place = spec.placement
    found.update([*place.region, *place.zone, *place.network, *place.subnet])
    for child in spec.children:
        base = f"{child.each}.*" if child.each else ""
        found.update(p for p in (child.each, child.when) if p)
        found.update(p for value in child.attributes.values() for p in _own(value, base))
        found.update(_joined(base, r.path) for r in child.references)
    outside = {p for p in found if p.startswith("_") or "._." in p}
    return {re.sub(r"\.\d+(?=\.|$)", ".*", p) for p in found - outside} - SHARED


def exists(names: dict[str, list[str]], path: str) -> bool:
    """Whether a schema has a path. Azure compares property names without case."""
    folded = {k.lower(): {n.lower() for n in v} for k, v in names.items()}
    parts = path.lower().split(".")
    at = ""
    for part in parts:
        given = folded.get(at, set())
        if part not in given and "*" not in given:
            return False
        at = f"{at}.{part if part in given else '*'}".lstrip(".")
    return True


@pytest.mark.parametrize("key", sorted(SPECS.keys() - WITHOUT_SCHEMA))
def test_every_property_is_in_the_schema(key: str) -> None:
    missing = {p for p in paths(SPECS[key]) if not exists(SCHEMAS[key], p)}
    assert missing == set()


def test_the_check_notices_a_wrong_name() -> None:
    names = SCHEMAS["microsoft.compute/disks"]
    assert exists(names, "properties.diskSizeGB")
    assert not exists(names, "properties.diskSizeGb2")


def canonical(spec: TypeSpec) -> set[str]:
    found = {spec.type, *(c.type for c in spec.children)}
    if spec.type_choice is not None:
        found.update(spec.type_choice.values.values())
    return found


def test_every_canonical_type_is_an_azurerm_type() -> None:
    # Version 4 of the provider dropped the single servers; the catalog still prices them.
    dropped = {f"azurerm_{name}_server" for name in ("mariadb", "mysql", "postgresql")}
    assert mapped_types() - dropped <= TERRAFORM_TYPES
    assert dropped <= CATALOG.known_types()


OTHER_NAME: Final = {
    # What the pods of a Kubernetes workload on AKS virtual nodes are billed as.
    "azurerm_kubernetes_virtual_pod",
    # Older Terraform names of an Azure type that is mapped to the newer one.
    *("azurerm_app_service_plan", "azurerm_function_app", "azurerm_static_site"),
    *("azurerm_sql_database", "azurerm_sql_managed_instance"),
    *("azurerm_virtual_machine", "azurerm_virtual_machine_scale_set"),
    *("azurerm_orchestrated_virtual_machine_scale_set", "azurerm_key_vault_certificate"),
    "azurerm_monitor_scheduled_query_rules_alert",
    # A setting of the app in a template, read there.
    *("azurerm_app_service_certificate_binding", "azurerm_app_service_custom_hostname_binding"),
    "azurerm_app_service_slot_custom_hostname_binding",
    # One Azure type for four services, of which only this one has a Terraform name.
    "azurerm_cosmosdb_sql_dedicated_gateway",
    # A template writes its pool, with the machines, as a resource of its own.
    "azurerm_horizondb_cluster",
    "azurerm_service_fabric_managed_cluster",
    # A property of another resource in a template.
    "azurerm_active_directory_domain_service_replica_set",
    "azurerm_virtual_machine_implicit_data_disk_from_source",
    # Several Terraform types for one Azure type, which is mapped to the most common of them.
    *("azurerm_bot_channels_registration", "azurerm_bot_web_app"),
    *("azurerm_arc_kubernetes_cluster_extension", "azurerm_arc_kubernetes_flux_configuration"),
    "azurerm_site_recovery_vmware_replicated_vm",
    *(
        f"azurerm_oracle_autonomous_database_{name}"
        for name in (
            *("clone_from_backup", "clone_from_database"),
            "cross_region_disaster_recovery",
        )
    ),
    *(
        f"azurerm_palo_alto_next_generation_firewall_virtual_{name}"
        for name in (
            *("hub_local_rulestack", "hub_panorama", "hub_strata_cloud_manager"),
            *("network_panorama", "network_strata_cloud_manager"),
        )
    ),
}
"""Types a cost model exists for that no template gives under that name."""


def test_every_priced_type_can_be_written_in_a_template() -> None:
    priced = {t for t in CATALOG.known_types() if t.startswith("azurerm_")} - CATALOG.free_types()
    assert priced - mapped_types() == OTHER_NAME


def test_mapped_types_without_a_price_are_listed() -> None:
    """The list says what still shows as not priced, so it has to shrink with every new model."""
    listed = (HERE / "types_without_price.txt").read_text(encoding="utf-8").splitlines()
    unpriced = {line for line in listed if not line.startswith("#")}
    assert mapped_types() - CATALOG.known_types() == unpriced


def mapped_types() -> set[str]:
    return {t for spec in SPECS.values() for t in canonical(spec)}


def test_every_mapping_cites_its_page() -> None:
    base = "https://learn.microsoft.com/en-us/azure/templates/"
    for key, spec in SPECS.items():
        if key not in WITHOUT_SCHEMA:
            assert spec.docs.startswith(base), key
            assert (base + key).startswith(spec.docs), key  # a part cites the page it is on
