"""``evaluate`` and ``load`` are asked about the same system, so they name the same capacities.

The figures are worked out by hand: an m6i.large and a Standard_B2s have two vCPUs, which is
2,000 ms of CPU time a second; a B2s earns credits for 40% of one of them.
"""

from __future__ import annotations

import pytest
from support.estimating import MemoryPrices, resource
from support.scenarios import make_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.engine import LoadResult
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.pricing.source import InstanceSpec
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

GIB = 1024**3


def evaluate(resources: list[Resource], at: str, rate: float, edges: list[Edge]) -> LoadResult:
    prices = MemoryPrices()
    prices.specs = {
        ("aws", "m6i.large", "us-east-1"): InstanceSpec(
            vcpu=2, memory_gib=8, network_gbps=None, ebs_mbps=None
        ),
        ("azure", "Standard_B2s", "westeurope"): InstanceSpec(
            vcpu=2, memory_gib=4, network_gbps=None, ebs_mbps=None
        ),
    }
    found = Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin()).evaluate(
        make_stack(resources, edges=edges),
        Scenario(name="x"),
        compile_definitions(f"""
version: 1
drivers: {{peak_factor: {{kind: count, value: 2}}, users: {{kind: count, value: {rate}}}}}
actions:
  page:
    rate: drivers.users
    request: {{at: "{at}", steps: [{{do: compute, time: 10ms}}]}}
"""),
        with_sweep=False,
    )
    assert found.load is not None
    return found.load


def agree(load: LoadResult, address: str) -> tuple[float, float]:
    """Return the use of the CPU at the peak and how much load it still takes, from both."""
    limit = next(u for u in load.limits if u.limit == "cpu_ms_per_s")
    rows = [b for b in load.bottlenecks if b.address.startswith(address)]
    first = next(b for b in rows if b.dimension == "cpu_ms_per_s")
    assert first.util_peak == pytest.approx(limit.use_peak, rel=1e-9)
    assert first.saturation_scale == pytest.approx((limit.holds_until or 0) / 2, rel=1e-6)
    assert (load.bottlenecks[0].address, load.bottlenecks[0].dimension) == (
        first.address, "cpu_ms_per_s"
    )  # fmt: skip
    return first.util_peak or 0.0, first.saturation_scale or 0.0


def test_a_group_is_as_big_as_its_launch_template_says() -> None:
    group = resource("aws_autoscaling_group.api",
                     attrs={"min_size": 2, "desired_capacity": 2, "max_size": 6})  # fmt: skip
    template = resource("aws_launch_template.api", attrs={"instance_type": "m6i.large"})
    policy = resource(
        "aws_autoscaling_policy.cpu",
        attrs={"policy_type": "TargetTrackingScaling", "target_tracking_configuration": [{
            "target_value": 50, "predefined_metric_specification": [
                {"predefined_metric_type": "ASGAverageCPUUtilization"}]}]},
    )  # fmt: skip
    edges = [
        Edge(source=group.address, target=template.address, kind=EdgeKind.REFERENCE,
             attribute="launch_template"),
        Edge(source=policy.address, target=group.address, kind=EdgeKind.REFERENCE,
             attribute="autoscaling_group_name"),
    ]  # fmt: skip
    load = evaluate([group, template, policy], group.address, 100, edges)
    # 100 a second take 1,000 ms, 2,000 at the peak; two machines give 4,000, six give 12,000.
    assert agree(load, group.address) == pytest.approx((0.5, 6.0))


def test_a_burstable_size_counts_without_its_credits() -> None:
    server = resource("azurerm_linux_virtual_machine.api", attrs={"size": "Standard_B2s"},
                      region="westeurope")  # fmt: skip
    load = evaluate([server], server.address, 10, [])
    # 10 a second take 100 ms, 200 at the peak, of the 400 that last for ever.
    assert agree(load, server.address) == pytest.approx((0.5, 2.0))
