"""Every service that is followed scales the same, whatever format its stack is written in."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import links_of
from support.scaling_everywhere import CASES, NOT_THERE, Case, arm, bicep

from stackweight.estimate.storage_growth import disk_of
from stackweight.kubernetes.pools import find_clusters
from stackweight.pricing.source import InstanceSpec
from stackweight.timeline.infra import read_group
from stackweight.timeline.links import Links, at
from stackweight.timeline.listed import listed, scaling_list
from stackweight.timeline.readers.azure_units import shared_units
from stackweight.timeline.rules import table_scaling

FORMATS = {
    "cloudformation": ("aws",),
    "arm": ("azure",),
    "bicep": ("azure",),
    "ansible": ("aws", "azure", "gcp"),
}
"""The providers whose resources a format can have."""
PLACES = frozenset(
    {"address", "type", "source", "group", "paid_by", "payer", "label", "measures", "facts"}
)
"""What names a resource, and differs with the names a format gives; not how it scales."""
SETTINGS = (
    "autoscale_settings", "throughput", "billing_mode", "read_capacity", "write_capacity",
    "stream_mode_details", "capacity_specification", "load_balancer_type",
)  # fmt: skip


SAMCONFIG = 'version = 0.1\n[default.deploy.parameters]\nregion = "us-east-1"\n'
TABLES = {"aws_dynamodb_table": "DynamoDB", "aws_keyspaces_table": "Keyspaces"}


def _texts(name: str, case: Case) -> dict[str, str]:
    """Return the case in each format it has, by the format's name."""
    out = {"terraform": case.terraform}
    if case.cloudformation:
        out["cloudformation"] = json.dumps(
            {"AWSTemplateFormatVersion": "2010-09-09", "Resources": case.cloudformation}
        )
    if case.azure:
        out["arm"], out["bicep"] = arm(case.azure), bicep(case.azure)
    if case.ansible:
        play = [{"hosts": "localhost", "connection": "local", "tasks": list(case.ansible)}]
        out["ansible"] = json.dumps(play)
    assert len(out) > 1, name
    return out


def _files(form: str, texts: dict[str, str]) -> dict[str, str]:
    """Return the files of a stack, with the region it goes to where the format has it apart."""
    if form == "terraform":
        return {form: 'provider "aws" {\n  region = "us-east-1"\n}\n' + texts[form]}
    if form == "cloudformation":
        return {form: texts[form], "samconfig.toml": SAMCONFIG}
    return {form: texts[form]}


PAIRS = [(n, form) for n, case in CASES.items() for form in _texts(n, case) if form != "terraform"]


@cache
def _prices() -> MemoryPrices:
    found = MemoryPrices()
    spec = InstanceSpec(vcpu=2, memory_gib=8, network_gbps=None, ebs_mbps=None)
    names = {"aws": ("m6i.large", "db.r6g.large", "cache.r7g.large", "ml.m5.xlarge"),
             "azure": ("Standard_D2s_v5",), "gcp": ("e2-standard-2",)}  # fmt: skip
    for provider, machines in names.items():
        for region in ("us-east-1", "westeurope", "europe-west1"):
            found.specs.update({(provider, m, region): spec for m in machines})
    return found


def _plain(value: Any) -> Any:
    """Return a value without the names of resources, so that two stacks can be compared."""
    if is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _plain(getattr(value, f.name)) for f in fields(value) if f.name not in PLACES
        }
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain(v) for v in value]
    return float(value) if isinstance(value, int) and not isinstance(value, bool) else value


def _nodes(links: Links, kind: str) -> list[Any]:
    """Return the node pools of every cluster, when the type is one of them."""
    if "node" not in kind and "kubernetes" not in kind:
        return []
    found = find_clusters(links.graph.resources, links.graph.edges)
    return [_plain(p) for cluster in found for p in cluster.pools]


def scales(links: Links, kind: str) -> list[dict[str, Any]]:
    """Return how every resource of a type scales, all that is read of it."""
    out = []
    for address in links.typed(kind):
        attrs, resource = links.attrs(address), links.graph.resources[address]
        disk = disk_of(resource)
        group = _plain(read_group(address, links, _prices()))
        payer = read_group(address, links, _prices()).payer or shared_units(address, links)
        out.append(
            {
                "group": group,
                "paid by": payer and links.graph.resources[payer].type,
                "table": [
                    _plain(table_scaling(address, links, f"{way}CapacityUnits", TABLES[kind]))
                    for way in ("Read", "Write")
                    if kind in TABLES
                ],
                "disk": disk and (disk.path, disk.size, disk.most, disk.copies),
                "nodes": _nodes(links, kind),
                "settings": {k: _plain(at(attrs, k)) for k in SETTINGS if k in attrs},
                "parts": [(e.what, e.state) for e in listed(resource.provider, kind)],
            }
        )
    return sorted(out, key=repr)


@pytest.mark.parametrize(("name", "form"), PAIRS)
def test_it_scales_as_in_terraform(tmp_path: Path, name: str, form: str) -> None:
    case = CASES[name]
    texts = _texts(name, case)
    first = scales(links_of(tmp_path / "terraform", _files("terraform", texts)), case.type)
    assert first, "the case has no such resource"
    kind = case.template_type if case.template_type and form in ("arm", "bicep") else case.type
    other = scales(links_of(tmp_path / form, _files(form, texts)), kind)
    assert other == first


def _followed(provider: str) -> Iterator[str]:
    return (e.key for e in scaling_list(provider) if e.state == "followed")


@pytest.mark.parametrize("form", FORMATS)
def test_every_followed_entry_has_a_case_or_a_reason(form: str) -> None:
    keys = {key for provider in FORMATS[form] for key in _followed(provider)}
    covered = {key for name, f in PAIRS if f == form for key in CASES[name].follows}
    reasons = NOT_THERE["arm" if form == "bicep" else form]
    assert covered <= keys
    assert not covered & reasons.keys()
    assert covered | reasons.keys() == keys
    assert all(reasons.values())


def test_a_ready_function_has_no_free_tier_in_a_template_either(tmp_path: Path) -> None:
    texts = _texts("lambda-ready", CASES["lambda-ready"])
    for form in ("terraform", "cloudformation"):
        links = links_of(tmp_path / form, _files(form, texts))
        (function,) = links.typed("aws_lambda_function")
        assert links.attrs(function)["provisioned_concurrency"] is True
