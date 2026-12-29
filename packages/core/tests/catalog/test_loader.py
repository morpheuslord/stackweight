from pathlib import Path

import pytest

from stackweight.catalog import Catalog, CatalogIssue
from stackweight.errors import StackweightError

REF = "https://aws.amazon.com/vpc/pricing/"
MANUAL = [
    {"key": "bytes_processed_per_month", "description": "Bytes through the gateway each month."}
]


def messages(catalog: Catalog) -> list[str]:
    return [f"{i.path}: {i.message}" for i in catalog.validate()]


def test_loads_and_answers_lookups(write_catalog, cost_model, hidden_rule):
    root = write_catalog(
        {
            "manual_usage_keys.yaml": MANUAL,
            "aws/costmodels/aws_nat_gateway.yaml": cost_model(),
            "aws/free.yaml": {"references": [REF], "types": ["aws_vpc", "aws_subnet"]},
            "aws/defaults/instance.yaml": [
                {
                    "type": "aws_instance",
                    "attribute": "tenancy",
                    "value": "default",
                    "source": "default",
                    "reference": REF,
                }
            ],
            "aws/expansions/rds.yaml": [
                {
                    "id": "aws.rds_standby",
                    "type": "aws_db_instance",
                    "when": "has(attrs.multi_az) && attrs.multi_az",
                    "derived_type": "aws_db_instance",
                    "name_suffix": "standby",
                    "placement": "other_zone",
                    "reference": REF,
                }
            ],
            "aws/hidden/ip.yaml": [hidden_rule()],
            "aws/edges.yaml": [
                {
                    "type": "aws_instance",
                    "attribute": "subnet_id",
                    "kind": "placement",
                    "placement_from": "availability_zone",
                }
            ],
            "aws/usage_map.yaml": [],
            "aws/assumptions.yaml": [
                {
                    "type": "aws_availability_zones",
                    "attributes": {"names": ["a", "b", "c"]},
                    "reason": "first three zones",
                    "reference": REF,
                }
            ],
            "ansible/modules.yaml": "not: [a catalog file",
        }
    )
    catalog = Catalog.load_dir(root)
    assert catalog.validate() == []
    assert catalog.cost_model("aws_nat_gateway") is not None
    assert catalog.cost_model("aws_instance") is None
    assert [m.type for m in catalog.cost_models()] == ["aws_nat_gateway"]
    assert catalog.is_free("aws_vpc") and not catalog.is_free("aws_instance")
    assert catalog.free_types() == {"aws_vpc", "aws_subnet"}
    assert catalog.known_types() == {"aws_nat_gateway", "aws_vpc", "aws_subnet"}
    assert [d.attribute for d in catalog.defaults("aws_instance")] == ["tenancy"]
    assert catalog.defaults("aws_lb") == []
    assert [e.id for e in catalog.expansions("aws_db_instance")] == ["aws.rds_standby"]
    assert [r.id for r in catalog.hidden_rules()] == ["aws.public_ipv4"]
    assert catalog.hidden_rules("gcp") == []
    assert catalog.edge_rules("aws_instance")[0].placement_from == "availability_zone"
    assert catalog.usage_mappings("aws_instance") == []
    assumptions = catalog.data_source_assumptions()
    assumption = assumptions.get("aws_availability_zones")
    assert assumption is not None and assumption.attributes["names"] == ["a", "b", "c"]
    assert "aws_ami" not in assumptions
    assert [m.key for m in catalog.manual_usage_keys()] == ["bytes_processed_per_month"]


def test_missing_directory_raises(tmp_path: Path):
    with pytest.raises(StackweightError, match="not found"):
        Catalog.load_dir(tmp_path / "nope")


def test_validate_reports_bad_cel(write_catalog, cost_model, hidden_rule):
    root = write_catalog({"aws/costmodels/aws_nat_gateway.yaml": cost_model(quantity="attrs.(")})
    issues = Catalog.load_dir(root).validate()
    assert len(issues) == 1
    assert issues[0].path == "aws/costmodels/aws_nat_gateway.yaml"
    assert "component hours quantity" in issues[0].message


def test_validate_reports_duplicate_rule_ids(write_catalog, cost_model, hidden_rule):
    root = write_catalog(
        {
            "aws/hidden/a.yaml": [hidden_rule()],
            "aws/hidden/b.yaml": [hidden_rule()],
        }
    )
    issues = Catalog.load_dir(root).validate()
    assert {i.path for i in issues} == {"aws/hidden/a.yaml", "aws/hidden/b.yaml"}
    assert all("aws.public_ipv4 is used more than once" in i.message for i in issues)


