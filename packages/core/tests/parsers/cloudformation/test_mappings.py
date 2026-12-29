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
import yaml

from stackweight.catalog.loader import Catalog
from stackweight.parsers.cloudformation.hooks import HOOKS
from stackweight.parsers.cloudformation.mappings import builtin_mappings
from stackweight.parsers.mapped.build import snake_case, spec_paths, type_paths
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

GROUP_ONLY: Final = {"AWS::Route53::RecordSet": "GeoProximityLocation"}
"""Properties the schema lists for the records of a group but only defines for a single one."""

FREE_FORM: Final = {"object", "text", "list"}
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
    paths = {p for p in checked_paths(spec_of(name)) if p.split(".")[0] != GROUP_ONLY.get(name)}
    missing = sorted(p for p in paths if kind_at(shape, p) is None)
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
    """Return the types the catalog prices or lists as free."""
    catalog = Catalog.load_builtin()
    return {t for t in canonical_types() if catalog.cost_model(t) or catalog.is_free(t)}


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
    assert canonical_types() - known_types() - set(NOT_IN_TERRAFORM) == unpriced


NO_CLOUDFORMATION_TYPE: Final = {
    # Made by an action or a schedule, not by a template.
    *("aws_db_cluster_snapshot", "aws_db_snapshot", "aws_db_snapshot_copy", "aws_fsx_backup"),
    *("aws_ebs_snapshot", "aws_ebs_snapshot_copy", "aws_ebs_fast_snapshot_restore"),
    *("aws_rds_export_task", "aws_spot_instance_request", "aws_shield_subscription"),
    # What the pods of a Kubernetes workload are billed as.
    "aws_eks_fargate_pod",
    # A setting of another resource in CloudFormation, read there.
    *("aws_dynamodb_table_replica", "aws_wafv2_web_acl_rule"),
    *("aws_db_instance_automated_backups_replication", "aws_ses_domain_identity"),
    "aws_wafv2_web_acl_rule_group_association",
    # Written as AWS::Config::OrganizationConfigRule, which is priced like these.
    *("aws_config_organization_custom_policy_rule", "aws_config_organization_custom_rule"),
    # Not among the registry's types.
    *("aws_docdb_cluster_snapshot", "aws_neptune_cluster_snapshot", "aws_route53domains_domain"),
    *("aws_route53domains_registered_domain", "aws_savingsplans_savings_plan"),
    *("aws_cloudhsm_v2_hsm", "aws_glacier_vault", "aws_inspector2_enabler"),
    *("aws_globalaccelerator_custom_routing_accelerator", "aws_storagegateway_gateway"),
    *("aws_kms_external_key", "aws_kms_replica_external_key"),
    *("aws_bedrock_custom_model", "aws_bedrock_evaluation_job"),
    *("aws_bedrock_model_invocation_job", "aws_bedrock_provisioned_model_throughput"),
    "aws_macie2_classification_job",
    *("aws_ami_copy", "aws_ami_from_instance", "aws_ebs_snapshot_import", "aws_ebs_volume_copy"),
    *("aws_dynamodb_table_export", "aws_rds_cluster_snapshot_copy", "aws_redshift_snapshot_copy"),
    *("aws_sagemaker_hyper_parameter_tuning_job", "aws_sagemaker_labeling_job"),
    *("aws_sagemaker_training_job", "aws_lambdamicrovms_microvm", "aws_s3tables_table_replication"),
    *("aws_ec2_capacity_block_reservation", "aws_elasticache_reserved_cache_node"),
    *("aws_rds_reserved_instance", "aws_workmail_user", "aws_quicksight_user"),
    *("aws_cloudsearch_domain", "aws_cloudwatch_contributor_managed_insight_rule"),
    *("aws_devicefarm_project", "aws_devicefarm_test_grid_project", "aws_swf_domain"),
    *("aws_directory_service_region", "aws_directory_service_shared_directory"),
    *("aws_elastictranscoder_pipeline", "aws_cloudfront_multitenant_distribution"),
    # Written inside AWS::DynamoDB::Table.
    "aws_dynamodb_global_secondary_index",
    # Older forms that AWS has ended.
    *("aws_bedrockagentcore_registry", "aws_lex_bot"),
}
"""Types a cost model may exist for that no template can declare on its own."""


def test_everything_priced_can_come_from_a_template() -> None:
    priced = {m.type for m in Catalog.load_builtin().cost_models() if m.type.startswith("aws_")}
    assert priced - canonical_types() - NO_CLOUDFORMATION_TYPE == set()


# What the cost models read

ANYTHING: Final = "*"
"""Stands for what a hook returns, and for text a rule looks into."""

