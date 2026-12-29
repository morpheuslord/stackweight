import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

from server_support.scans import parsed_stack

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.kubernetes.chosen import Description, describe_choice
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import ParsedStack, StackWarning, UnknownRecord
from stackweight.models.values import Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.apply import apply_scenario
from stackweight_server.db.models import ScenarioRecord
from stackweight_server.evaluation.evaluator import input_hash, known_types, mark_unknown_types
from stackweight_server.evaluation.scenario import (
    ScenarioSpec,
    default_adjustments,
    to_core_scenario,
)
from stackweight_server.evaluation.store import spec_of, store_spec
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.org_settings import OrgSettings
from stackweight_server.project_settings import ProjectSettings


def _with_placeholder(tmp_path: Path) -> ParsedStack:
    stack = parsed_stack(tmp_path)
    api = stack.resource("aws_instance.api")
    placeholder = api.model_copy(update={"address": "aws_instance.web[*]"})
    edge = Edge(source="aws_instance.web[*]", target="aws_subnet.a", kind=EdgeKind.REFERENCE)
    unknown = UnknownRecord(
        address="aws_instance.api",
        attribute="instance_type",
        reason="no value",
        fillable=True,
        variable="size",
    )
    return stack.model_copy(
        update={
            "resources": [*stack.resources, placeholder],
            "edges": [*stack.edges, edge],
            "unknowns": [unknown],
        }
    )


def test_apply_changes_in_order(tmp_path: Path) -> None:
    stack = _with_placeholder(tmp_path)
    added = stack.resource("aws_vpc.main").model_copy(update={"address": "aws_vpc.extra"})
    spec = ScenarioSpec(
        variable_fills={"size": "t3.large"},
        attribute_fills={"aws_instance.web[*]": {"count": 2, "ami": "ami-9"}, "nope.x": {"a": 1}},
        overrides={"aws_instance.api": {"region": "eu-west-1"}, "missing.y": {"a": 1}},
        added_resources=[added],
        toggles={"aws_vpc.main": False, "unknown.z": False},
    )
    core, ignored = to_core_scenario(stack, spec, PricingAdjustments())
    assert ignored == ["missing.y", "nope.x", "unknown.z"]
    graph, excluded = apply_scenario(stack, core, builtin_catalog())
    addresses = set(graph.resources)
    assert {"aws_instance.web[0]", "aws_instance.web[1]", "added.aws_vpc.extra"} <= addresses
    assert "aws_instance.web[*]" not in addresses
    api = graph.resources["aws_instance.api"]
    assert api.attributes["instance_type"].value == "t3.large"
    assert api.attributes["instance_type"].source is Source.OVERRIDE
    assert api.placement.region.value == "eu-west-1"
    assert graph.resources["aws_instance.web[1]"].attributes["ami"].value == "ami-9"
    assert excluded == frozenset({"aws_vpc.main"})
    web_edges = [
        e
        for e in graph.edges
        if e.source.startswith("aws_instance.web") and e.target == "aws_subnet.a"
    ]
    assert sorted(e.source for e in web_edges) == ["aws_instance.web[0]", "aws_instance.web[1]"]


def test_a_described_cluster_is_told_its_region(tmp_path: Path) -> None:
    """Manifests alone name no cluster; three fills are enough to price its nodes."""
    (tmp_path / "web.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\nspec:\n  replicas: 2\n"
        "  selector: {matchLabels: {app: web}}\n  template:\n    metadata: {labels: {app: web}}\n"
        "    spec: {containers: [{name: web, image: 'web:1',"
        " resources: {requests: {cpu: 250m, memory: 256Mi}}}]}\n"
    )
    stack = parse_stack(tmp_path, ParseOptions())
    (cluster,) = {u.address for u in stack.unknowns if u.attribute == "node_type"}
    assert cluster is not None
    fills = {"cloud": "aws", "node_type": "m7i.large", "region": "ap-south-1"}
    core, ignored = to_core_scenario(
        stack, ScenarioSpec(attribute_fills={cluster: fills}), PricingAdjustments()
    )
    assert ignored == []
    graph, _ = apply_scenario(stack, core, builtin_catalog())
    told = describe_choice(graph.resources[cluster], picks_nodes=False)
    assert isinstance(told, Description), told
    assert (told.cloud, told.region.value, told.node_type) == tuple(
        fills[k] for k in ("cloud", "region", "node_type")
    )


def test_count_fill_out_of_range_ignored(tmp_path: Path) -> None:
    stack = _with_placeholder(tmp_path)
    spec = ScenarioSpec(attribute_fills={"aws_instance.web[*]": {"count": 5000}})
    core, ignored = to_core_scenario(stack, spec, PricingAdjustments())
    assert ignored == ["aws_instance.web[*] (count 5000)"]
    graph, _ = apply_scenario(stack, core, builtin_catalog())
    assert "aws_instance.web[*]" in graph.resources


