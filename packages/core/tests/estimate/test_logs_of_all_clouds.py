"""Stores of logs whose senders the code does not name, on each cloud."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from support.estimating import AnyPrice, resource
from support.resources import ref, stack_of

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import LOG_COMPRESSION_RATIO
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem, ResourceState
from stackweight.graph.build import build_graph
from stackweight.pricing.source import PricePoint, PriceQuery

GB = 1024**3
WORKSPACE = "azurerm_log_analytics_workspace.main"
SENTINEL = "azurerm_sentinel_log_analytics_workspace_onboarding.main"
BUCKET = "google_storage_bucket.archive"
SUBNET = "google_compute_subnetwork.main"
SINK = "google_logging_project_sink.archive"


class _Prices(AnyPrice):
    """A price whose description holds every part that is asked for."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        parts = [query.filters.get(f"description_{how}", "") for how in ("prefix", "contains")]
        (point,) = super().find(query)
        if any(parts):
            named = {**point.attributes, "description": " ".join(parts)}
            point = point.model_copy(update={"attributes": named})
        return [point]


class _NoSentinel(_Prices):
    def find(self, query: PriceQuery) -> list[PricePoint]:
        return [] if query.service == "Sentinel" else super().find(query)


def _estimate(
    stack: Mapping[str, Mapping[str, Any]],
    usage: dict[str, dict[str, float]] | None = None,
    region: str = "europe-west1",
    prices: AnyPrice | None = None,
) -> Estimate:
    items = [resource(address, attrs=attrs, region=region) for address, attrs in stack.items()]
    catalog = Catalog.load_builtin()
    edges = [ref(SENTINEL, WORKSPACE, "workspace_id")] if SENTINEL in stack else []
    graph = build_graph(stack_of(items, edges), catalog)
    engine = EstimateEngine(catalog, prices or _Prices())
    return engine.estimate(graph, usage or {}, PricingAdjustments(free_allowances=False))


def _line(found: Estimate, address: str, part: str) -> LineItem:
    (line,) = [i for i in found.line_items if (i.address, i.component_id) == (address, part)]
    return line


def _quantity(found: Estimate, address: str, part: str) -> float:
    quantity = _line(found, address, part).quantity
    assert quantity is not None
    return float(quantity)


def _workspace(days: int = 90, *, sentinel: bool = True) -> dict[str, dict[str, Any]]:
    stack: dict[str, dict[str, Any]] = {
        WORKSPACE: {"name": "logs", "sku": "PerGB2018", "retention_in_days": days},
        "azurerm_linux_virtual_machine.main": {"name": "vm", "size": "Standard_D4s_v5"},
    }
    if sentinel:
        stack[SENTINEL] = {"workspace_id": f"${{{WORKSPACE}.id}}"}
    return stack


def test_a_workspace_takes_in_the_logs_of_the_machines() -> None:
    found = _estimate(_workspace(sentinel=False), region="westeurope")
    # 1 GB from the machine and 1 GB for the rest; 59 of the 90 days are past the 31 included.
    assert _quantity(found, WORKSPACE, "ingestion") == pytest.approx(2)
    assert _quantity(found, WORKSPACE, "retention") == pytest.approx(2 * 59 / 30)
    worked = _line(found, WORKSPACE, "ingestion").worked_out
    assert worked is not None
    assert worked.figures[0].reason.startswith("Assumed: 1 GB of logs a month from each machine")


def test_sentinel_is_never_left_out_when_its_price_is_not_found() -> None:
    found = _estimate(_workspace(), region="westeurope", prices=_NoSentinel())
    line = _line(found, WORKSPACE, "sentinel_ingestion")
    assert line.reason is not None
    assert line.reason.startswith("price_not_found: Sentinel")
    assert found.resource_states[WORKSPACE] is ResourceState.UNPRICED
    assert "on the workspace" in found.resource_reasons[SENTINEL]
    # Its 90 days are included, and the logs are not billed a second time.
    parts = {i.component_id for i in found.line_items if i.address == WORKSPACE}
    assert parts == {"sentinel_ingestion"}


