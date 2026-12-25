"""Quantities, what nodes keep for themselves, and sizes billed per pod."""

from __future__ import annotations

import pytest

from stackweight.kubernetes.nodes import default_max_pods, eks_max_pods, node_shape, system_pods
from stackweight.kubernetes.quantities import cores, gibibytes, parse_quantity
from stackweight.kubernetes.serverless import autopilot_size, fargate_size
from stackweight.pricing.source import InstanceSpec


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("500m", 0.5),
        ("1.5Gi", 1.5 * 1024**3),
        ("1e3", 1000.0),
        ("12E", 12e18),
        ("100k", 100_000.0),
        (2, 2.0),
        (0.25, 0.25),
        ("", None),
        ("1 Gi", None),
        ("1GiB", None),
        ("-1", None),
        ("1e999", None),
        (True, None),
        (None, None),
    ],
)
def test_quantities(text: object, value: float | None) -> None:
    found = parse_quantity(text)
    assert found == (pytest.approx(value) if value is not None else None)


def test_cores_and_memory() -> None:
    assert cores("250m") == pytest.approx(0.25)
    assert gibibytes("512Mi") == pytest.approx(0.5)
    assert gibibytes("1G") == pytest.approx(0.931, abs=1e-3)


def spec(vcpu: int, memory: float) -> InstanceSpec:
    return InstanceSpec(vcpu=vcpu, memory_gib=memory, network_gbps=None, ebs_mbps=None)


def test_gke_matches_googles_example() -> None:
    """GKE's page: an e2-standard-4 keeps 80 millicores and 2.6 GiB, plus 100 MiB eviction."""
    shape = node_shape("gcp", "e2-standard-4", spec(4, 16), 110)
    assert shape.cpu == pytest.approx(3.92)
    assert shape.memory_gib == pytest.approx(16 - (1 + 0.8 + 0.8) - 100 / 1024)
    small = node_shape("gcp", "e2-medium", spec(2, 4), 110)
    assert small.cpu == pytest.approx(0.94)  # the page's 940m


def test_newer_gke_versions_cap_what_they_keep() -> None:
    big = spec(96, 384)
    old = node_shape("gcp", "n2-standard-96", big, 110, "1.35.2")
    new = node_shape("gcp", "n2-standard-96", big, 110, "1.37.2-gke.100")
    assert new.cpu == old.cpu == pytest.approx(95.69)  # the cap of one core is not reached
    assert new.memory_gib == pytest.approx(384 - (15 * 110 + 500 + 100) / 1024)
    assert new.memory_gib > old.memory_gib


def test_aks_matches_microsofts_examples() -> None:
    """AKS's page: 8 GB with 30 pods keeps 650 MB and 100 MB; 4 GB with 70 pods 25%."""
    shape = node_shape("azure", "Standard_D2s_v5", spec(2, 8), 30, "1.33")
    assert shape.memory_gib == pytest.approx(8 - 0.75 * 1000 / 1024, abs=0.02)
    assert shape.cpu == pytest.approx(1.9)
    small = node_shape("azure", "Standard_B2s", spec(2, 4), 70, "1.33")
    assert small.memory_gib == pytest.approx(3 - 100 / 1024)
    before = node_shape("azure", "Standard_X", spec(2, 7), 30, "1.28.5")
    assert 7 - before.memory_gib == pytest.approx(1.6 + 750 / 1024)


def test_eks_follows_the_ami_formula() -> None:
    """255 MiB + 11 MiB per pod and stepped cores, as the EKS image's bootstrap sets them."""
    shape = node_shape("aws", "m7i.large", spec(2, 8), eks_max_pods("m7i.large", 2))
    assert shape.max_pods == 29
    assert shape.cpu == pytest.approx(1.93)
    assert shape.memory_gib == pytest.approx(8 * 0.925 - (255 + 11 * 29 + 100) / 1024)


def test_most_pods_per_node() -> None:
    assert eks_max_pods("t3.small", 2) == 11
    assert eks_max_pods("m5.24xlarge", 96) == 250
    assert eks_max_pods("m99.unheard-of", 4) == 110
    overlay = {"network_profile": [{"network_plugin": "azure", "network_plugin_mode": "overlay"}]}
    assert default_max_pods("azure", "Standard_D4s_v5", 4, overlay) == 250
    azure = {"network_profile": [{"network_plugin": "azure"}]}
    assert default_max_pods("azure", "Standard_D4s_v5", 4, azure) == 30
    assert default_max_pods("gcp", "e2-standard-4", 4) == 110


@pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
def test_system_pods_name_their_sources(cloud: str) -> None:
    system = system_pods(cloud)
    assert 0 < system.node_cpu < 1
    assert system.what
    assert all(s.startswith("https://") for s in system.sources)


@pytest.mark.parametrize(
    ("asked", "billed"),
    [
        ((0.0, 0.0), (0.25, 0.5)),  # the documented default, the smallest size
        ((0.25, 0.25), (0.25, 0.5)),
        ((0.25, 0.5), (0.25, 1.0)),  # 256 MB is added for Kubernetes' own parts
        ((1.0, 8.0), (2.0, 9.0)),  # AWS's page: 1 vCPU and 8 GB becomes 2 vCPU and 9 GB
        ((3.0, 7.0), (4.0, 8.0)),
        ((6.0, 17.0), (8.0, 20.0)),
        ((16.0, 100.0), (16.0, 104.0)),
        ((17.0, 1.0), None),
        ((1.0, 121.0), None),
    ],
)
def test_fargate_rounds_up(asked: tuple[float, float], billed: tuple[float, float] | None) -> None:
    assert fargate_size(*asked) == billed


def test_autopilot_raises_requests_to_its_ratio() -> None:
    size = autopilot_size(0.25, 0.125, 1, asks_cpu=True, asks_memory=True)
    assert size == pytest.approx((0.25, 0.25))
    size = autopilot_size(0.25, 6.5, 1, asks_cpu=True, asks_memory=True)
    assert size == pytest.approx((1.0, 6.5))
    size = autopilot_size(0.0, 0.0, 2, asks_cpu=False, asks_memory=False)
    assert size == pytest.approx((1.0, 4.0))
    size = autopilot_size(0.01, 0.01, 1, asks_cpu=True, asks_memory=True)
    assert size == pytest.approx((0.05, 52 / 1024))


@pytest.mark.parametrize(("cloud", "overhead"), [("aws", 0.075), ("gcp", 0.0), ("own", 0.0)])
def test_a_kubelet_by_itself_keeps_only_its_eviction_line(cloud: str, overhead: float) -> None:
    """kubeadm reserves nothing, so only the eviction threshold is lost, and EC2's own share."""
    shape = node_shape(cloud, "machine", spec(4, 16), 110, self_managed=True)
    assert shape.cpu == 4
    assert shape.memory_gib == pytest.approx(16 * (1 - overhead) - 100 / 1024)
