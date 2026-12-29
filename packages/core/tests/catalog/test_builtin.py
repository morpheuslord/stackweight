"""Checks on the catalog shipped with the package."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_attributes, plain_value, subnet_count
from stackweight.catalog.filters import cached_expression, render_filters
from stackweight.catalog.loader import BUILTIN_DIR
from stackweight.catalog.schema import CostComponent, CostModel
from stackweight.graph.build import build_graph
from stackweight.kubernetes.states import PLACED_TYPES
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource

STACKS = Path(__file__).parents[1] / "fixtures" / "stacks"
ALL_FIXTURE_STACKS = sorted(STACKS.glob("**/expected.parsed.json"))
WITHOUT_PRICE = STACKS.parent / "cloudformation" / "types_without_price.txt"
"""Types the mapping files give that no cost model covers yet. They show as not priced."""

SPEC_HIDDEN_RULE_IDS = {
    "aws.public_ipv4",
    "aws.nat_data_processing",
    "aws.cross_az_transfer",
    "aws.internet_egress",
    "aws.cloudwatch_logs",
    "aws.eks_extended_support",
    "aws.rds_extended_support",
    "aws.ebs_snapshots",
    "aws.kms_keys",
    "aws.secrets_manager",
    "aws.ebs_root_volumes",
    "aws.lb_capacity_units",
    "azure.public_ip",
    "azure.bandwidth_egress",
    "azure.log_analytics_ingestion",
    "azure.managed_disk_os",
    "azure.managed_disk_data",
    "gcp.external_ip",
    "gcp.egress",
    "gcp.cloud_logging_ingestion",
    "gcp.boot_disks",
}

# The plan lists aws_transit_gateway; the Terraform type is aws_ec2_transit_gateway, which
# has no charge of its own. Its attachments carry the charge.
PLAN_COST_MODELS = [
    "aws_instance",
    "aws_launch_template",
    "aws_autoscaling_group",
    "aws_ebs_volume",
    "aws_eip",
    "aws_nat_gateway",
    "aws_lb",
    "aws_db_instance",
    "aws_rds_cluster",
    "aws_rds_cluster_instance",
    "aws_elasticache_cluster",
    "aws_elasticache_replication_group",
    "aws_s3_bucket",
    "aws_cloudfront_distribution",
    "aws_lambda_function",
    "aws_api_gateway_rest_api",
    "aws_apigatewayv2_api",
    "aws_sqs_queue",
    "aws_sns_topic",
    "aws_dynamodb_table",
    "aws_ecs_service",
    "aws_eks_cluster",
    "aws_eks_node_group",
    "aws_cloudwatch_log_group",
    "aws_kms_key",
    "aws_secretsmanager_secret",
    "aws_route53_zone",
    "aws_route53_record",
    "aws_vpc_endpoint",
    "aws_ecr_repository",
    "aws_efs_file_system",
    "aws_wafv2_web_acl",
    "aws_ec2_transit_gateway_vpc_attachment",
    "aws_vpn_connection",
    "aws_msk_cluster",
    "aws_opensearch_domain",
    "azurerm_linux_virtual_machine",
    "azurerm_windows_virtual_machine",
    "azurerm_linux_virtual_machine_scale_set",
    "azurerm_managed_disk",
    "azurerm_public_ip",
    "azurerm_lb",
    "azurerm_application_gateway",
    "azurerm_nat_gateway",
    "azurerm_postgresql_flexible_server",
    "azurerm_mssql_database",
    "azurerm_storage_account",
    "azurerm_kubernetes_cluster",
    "azurerm_kubernetes_cluster_node_pool",
    "azurerm_redis_cache",
    "azurerm_service_plan",
    "azurerm_linux_function_app",
    "azurerm_cosmosdb_account",
    "azurerm_log_analytics_workspace",
    "azurerm_key_vault",
    "azurerm_cdn_frontdoor_profile",
    "google_compute_instance",
    "google_compute_instance_group_manager",
    "google_compute_disk",
    "google_compute_address",
    "google_compute_router_nat",
    "google_compute_forwarding_rule",
    "google_sql_database_instance",
    "google_storage_bucket",
    "google_container_cluster",
    "google_container_node_pool",
    "google_redis_instance",
    "google_cloudfunctions2_function",
    "google_cloud_run_v2_service",
    "google_pubsub_topic",
    "google_kms_crypto_key",
    "google_secret_manager_secret",
]

SPEC = {"vcpu": 2.0, "memory_gib": 8.0}


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load_builtin()


def load_stack(path: Path) -> ParsedStack:
    return ParsedStack.model_validate_json(path.read_text(encoding="utf-8"))


def test_builtin_catalog_has_no_issues(catalog: Catalog) -> None:
    assert catalog.validate() == []


@pytest.mark.parametrize("fixture", ALL_FIXTURE_STACKS, ids=lambda p: p.parent.name)
def test_fixture_types_covered(fixture: Path, catalog: Catalog) -> None:
    # Data sources never carry a charge, so only managed resources need a cost model or a
    # free listing, or an entry in the list of what is known to be missing. The graph says
    # where the cost of a Kubernetes object is.
    types = {r.type for r in load_stack(fixture).resources if r.mode == "managed"}
    listed = set(WITHOUT_PRICE.read_text(encoding="utf-8").splitlines())
    missing = {t for t in types if not (catalog.cost_model(t) or catalog.is_free(t))}
    assert missing - listed - PLACED_TYPES == set()


def test_assumed_zone_names_belong_to_their_region(catalog: Catalog) -> None:
    # Zone names are only listed for regions a provider page states them for; each name must
    # at least carry its region's code, so a pasted name from another region fails here.
    assumptions = catalog.data_source_assumptions()
    assert {"aws_availability_zones", "aws_region", "google_compute_zones"} <= set(assumptions)
    for assumption in assumptions.values():
        for region, values in assumption.regions.items():
            names = values["names"]
            assert isinstance(names, list) and names
            assert all(isinstance(n, str) and n.startswith(region) for n in names)


def test_every_hidden_rule_in_spec_exists(catalog: Catalog) -> None:
    ids = {r.id for r in catalog.hidden_rules()}
    assert ids >= SPEC_HIDDEN_RULE_IDS


def test_every_hidden_rule_has_a_short_title(catalog: Catalog) -> None:
    rules = catalog.hidden_rules()
    assert rules
    assert all(r.title and len(r.title) <= 60 for r in rules)


def test_plan_cost_models_exist(catalog: Catalog) -> None:
    assert {t for t in PLAN_COST_MODELS if catalog.cost_model(t) is None} == set()
    assert catalog.is_free("aws_ec2_transit_gateway")


def test_expansions_for_standbys_zone_nodes_and_root_volumes(catalog: Catalog) -> None:
    ids = {e.item.id for e in catalog.content.expansions}
    assert {
        "aws.rds_multi_az_standby",
        "azure.postgresql_zone_redundant_standby",
        "aws.lb_zone_nodes",
        "azure.lb_zone_nodes",
        "aws.instance_root_volume",
        "azure.linux_vm_os_disk",
        "gcp.instance_boot_disk",
    } <= ids
    assert {e.item.cost for e in catalog.content.expansions} == {"parent"}


def test_infracost_derived_files_carry_attribution(catalog: Catalog) -> None:
    for located in catalog.content.cost_models:
        header = (BUILTIN_DIR / located.path).read_text(encoding="utf-8").split("\ntype:")[0]
        assert located.item.derived_from_infracost == ("Infracost" in header), located.path


def test_no_price_values_in_catalog_files() -> None:
    # Prices come from price snapshots only; catalog files hold selectors. Flat-rate plans
    # are the exception: no price list carries them, so plans.yaml keeps the published price
    # with its source page, and the estimate shows a plan only as an alternative.
    for path in BUILTIN_DIR.rglob("*.yaml"):
        if path.name == "plans.yaml":
            continue
        text = path.read_text(encoding="utf-8")
        # ``usd: "${attrs...}"`` passes on a price that a person gave; it holds none.
        text = re.sub(r'\{usd: "\$\{attrs\.(?:declared_price\.\w+|node_monthly_usd)\}"\}', "", text)
        assert not re.search(r"\$\s*\d|(?<![a-z])usd\w*[\"']?\s*:|\d\s*usd", text, re.IGNORECASE), (
            path
        )


def _component_activation(
    resource: Resource, component: CostComponent, model: CostModel | None = None
) -> dict[str, Any]:
    return {
        "tables": model.tables if model else {},
        "attrs": plain_attributes(resource.attributes),
        "usage": dict.fromkeys(component.usage_keys, 1000.0),
        "unit_bytes": float(component.unit_bytes or 1),
        "month_hours": 730,
        "priced_on": "2026-12-25",
        "region": plain_value(resource.placement.region),
        "zone": plain_value(resource.placement.zone),
        "subnet_count": subnet_count(resource),
        "spec": SPEC,
    }


def _evaluate(component: CostComponent, activation: Mapping[str, Any]) -> None:
    if component.when is not None:
        applies = cached_expression(component.when).evaluate(activation)
        if applies is not True:
            return
    cached_expression(component.quantity).evaluate(activation)
    render_filters(component.price.filters, activation)


@pytest.mark.parametrize("fixture", ALL_FIXTURE_STACKS, ids=lambda p: p.parent.name)
def test_fixture_components_evaluate(fixture: Path, catalog: Catalog) -> None:
    graph = build_graph(load_stack(fixture), catalog)
    for resource in graph.resources.values():
        if resource.derived_from is not None:
            continue
        model = catalog.cost_model(resource.type)
        for component in model.components if model else []:
            _evaluate(component, _component_activation(resource, component, model))
        for rule in catalog.hidden_rules(resource.provider):
            if rule.scope != "resource" or resource.type not in rule.applies_to:
                continue
            for component in rule.components:
                base = _component_activation(resource, component)
                activation = {
                    "resource": {
                        "type": resource.type,
                        "attrs": base["attrs"],
                        "zone": base["zone"],
                        "region": base["region"],
                        "subnet_count": base["subnet_count"],
                    },
                    **{
                        k: base[k]
                        for k in ("usage", "unit_bytes", "month_hours", "priced_on", "spec")
                    },
                    "tables": rule.tables,
                }
                if cached_expression(rule.when).evaluate(activation) is True:
                    _evaluate(component, activation)


def test_flow_rules_fire_on_matching_flows(catalog: Catalog) -> None:
    fired: dict[str, int] = {}
    for source in ("aws_instance", "azurerm_linux_virtual_machine", "google_compute_instance"):
        for via in ("", "aws_nat_gateway"):
            for crosses in (True, False):
                for leaves in (True, False):
                    flow = {
                        "bytes_per_month": 1e9,
                        "source_zone": "a",
                        "target_zone": "b" if crosses else "a",
                        "source_type": source,
                        "source_attrs": {},
                        "target_type": "x",
                        "via_type": via,
                        "crosses_zone": crosses,
                        "cross_zone_share": 1.0 if crosses else 0.0,
                        "leaves_provider": leaves,
                        "source_cloud": None,
                        "target_cloud": None,
                        "target_region": None,
                        "same_cloud": False,
                        "same_region": False,
                        "crosses_region": False,
                    }
                    for rule in catalog.hidden_rules():
                        if rule.scope != "flow" or not {"*", source} & set(rule.applies_to):
                            continue
                        activation = {"flow": flow, "unit_bytes": 1073741824.0}
                        if cached_expression(rule.when).evaluate(activation) is True:
                            fired[rule.id] = fired.get(rule.id, 0) + 1
                            for component in rule.components:
                                _evaluate(component, activation)
    assert fired == {
        "aws.cross_az_transfer": 2,
        "aws.internet_egress": 4,
        "aws.nat_data_processing": 12,
        "azure.bandwidth_egress": 4,
        "gcp.egress": 6,
    }


def test_dating_app_graph_uses_builtin_rules(catalog: Catalog) -> None:
    graph = build_graph(
        load_stack(STACKS / "terraform/aws_dating_app/expected.parsed.json"), catalog
    )
    assert "aws_db_instance.main#standby" in graph.resources
    assert "aws_instance.api[0]#root_volume" in graph.resources
    assert graph.resources["aws_instance.api[0]"].attributes["operating_system"].source.value == (
        "assumed"
    )
    assert graph.neighbours("aws_instance.api[0]", kind=None)