def _network(**sink: Any) -> dict[str, dict[str, Any]]:
    return {
        SUBNET: {"name": "app", "log_config": [{"flow_sampling": 0.5}]},
        "google_compute_instance.main": {"name": "vm", "machine_type": "e2-standard-4"},
        BUCKET: {"name": "archive", "location": "europe-west1"},
        SINK: {"destination": f"storage.googleapis.com/${{{BUCKET}.name}}", **sink},
    }


def test_flow_logs_of_a_subnet_are_priced_and_only_when_they_are_on() -> None:
    stack = _network()
    # 2 GB for the machine and for the rest each, and half of the packets are sampled.
    assert _quantity(_estimate(stack), SUBNET, "network_log_ingestion") == pytest.approx(2)
    del stack[SUBNET]["log_config"]
    assert not [i for i in _estimate(stack).line_items if i.address == SUBNET]


def test_a_bucket_holds_what_a_sink_writes_there_until_a_rule_deletes_it() -> None:
    stack = _network()
    audit = (3 * 5_000_000 + 5_000_000 + 100_000_000) / GB  # four resources, one a machine
    found = _estimate(stack)
    # Half of the first month's logs are there on average.
    assert _quantity(found, BUCKET, "storage") == pytest.approx((2 + audit) / 2)
    assert _quantity(found, BUCKET, "class_a_operations") == 5 * 730
    stack[BUCKET]["lifecycle_rule"] = [
        {"action": [{"type": "Delete"}], "condition": [{"age": 7, "matches_prefix": []}]}
    ]
    assert _quantity(_estimate(stack), BUCKET, "storage") < (2 + audit) / 4


def test_a_sink_with_a_filter_may_write_nothing() -> None:
    found = _estimate(_network(filter="severity>=ERROR"))
    worked = _line(found, BUCKET, "storage").worked_out
    assert worked is not None
    assert worked.low_usd == 0
    assert "as if its filter let all of them through" in worked.figures[0].reason


def test_a_sink_to_a_topic_publishes_the_logs() -> None:
    stack = _network()
    topic = "google_pubsub_topic.logs"
    stack[topic] = {"name": "logs"}
    stack[SINK]["destination"] = "pubsub.googleapis.com/projects/p/topics/logs"
    found = _estimate(stack)
    worked = _line(found, topic, "publish_throughput").worked_out
    assert worked is not None
    assert worked.figures[0].value > 2 * GB
    assert _quantity(found, BUCKET, "storage") == pytest.approx(10)


def test_a_given_figure_of_a_bucket_wins_over_its_sink() -> None:
    found = _estimate(_network(), {BUCKET: {"stored_bytes": 5.0 * GB}})
    assert _quantity(found, BUCKET, "storage") == pytest.approx(5)


@pytest.mark.parametrize(
    ("address", "attrs", "group", "part", "gigabytes"),
    [
        (
            "aws_eks_cluster.k",
            {"name": "k", "enabled_cluster_log_types": ["api", "audit"]},
            "/aws/eks/k/cluster",
            "control_plane_log_ingestion",
            4,
        ),
        (
            "aws_db_instance.d",
            {
                "identifier": "d",
                "engine": "postgres",
                "instance_class": "db.m5.large",
                "allocated_storage": 20,
                "enabled_cloudwatch_logs_exports": ["postgresql"],
            },
            "/aws/rds/instance/d/postgresql",
            "database_log_ingestion",
            0.5,
        ),
    ],
)
def test_logs_a_service_of_aws_is_told_to_send_are_paid_once(
    address: str, attrs: dict[str, Any], group: str, part: str, gigabytes: float
) -> None:
    logs = "aws_cloudwatch_log_group.g"
    stack = {address: attrs, logs: {"name": group, "retention_in_days": 0}}
    found = _estimate(stack, region="us-east-1")
    assert _quantity(found, address, part) == pytest.approx(gigabytes)
    assert _quantity(found, logs, "ingestion") == 0
    kept = gigabytes / 2 * LOG_COMPRESSION_RATIO
    assert _quantity(found, logs, "storage") == pytest.approx(kept)
    quiet = {k: v for k, v in attrs.items() if not k.startswith("enabled_")}
    lines = _estimate({address: quiet}, region="us-east-1").line_items
    assert part not in {i.component_id for i in lines}
