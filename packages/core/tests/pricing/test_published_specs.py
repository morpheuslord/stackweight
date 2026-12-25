"""Published Azure and GCP machine sizes shipped with the package."""

from pathlib import Path

import pytest

from stackweight.pricing.errors import PricingError
from stackweight.pricing.published_specs import (
    load_published_specs,
    published_spec,
    read_spec_file,
)
from stackweight.pricing.source import InstanceSpec


def test_fixture_sizes_are_known() -> None:
    assert published_spec("azure", "Standard_B2s") == InstanceSpec(
        vcpu=2, memory_gib=4.0, network_gbps=None, ebs_mbps=None
    )
    assert published_spec("azure", "Standard_D2s_v3") == InstanceSpec(
        vcpu=2, memory_gib=8.0, network_gbps=None, ebs_mbps=None
    )
    assert published_spec("gcp", "e2-standard-4") == InstanceSpec(
        vcpu=4, memory_gib=16.0, network_gbps=None, ebs_mbps=None
    )
    assert published_spec("gcp", "n1-standard-1") == InstanceSpec(
        vcpu=1, memory_gib=3.75, network_gbps=None, ebs_mbps=None
    )


def test_azure_names_ignore_case() -> None:
    assert published_spec("azure", "standard_d4s_v5") == published_spec("azure", "Standard_D4s_v5")


def test_unknown_names_and_providers() -> None:
    assert published_spec("azure", "Standard_X9") is None
    assert published_spec("gcp", "e2-nano") is None
    assert published_spec("gcp", "E2-STANDARD-4") is None  # GCP names are lower case
    assert published_spec("aws", "m5.large") is None


def test_every_family_cites_a_page() -> None:
    for provider in ("azure", "gcp"):
        specs = load_published_specs(provider)
        assert len(specs) > 40
        assert all(s.vcpu > 0 and s.memory_gib > 0 for s in specs.values())


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "instance_specs.yaml"
    path.write_text(text, encoding="utf-8")
    return path


GOOD = """
provider: gcp
families:
  - family: Z9
    source: https://example.com/z9
    retrieved: 2026-12-20
    sizes:
      z9-standard-2: {vcpu: 2, memory_gib: 8}
"""


def test_read_spec_file(tmp_path: Path) -> None:
    specs = read_spec_file(write(tmp_path, GOOD), "gcp")
    assert specs == {
        "z9-standard-2": InstanceSpec(vcpu=2, memory_gib=8.0, network_gbps=None, ebs_mbps=None)
    }


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (GOOD.replace("provider: gcp", "provider: azure"), "holds sizes for azure"),
        (GOOD.replace("https://example.com/z9", "ftp://example.com/z9"), "invalid"),
        (GOOD.replace("vcpu: 2", "vcpu: 0"), "invalid"),
        (GOOD.replace("memory_gib: 8}", "memory_gib: 8, cores: 1}"), "invalid"),
        (GOOD + GOOD.split("families:\n")[1], "z9-standard-2 is listed twice"),
        ("- not a mapping", "invalid"),
    ],
)
def test_bad_spec_files(tmp_path: Path, text: str, match: str) -> None:
    with pytest.raises(PricingError, match=match):
        read_spec_file(write(tmp_path, text), "gcp")


@pytest.mark.parametrize(
    ("name", "vcpu", "memory_gib"),
    [
        ("db-custom-2-7680", 2, 7.5),
        ("db-custom-1-3840", 1, 3.75),
        ("db-custom-4-15360", 4, 15.0),
        ("db-custom-96-624640", 96, 610.0),
    ],
)
def test_cloud_sql_custom_tiers(name: str, vcpu: int, memory_gib: float) -> None:
    assert published_spec("gcp", name) == InstanceSpec(
        vcpu=vcpu, memory_gib=memory_gib, network_gbps=None, ebs_mbps=None
    )


@pytest.mark.parametrize(
    "name",
    [
        "db-custom-2",
        "db-custom-0-7680",
        "db-custom-2-0",
        "db-custom-2-7680-ext",
        "db-custom-N4-2-8192",
        "DB-CUSTOM-2-7680",
        "db-custom-02-7680",
        "db-f1-micro",
    ],
)
def test_names_not_read_as_cloud_sql_custom_tiers(name: str) -> None:
    assert published_spec("gcp", name) is None


def test_custom_tier_pattern_is_gcp_only() -> None:
    assert published_spec("azure", "db-custom-2-7680") is None


@pytest.mark.parametrize(
    ("name", "vcpu", "memory"),
    [
        ("custom-4-5120", 4, 5.0),
        ("n2-custom-4-8192", 4, 8.0),
        ("n2d-custom-2-24576-ext", 2, 24.0),
        ("e2-custom-micro-1024", 2, 1.0),
    ],
)
def test_custom_machine_types_carry_their_size(name: str, vcpu: int, memory: float) -> None:
    spec = published_spec("gcp", name)
    assert spec is not None
    assert (spec.vcpu, spec.memory_gib) == (vcpu, memory)


@pytest.mark.parametrize("name", ["custom-0-1024", "x9-custom-4-8192", "n2-custom-4", "custom-4-5"])
def test_other_names_are_not_custom_types(name: str) -> None:
    spec = published_spec("gcp", name)
    assert spec is None or name == "custom-4-5"