def test_load_problems_become_issues(write_catalog, cost_model, hidden_rule):
    root = write_catalog(
        {
            "aws/costmodels/aws_eip.yaml": "type: [unclosed",
            "aws/costmodels/aws_lb.yaml": {"type": "aws_lb", "provider": "aws", "components": []},
            "aws/costmodels/notes.txt": "x",
            "aws/hidden/rules.yaml": {"id": "not-a-list"},
            "aws/defaults/bad.yaml": [{"type": "aws_instance"}],
            "aws/stray.yaml": [],
        }
    )
    found = messages(Catalog.load_dir(root))
    assert any(m.startswith("aws/costmodels/aws_eip.yaml: cannot load") for m in found)
    assert any(m.startswith("aws/costmodels/aws_lb.yaml: references") for m in found)
    assert "aws/costmodels/notes.txt: expected a .yaml file" in found
    assert "aws/hidden/rules.yaml: expected a list of entries" in found
    assert any(m.startswith("aws/defaults/bad.yaml: entry 1: attribute") for m in found)
    assert "aws/stray.yaml: unexpected file or folder" in found


def test_cost_model_consistency_checks(write_catalog, cost_model, hidden_rule):
    wrong = cost_model("aws_eip")
    wrong["provider"] = "gcp"
    root = write_catalog(
        {
            "aws/costmodels/aws_nat_gateway.yaml": cost_model("aws_eip"),
            "aws/costmodels/aws_eip.yaml": wrong,
            "aws/costmodels/google_x.yaml": cost_model("google_x"),
            "aws/free.yaml": {
                "references": [REF],
                "types": ["aws_eip", "aws_vpc", "aws_vpc", "google_y"],
            },
        }
    )
    found = messages(Catalog.load_dir(root))
    assert "aws/costmodels/aws_nat_gateway.yaml: file name must be aws_eip.yaml" in found
    assert "aws/costmodels/aws_eip.yaml: provider gcp is in the aws folder" in found
    assert "aws/costmodels/google_x.yaml: type google_x does not belong to aws" in found
    assert "aws/costmodels/aws_eip.yaml: more than one cost model for aws_eip" in found
    assert (
        "aws/costmodels/aws_eip.yaml: aws_eip has a cost model and is also listed as free" in found
    )
    assert "aws/free.yaml: free type aws_vpc is declared more than once" in found
    assert "aws/free.yaml: type google_y does not belong to aws" in found


def test_cel_context_and_usage_checks(write_catalog, cost_model, hidden_rule):
    model = cost_model(
        quantity="usage.gb_per_month * flow.bytes_per_month",
        usage_keys=["gb_per_month"],
        when="usage.other > 0.0",
        price={
            "service": "AmazonEC2",
            "filters": {
                "usageType": "${resource.type}",
                "a": "x*y",
                "b": "${attrs.(",
                "c": "${attrs.(}",
                "d": "${ }",
                "e": "**",
            },
        },
    )
    root = write_catalog({"aws/costmodels/aws_nat_gateway.yaml": model})
    found = messages(Catalog.load_dir(root))
    prefix = "aws/costmodels/aws_nat_gateway.yaml: aws_nat_gateway component hours"
    assert (
        f"{prefix} quantity: reads 'flow'; it may read only attrs, month_hours, priced_on, "
        f"region, spec, subnet_count, tables, unit_bytes, usage, zone" in found
    )
    assert f"{prefix} when: reads usage.other, not in usage_keys" in found
    assert (
        f"{prefix} filter usageType: reads 'resource'; it may read "
        f"only attrs, month_hours, priced_on, region, spec, subnet_count, tables, "
        f"unit_bytes, usage, zone" in found
    )
    assert any(m.startswith(f"{prefix}: filter a: filter value 'x*y' has '*'") for m in found)
    assert any(m.startswith(f"{prefix}: filter b: filter value") and "unclosed" in m for m in found)
    assert any(m.startswith(f"{prefix} filter c: syntax error") for m in found)
    assert any(m.startswith(f"{prefix}: filter d:") and "empty" in m for m in found)
    assert any(m.startswith(f"{prefix}: filter e:") and "matches everything" in m for m in found)
    assert (
        "aws/costmodels/aws_nat_gateway.yaml: usage key gb_per_month has no usage mapping for "
        "aws_nat_gateway and is not in manual_usage_keys.yaml"
    ) in found


def test_usage_mapping_satisfies_and_must_be_read(write_catalog, cost_model, hidden_rule):
    model = cost_model(quantity="usage.gb_per_month", usage_keys=["gb_per_month"])
    root = write_catalog(
        {
            "aws/costmodels/aws_nat_gateway.yaml": model,
            "aws/usage_map.yaml": [
                {
                    "type": "aws_nat_gateway",
                    "dimension": "network_bps",
                    "usage_key": "gb_per_month",
                    "factor": 1.0,
                },
                {
                    "type": "aws_nat_gateway",
                    "dimension": "network_bps",
                    "usage_key": "unused",
                    "factor": 1.0,
                },
                {
                    "type": "aws_nat_gateway",
                    "dimension": "network_bps",
                    "usage_key": "unused",
                    "factor": 2.0,
                },
            ],
        }
    )
    found = messages(Catalog.load_dir(root))
    assert found == [
        "aws/usage_map.yaml: usage mapping aws_nat_gateway "
        "network_bps to unused is declared more than once",
        "aws/usage_map.yaml: usage mapping for aws_nat_gateway fills unused, which nothing reads",
    ]


