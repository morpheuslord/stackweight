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
from typing import Any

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
    assert {t for spec in SPECS.values() for t in canonical(spec)} <= TERRAFORM_TYPES


def test_every_priced_type_can_be_written_in_a_template() -> None:
    mapped = {t for spec in SPECS.values() for t in canonical(spec)}
    priced = {t for t in CATALOG.known_types() if t.startswith("azurerm_")} - CATALOG.free_types()
    assert priced
    assert priced <= mapped


def test_free_azure_types_are_mapped_or_have_no_type_of_their_own() -> None:
    mapped = {t for spec in SPECS.values() for t in canonical(spec)}
    free = {t for t in CATALOG.free_types() if t.startswith("azurerm_")}
    assert free - mapped == {
        # One Azure type stands for all kinds of dataset and linked service.
        "azurerm_data_factory_dataset_parquet",
        "azurerm_data_factory_linked_service_azure_blob_storage",
        # A container in Azure, whether or not the account has a hierarchical namespace.
        "azurerm_storage_data_lake_gen2_filesystem",
        # Made through the workspace's own endpoint, not by a template.
        "azurerm_synapse_role_assignment",
    }


def test_every_mapping_cites_its_page() -> None:
    base = "https://learn.microsoft.com/en-us/azure/templates/"
    for key, spec in SPECS.items():
        if key not in WITHOUT_SCHEMA:
            assert spec.docs.startswith(base), key
            assert (base + key).startswith(spec.docs), key  # a part cites the page it is on