def test_input_hash_ignores_nothing_that_matters() -> None:
    base = {
        "stack_id": uuid.UUID(int=1),
        "scenario": ScenarioSpec(),
        "adjustments": PricingAdjustments(),
        "snapshot_ids": {"aws": "s1"},
        "engine_id": "e",
    }
    first = input_hash(**base)  # type: ignore[arg-type]
    assert first == input_hash(**base)  # type: ignore[arg-type]
    assert first != input_hash(**{**base, "snapshot_ids": {"aws": "s2"}})  # type: ignore[arg-type]
    toggled = ScenarioSpec(toggles={"a": False})
    assert first != input_hash(**{**base, "scenario": toggled})  # type: ignore[arg-type]


def test_default_adjustments_from_settings() -> None:
    project = ProjectSettings.of({"discounts": {"aws": "10"}})
    org = OrgSettings.of(
        {"display_currency": "EUR", "fx_rate": "0.9", "fx_date": date(2026, 12, 1).isoformat()}
    )
    adjustments = default_adjustments(project, org)
    assert adjustments.discount_pct == {"aws": Decimal(10)}
    assert adjustments.display is not None and adjustments.display.code == "EUR"
    assert default_adjustments(ProjectSettings(), OrgSettings()).display is None


def test_default_adjustments_carry_the_bill_settings() -> None:
    project = ProjectSettings.model_validate(
        {
            "month_hours": 672,
            "credits": {"aws": "250"},
            "commitments": [
                {
                    "provider": "aws",
                    "kind": "savings_plan",
                    "coverage_percent": 60,
                    "term_years": 3,
                    "payment": "all_upfront",
                    "discount_percent": 42,
                    "used_percent": 80,
                }
            ],
        }
    )
    adjustments = default_adjustments(project, OrgSettings())
    assert adjustments.month_hours == 672
    assert adjustments.credits_usd == {"aws": Decimal(250)}
    (plan,) = adjustments.commitments
    assert (plan.payment, plan.discount_pct) == ("all_upfront", Decimal(42))
    assert plan.used_pct == Decimal(80)
    assert default_adjustments(ProjectSettings(), OrgSettings()).month_hours == 730


def test_default_adjustments_free_allowance_switch() -> None:
    assert default_adjustments(ProjectSettings(), OrgSettings()).free_allowances is True
    off = ProjectSettings.of({"apply_free_allowances": False})
    assert default_adjustments(off, OrgSettings()).free_allowances is False


def test_mark_unknown_types(tmp_path: Path) -> None:
    from stackweight.estimate.engine import EstimateEngine
    from stackweight.graph.build import build_graph
    from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

    class NoPrices:
        def find(self, query: PriceQuery) -> list[PricePoint]:
            return []

        def snapshot_id(self, provider: str) -> str:
            return "none"

        def instance_spec(self, provider: str, t: str, region: str) -> InstanceSpec | None:
            return None

    stack = parsed_stack(tmp_path)
    strange = stack.resource("aws_vpc.main").model_copy(
        update={"address": "aws_made_up.x", "type": "aws_made_up"}
    )
    stack = stack.model_copy(update={"resources": [*stack.resources, strange]})
    catalog = builtin_catalog()
    estimate = EstimateEngine(catalog, NoPrices()).estimate(
        build_graph(stack, catalog), {}, PricingAdjustments()
    )
    assert mark_unknown_types(estimate, stack, catalog) is estimate
    flagged = stack.model_copy(
        update={"warnings": [StackWarning(code="unknown_type", message="aws_made_up")]}
    )
    marked = mark_unknown_types(estimate, flagged, catalog)
    assert marked.resource_states["aws_made_up.x"] == "unpriced"
    assert marked.resource_reasons["aws_made_up.x"] == "unknown_type: aws_made_up"


def test_kubernetes_objects_are_no_unknown_type() -> None:
    """They have no cost model, because the nodes and pods of their cluster carry the cost."""
    known = known_types(builtin_catalog())
    assert {"kubernetes_cluster", "kubernetes_deployment", "helm_release"} <= known


def test_the_region_of_a_described_cluster_is_its_own_setting(tmp_path: Path) -> None:
    """The cluster that Kubernetes files run on has a region the person fills in."""
    (tmp_path / "app.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\nspec:\n"
        "  template: {spec: {containers: [{name: web, image: nginx}]}}\n"
    )
    stack = parse_stack(tmp_path, ParseOptions())
    address = "kubernetes.kubernetes_cluster.cluster"
    fills = {"cloud": "aws", "node_type": "m6i.large", "region": "eu-west-1"}
    core, ignored = to_core_scenario(
        stack, ScenarioSpec(attribute_fills={address: fills}), PricingAdjustments()
    )
    assert (core.attribute_fills, ignored) == ({address: fills}, [])
    graph, _ = apply_scenario(stack, core, builtin_catalog())
    assert f"{address}#nodes" in graph.resources


def test_usage_figures_are_stored_and_reach_the_engine(tmp_path: Path) -> None:
    figures = {"aws_s3_bucket.b": {"stored_bytes": 5e9}}
    record = ScenarioRecord()
    store_spec(record, ScenarioSpec(usage=figures))
    assert spec_of(record).usage == figures
    core, ignored = to_core_scenario(parsed_stack(tmp_path), spec_of(record), PricingAdjustments())
    assert (core.usage, ignored) == (figures, [])
    store_spec(record, ScenarioSpec())
    assert record.unknown_fills == {"attributes": {}, "variables": {}}