def test_hidden_rule_checks(write_catalog, cost_model, hidden_rule):
    flow = hidden_rule(
        "aws.cross_az_transfer",
        scope="flow",
        applies_to=["*", "google_x"],
        when="flow.crosses_zone && attrs.x",
        components=[
            {
                "id": "gb",
                "unit": "GB",
                "quantity": "usage.gb",
                "usage_keys": ["gb"],
                "price": {
                    "service": "AWSDataTransfer",
                    "filters": {"usageType": "*DataTransfer-Regional-Bytes"},
                },
            }
        ],
    )
    misplaced = hidden_rule("azure.public_ip", provider="azure")
    root = write_catalog({"aws/hidden/rules.yaml": [flow, misplaced]})
    found = messages(Catalog.load_dir(root))
    path = "aws/hidden/rules.yaml"
    assert f"{path}: type google_x does not belong to aws" in found
    assert (
        f"{path}: rule aws.cross_az_transfer when: reads 'attrs'; it may read only flow, unit_bytes"
        in found
    )
    assert (
        f"{path}: rule aws.cross_az_transfer component gb quantity: "
        f"reads 'usage'; it may read only flow, unit_bytes" in found
    )
    assert f"{path}: rule azure.public_ip is for azure but sits in aws" in found
    assert (
        f"{path}: rule aws.cross_az_transfer: usage key gb has no usage mapping or manual entry"
        in found
    )


def test_rule_duplicates_and_prefixes(write_catalog, cost_model, hidden_rule):
    expansion = {
        "id": "aws.x",
        "type": "aws_lb",
        "when": "zone == 'a' && resource.x",
        "derived_type": "google_lb_node",
        "name_suffix": "node",
        "placement": "per_subnet_zone",
        "reference": REF,
    }
    default = {
        "type": "aws_instance",
        "attribute": "a",
        "value": 1,
        "source": "default",
        "reference": REF,
        "when": "usage.x > 1.0",
    }
    edge = {"type": "aws_instance", "attribute": "subnet_id", "kind": "placement"}
    assumption = {"type": "aws_ami", "attributes": {"x": 1}, "reason": "r", "reference": REF}
    root = write_catalog(
        {
            "manual_usage_keys.yaml": MANUAL + MANUAL,
            "aws/expansions/x.yaml": [expansion, expansion],
            "aws/defaults/x.yaml": [default, default],
            "aws/edges.yaml": [edge, edge],
            "aws/assumptions.yaml": [assumption, assumption],
        }
    )
    found = messages(Catalog.load_dir(root))
    assert "aws/expansions/x.yaml: rule id aws.x is used more than once" in found
    assert "aws/expansions/x.yaml: type google_lb_node does not belong to aws" in found
    assert "aws/expansions/x.yaml: aws_lb#node is declared more than once" in found
    assert (
        "aws/expansions/x.yaml: expansion aws.x when: reads "
        "'resource'; it may read only attrs, region, zone" in found
    )
    assert (
        "aws/defaults/x.yaml: default aws_instance.a when: reads "
        "'usage'; it may read only attrs, region" in found
    )
    assert "aws/defaults/x.yaml: default aws_instance.a is declared more than once" in found
    assert "aws/edges.yaml: edge rule aws_instance.subnet_id is declared more than once" in found
    assert "aws/assumptions.yaml: assumption for aws_ami is declared more than once" in found
    assert (
        "manual_usage_keys.yaml: manual usage key "
        "bytes_processed_per_month is declared more than once" in found
    )


def test_issue_is_a_value():
    assert CatalogIssue("a", "b") == CatalogIssue("a", "b")


def test_builtin_catalog_validates():
    catalog = Catalog.load_builtin()
    assert catalog.cost_models()
    assert catalog.validate() == []


def _allowance(**extra: object) -> dict[str, object]:
    return {
        "id": "sqs_requests",
        "label": "SQS 1 million requests",
        "service": "AWSQueueService",
        "filters": {"productFamily": "API Request"},
        "unit": "request",
        "amount": 1000000,
        "scope": "account",
        "source": "https://aws.amazon.com/sqs/pricing/",
        "checked": "2026-12-23",
        **extra,
    }