NEVER_SET: Final = {
    ("aws_db_proxy", "target_vcpu"): "taken from the proxy's targets",
    ("aws_ecs_service", "on_fargate"): "taken from the cluster and the launch type",
    ("aws_lambda_function", "provisioned_concurrency"): "taken from the setting of its versions",
    ("aws_apprunner_service", "min_size"): "taken from the scaling configuration",
    ("aws_directory_service_directory", "desired_number_of_domain_controllers"): "always two",
    ("aws_elasticache_replication_group", "number_cache_clusters"): "an old name in Terraform",
    ("aws_neptune_cluster", "storage_type"): "read-only in CloudFormation",
    ("aws_waf_web_acl", "rule"): "an old name in Terraform for rules",
    ("aws_elasticsearch_domain", "ebs_options.throughput"): "only OpenSearch domains take gp3",
    ("aws_elasticache_cluster", "replication_group_id"): "members come with the group itself",
    ("aws_bedrockagentcore_agent_runtime", "x86"): "worked out from the processors it is given",
    (
        "aws_media_convert_queue",
        "reservation_plan_settings.reserved_slots",
    ): "only Terraform has it",
    ("aws_ecs_express_gateway_service", "cpu_architecture"): "only Terraform has it",
    ("aws_rekognition_project", "feature"): "a template can only make custom labels",
    ("aws_appstream_fleet", "operating_system"): "worked out from the name of the image",
    ("aws_appstream_image_builder", "operating_system"): "worked out from the name of the image",
}


def _given(attributes: dict[str, AttrSpec], shape: Any) -> dict[str, Any]:
    """Return the names a mapping gives, nested, from its own words and the schema's."""
    out: dict[str, Any] = {}
    for attribute, spec in attributes.items():
        if isinstance(spec, Nested):
            out[attribute] = _given(spec.attributes, kind_at(shape, spec.each or "") or shape)
        elif isinstance(spec, str):
            out[attribute] = _in_snake_case(kind_at(shape, spec.lstrip("^")))
        else:
            out[attribute] = ANYTHING
    return out


def _in_snake_case(shape: Any) -> Any:
    if isinstance(shape, list):
        return _in_snake_case(shape[0])
    if isinstance(shape, dict):
        return {snake_case(k): _in_snake_case(v) for k, v in shape.items()}
    return ANYTHING


def given_attributes() -> dict[str, dict[str, Any]]:
    """Return what every canonical type can get from a template, by any CloudFormation type."""
    out: dict[str, dict[str, Any]] = {}
    for name in MAPPED:
        spec, shape = spec_of(name), extract()["types"][name]
        own = {**_in_snake_case(shape), **_given(spec.attributes, shape)}
        own |= dict.fromkeys((r.attribute for r in spec.references), ANYTHING)
        types = {spec.type}
        if spec.type_choice is not None:
            types |= {*spec.type_choice.values.values(), spec.type_choice.present or spec.type}
        for canonical in types:
            _merge(out.setdefault(canonical, {}), own)
        for child in spec.children:
            inner = kind_at(shape, f"{child.each}.*") if child.each else shape
            names = _given(child.attributes, inner)
            names |= dict.fromkeys((r.attribute for r in child.references), ANYTHING)
            if child.link is not None:
                names[child.link] = ANYTHING
            _merge(out.setdefault(child.type, {}), names)
    return out


def _merge(into: dict[str, Any], names: dict[str, Any]) -> None:
    for name, shape in names.items():
        if isinstance(shape, dict) and isinstance(into.get(name), dict):
            _merge(into[name], shape)
        else:
            into.setdefault(name, shape)


def link_rules(data: Path) -> list[dict[str, Any]]:
    rules = yaml.safe_load((data / "aws" / "links.yaml").read_text(encoding="utf-8"))
    assert isinstance(rules, list)
    return rules


def read_paths(data: Path) -> set[tuple[str, str]]:
    """Return (type, path) of every attribute the AWS cost models and link rules read.

    An attribute that a link rule fills in is left out: the other resource gives it.
    """
    out = set()
    for path in (data / "aws" / "costmodels").rglob("aws_*.yaml"):
        for found in re.finditer(PATH, path.read_text(encoding="utf-8")):
            out.add((path.stem, re.sub(r"\[\d+\]", "", found[1])))
    linked = set()
    for link in link_rules(data):
        value = re.sub(r"\.filter\(b, has\(b\.ebs\)\)", "", str(link["value"]))
        for found in re.finditer(PATH, value):
            out.add((link["target"], re.sub(r"\[\d+\]", "", found[1])))
        # A reverse rule follows the reference that the other resource holds.
        holder = link["target"] if link.get("reverse") else link["type"]
        out |= {(holder, via) for via in link["via"]}
        linked.add((link["type"], link["attribute"]))
    return {(type_, path) for type_, path in out if (type_, path.split(".")[0]) not in linked}


PATH: Final = r"attrs\.([a-z_0-9]+(?:\[\d+\])*(?:\.[a-z_0-9]+(?:\[\d+\])*)*)(?![\w(])"


def gives(names: Any, path: str) -> bool:
    for part in path.split("."):
        if names == ANYTHING:
            return True
        if part not in names:
            return False
        names = names[part]
    return True


def test_cost_models_read_what_the_mappings_give() -> None:
    given = given_attributes()
    missing = {
        (type_, path)
        for type_, path in read_paths(DATA)
        if type_ in given and path != "declared_price" and not gives(given[type_], path)
    }
    assert missing - set(NEVER_SET) == set()
