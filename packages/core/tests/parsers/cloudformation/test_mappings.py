"""Every mapping against the names AWS publishes and against the catalog.

``schema_names.json`` holds property names cut out of the official registry schemas by
``tools/cloudformation_names.py``, which says where they come from. A path that is not in it
is a typing error in the mapping, or a new type for which the extract has to be made again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any, Final

import pytest

from stackweight.catalog.loader import Catalog
from stackweight.parsers.cloudformation.hooks import HOOKS
from stackweight.parsers.cloudformation.mappings import builtin_mappings
from stackweight.parsers.mapped.build import spec_paths, type_paths
from stackweight.parsers.mapped.schema import AttrSpec, Cast, Hook, Nested, TypeSpec

EXTRACT = Path(__file__).parents[2] / "fixtures" / "cloudformation" / "schema_names.json"
WITHOUT_PRICE = EXTRACT.with_name("types_without_price.txt")
DATA = Path(__file__).parents[3] / "src" / "stackweight" / "catalog" / "data"
MAPPED: Final = builtin_mappings().types()

SHORT_PAGES: Final = {
    "AWS::AutoScaling::AutoScalingGroup",
    "AWS::EC2::SubnetNetworkAclAssociation",
    "AWS::ElasticLoadBalancing::LoadBalancer",
}
"""Types whose page has a shorter name than the type."""

FREE_FORM: Final = {"object", "text"}
"""Kinds that may hold a document of their own, so a path may go on inside them."""


@cache
def extract() -> dict[str, Any]:
    data = json.loads(EXTRACT.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def spec_of(name: str) -> TypeSpec:
    found = builtin_mappings().get(name)
    assert found is not None
    return found[1]


def kind_at(shape: Any, path: str) -> Any:
    """Return the shape at a path, or ``None`` when the schema has no such property."""
    for part in path.split("."):
        if isinstance(shape, str):
            return "object" if shape in FREE_FORM else None
        if part == "*" or part.isdigit():
            if not isinstance(shape, list):
                return None
            shape = shape[0]
            continue
        if isinstance(shape, list):
            shape = shape[0]
        if not isinstance(shape, dict):
            return "object" if shape in FREE_FORM else None
        if part not in shape:
            return None
        shape = shape[part]
    return shape


def checked_paths(spec: TypeSpec) -> Iterator[str]:
    for path in type_paths(spec):
        head = path.split(".", 1)[0]
        # "_VpcId" is filled in by the parser; a name may come from the tag "Tags.Name".
        if not head.startswith("_") and not re.fullmatch(r"\w*Tags\.\w+", path):
            yield path.removesuffix(".*") if path.endswith(".*") else path


@pytest.mark.parametrize("name", MAPPED)
def test_every_property_read_is_in_the_official_schema(name: str) -> None:
    shape = extract()["types"].get(name)
    assert shape is not None, f"{name}: run tools/cloudformation_names.py"
    missing = sorted({p for p in checked_paths(spec_of(name)) if kind_at(shape, p) is None})
    assert missing == []


def _copied(attributes: dict[str, AttrSpec], within: str = "") -> Iterator[tuple[str, str]]:
    """Yield (attribute, path) of every value that is copied as it is written."""
    for attribute, spec in attributes.items():
        if isinstance(spec, Nested):
            inner = f"{within}{spec.each}.*." if spec.each else within
            yield from _copied(spec.attributes, inner)
        elif isinstance(spec, str | list) and not isinstance(spec, Cast):
            for path in spec_paths(spec):
                yield attribute, path[1:] if path.startswith("^") else within + path


@pytest.mark.parametrize("name", MAPPED)
def test_numbers_and_switches_are_read_as_such(name: str) -> None:
    """A parameter's value is text, so ``Size: !Ref Size`` gives "20" where 20 is meant."""
    shape = extract()["types"][name]
    spec = spec_of(name)
    values = list(_copied(spec.attributes))
    for child in spec.children:
        values += _copied(child.attributes, f"{child.each}.*." if child.each else "")
    wrong = [
        f"{attribute}: {path} is {kind_at(shape, path)}"
        for attribute, path in values
        if not path.startswith("_") and kind_at(shape, path) in ("whole", "number", "bool")
    ]
    assert wrong == []


@pytest.mark.parametrize("name", MAPPED)
def test_every_type_names_its_own_page(name: str) -> None:
    if name in SHORT_PAGES:
        return
    spec = spec_of(name)
    assert spec.docs.startswith("https://docs.aws.amazon.com/AWSCloudFormation/latest/")
    words = [w.lower() for w in name.split("::")[1:]]
    assert words[-1] in re.sub(r"[-_]", "", spec.docs.lower()), spec.docs


def test_hooks_exist() -> None:
    def used(attributes: dict[str, AttrSpec]) -> Iterator[str]:
        for spec in attributes.values():
            if isinstance(spec, Hook):
                yield spec.hook
            elif isinstance(spec, Nested):
                yield from used(spec.attributes)

    names = {
        hook
        for name in MAPPED
        for part in (spec_of(name), *spec_of(name).children)
        for hook in used(part.attributes)
    }
    assert names <= set(HOOKS)
    assert set(HOOKS) == names


def test_free_types_exist_and_are_not_mapped_too() -> None:
    free = builtin_mappings().free_types()
    # CDK writes this one itself, to count what is used; it is not a registry type.
    assert set(free) - {"AWS::CDK::Metadata"} == set(extract()["free"])
    assert not set(free) & set(MAPPED)


# Canonical types


NOT_IN_TERRAFORM: Final = {
    "aws_autoscaling_warm_pool": "Terraform writes it inside aws_autoscaling_group",
    "aws_cloudwatch_metric_anomaly_detector": "the Terraform provider has no such resource",
    "aws_lambda_version": "Terraform makes versions with publish = true on the function",
}
"""Names made up in Terraform's style for what only CloudFormation has as a resource."""


def known_types() -> set[str]:
    """Return the AWS types the catalog prices, lists as free or has edges and rules for."""
    known = {t for t in Catalog.load_builtin().known_types() if t.startswith("aws_")}
    for path in (DATA / "aws").rglob("*.yaml"):
        known.update(re.findall(r"\baws_[a-z0-9_]+\b", path.read_text(encoding="utf-8")))
    return known


def canonical_types() -> set[str]:
    out = set()
    for name in MAPPED:
        spec = spec_of(name)
        out |= {spec.type, *(c.type for c in spec.children)}
        if spec.type_choice is not None:
            out |= {*spec.type_choice.values.values(), spec.type_choice.present or spec.type}
    return out


def test_canonical_types_are_ones_the_catalog_knows() -> None:
    lines = WITHOUT_PRICE.read_text(encoding="utf-8").splitlines()
    unpriced = {line for line in lines if not line.startswith("#")}
    assert canonical_types() - known_types() - unpriced - set(NOT_IN_TERRAFORM) == set()


def test_everything_priced_can_come_from_a_template() -> None:
    priced = {m.type for m in Catalog.load_builtin().cost_models() if m.type.startswith("aws_")}
    assert priced - canonical_types() == set()