def test_loads_free_allowances(write_catalog):
    root = write_catalog({"aws/free_allowances.yaml": [_allowance()]})
    catalog = Catalog.load_dir(root)
    assert catalog.validate() == []
    ((provider, allowance),) = catalog.free_allowances()
    assert provider == "aws"
    assert allowance.amount == 1000000
    assert allowance.scope == "account"


def test_validate_reports_bad_free_allowances(write_catalog):
    root = write_catalog(
        {
            "aws/free_allowances.yaml": [
                _allowance(),
                _allowance(filters={"queueType": "${attrs.fifo}"}),
                _allowance(id="kms", scope="planet"),
            ]
        }
    )
    found = messages(Catalog.load_dir(root))
    assert any("free allowance sqs_requests is declared more than once" in m for m in found)
    assert any("templates are not allowed" in m for m in found)
    assert any("entry 3" in m and "scope" in m for m in found)


def test_builtin_free_allowances_name_their_source():
    allowances = Catalog.load_builtin().free_allowances()
    assert {p for p, _ in allowances} == {
        *("aws", "azure", "gcp"),
        *("cloudflare", "neon", "supabase", "tailscale", "upstash"),
    }
    ids = {(p, a.id) for p, a in allowances}
    assert {
        ("aws", "cloudfront_data_out"),
        ("aws", "cloudfront_requests"),
        ("aws", "internet_egress"),
        ("aws", "sqs_requests"),
        ("aws", "cloudwatch_logs_ingestion"),
        ("aws", "lambda_requests"),
        ("aws", "lambda_duration"),
        ("aws", "kms_requests"),
        ("azure", "internet_egress"),
        ("azure", "functions_executions"),
        ("azure", "log_analytics_ingestion"),
        ("gcp", "cloud_run_requests"),
        ("gcp", "cloud_logging"),
    } <= ids
    for _, allowance in allowances:
        assert allowance.source.scheme == "https"
        assert allowance.checked.year >= 2026


def test_shared_tables_serve_every_model_and_hidden_rule(write_catalog, cost_model, hidden_rule):
    own = cost_model(quantity="tables.size[attrs.size]")
    own["tables"] = {"size": {"small": 3}}
    hidden = hidden_rule()
    hidden["components"][0]["quantity"] = "tables.size[resource.attrs.size]"
    root = write_catalog(
        {
            "aws/costmodels/aws_nat_gateway.yaml": own,
            "aws/hidden/rules.yaml": [hidden],
            "aws/tables.yaml": {
                "references": ["https://example.com/sizes"],
                "tables": {"size": {"small": 1, "large": 2}, "family": {"a": "b"}},
            },
        }
    )
    catalog = Catalog.load_dir(root)
    assert catalog.validate() == []
    model = catalog.cost_model("aws_nat_gateway")
    assert model is not None
    assert model.tables == {"size": {"small": 3}, "family": {"a": "b"}}
    assert catalog.hidden_rules()[0].tables["size"] == {"small": 1, "large": 2}


def _worked_out(**more):
    rule = {
        "types": ["aws_nat_gateway"],
        "usage_key": "bytes_processed_per_month",
        "value": "stack.resources * 2",
        "range": [0.5, 2],
        "reason": "Assumed",
        "reference": REF,
    }
    return {**rule, **more}


def test_a_rule_that_works_a_figure_out_is_a_source_for_it(write_catalog, cost_model):
    model = cost_model(
        quantity="usage.bytes_processed_per_month", usage_keys=["bytes_processed_per_month"]
    )
    files = {
        "aws/costmodels/aws_nat_gateway.yaml": model,
        "aws/usage_assumptions.yaml": [_worked_out()],
    }
    catalog = Catalog.load_dir(write_catalog(files))
    assert messages(catalog) == []
    assert [r.value for r in catalog.usage_assumptions("aws_nat_gateway")] == [
        "stack.resources * 2"
    ]


def test_problems_in_rules_that_work_figures_out(write_catalog, cost_model):
    rules = [
        _worked_out(range=[2, 1]),
        _worked_out(usage_key="unused", value="stack.size + usage.unread"),
        _worked_out(types=["azurerm_nat_gateway"], usage_key="unused", value="zone"),
    ]
    model = cost_model()
    files = {
        "aws/costmodels/aws_nat_gateway.yaml": model,
        "aws/usage_assumptions.yaml": rules,
    }
    path = "aws/usage_assumptions.yaml: "
    found = [m.removeprefix(path) for m in messages(Catalog.load_dir(write_catalog(files)))]
    assert "usage assumption aws_nat_gateway unused value reads stack.size, which no stack has" in (
        found
    )
    assert "usage assumption for aws_nat_gateway fills unused, which nothing reads" in found
    assert "type azurerm_nat_gateway does not belong to aws" in found
    assert any("reads 'zone'; it may read only attrs, month_hours" in m for m in found)
    assert any(m.startswith("entry 1: range: ") for m in found)
