import json
from pathlib import Path

import pytest

from stackweight.catalog import Catalog
from stackweight.catalog.coverage import coverage_report, provider_types
from stackweight.errors import StackweightError

REF = "https://aws.amazon.com/vpc/pricing/"


def schema_file(tmp_path: Path) -> Path:
    data = {
        "format_version": "1.0",
        "provider_schemas": {
            "registry.terraform.io/hashicorp/aws": {
                "resource_schemas": {"aws_nat_gateway": {}, "aws_vpc": {}, "aws_mq_broker": {}},
                "data_source_schemas": {"aws_ami": {}},
            },
            "registry.terraform.io/hashicorp/google": {"resource_schemas": {"google_x": {}}},
            "registry.terraform.io/hashicorp/random": {"resource_schemas": {"random_id": {}}},
        },
    }
    path = tmp_path / "providers.schema.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_provider_types(tmp_path):
    types = provider_types([schema_file(tmp_path)])
    assert types == {"aws": {"aws_nat_gateway", "aws_vpc", "aws_mq_broker"}, "gcp": {"google_x"}}


def test_provider_types_rejects_other_json(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("[1]", encoding="utf-8")
    with pytest.raises(StackweightError, match="not a provider schema"):
        provider_types([bad])


def test_report_lists_coverage_backlog_and_filters(
    tmp_path, write_catalog, cost_model, hidden_rule
):
    checked = cost_model("aws_eip", filters_checked="2026-12-19")
    root = write_catalog(
        {
            "aws/costmodels/aws_nat_gateway.yaml": cost_model(),
            "aws/costmodels/aws_eip.yaml": checked,
            "aws/free.yaml": {"references": [REF], "types": ["aws_vpc"]},
            "aws/hidden/ip.yaml": [hidden_rule(explanation="Charged | hourly.")],
            "aws/expansions/x.yaml": [
                {
                    "id": "aws.lb_nodes",
                    "type": "aws_lb",
                    "when": "true",
                    "derived_type": "aws_lb",
                    "name_suffix": "node",
                    "placement": "per_subnet_zone",
                    "reference": REF,
                }
            ],
        }
    )
    catalog = Catalog.load_dir(root)
    report = coverage_report(catalog, provider_types([schema_file(tmp_path)]), {"aws": "6.0.0"})
    assert "| AWS | 2 | 1 | 1 | 1 |" in report
    assert "| `aws_nat_gateway` | `hours` (fixed) | no |" in report
    assert "- `aws_vpc`" in report
    assert "Charged \\| hourly." in report
    assert "| `aws.lb_nodes` | `aws_lb` | `aws_lb` (`#node`) | per_subnet_zone | parent |" in report
    assert "### AWS (6.0.0): 1 types not covered" in report
    assert "- `aws_mq_broker`" in report
    assert "### Azure (version not recorded): 0 types not covered" in report
    assert "| `aws_nat_gateway` | `hours` | AmazonEC2 | `usageType: *NatGateway-Hours` |" in report
    assert "| `aws_eip` | `hours` | AmazonEC2" not in report
    assert "| rule `aws.public_ipv4` | `address_hours` |" in report


def test_report_without_schema_or_unchecked_filters(write_catalog, cost_model):
    root = write_catalog(
        {"aws/costmodels/aws_eip.yaml": cost_model("aws_eip", filters_checked="2026-12-19")}
    )
    report = coverage_report(Catalog.load_dir(root))
    assert "No provider schema was given" in report
    assert "| none | | | |" in report
    assert report.endswith("\n") and not report.endswith("\n\n")


def test_checked_in_coverage_doc_is_current() -> None:
    doc = Path(__file__).parents[4] / "docs" / "catalog" / "coverage.md"
    assert doc.read_text(encoding="utf-8") == coverage_report(Catalog.load_builtin()), (
        "run: stackweight catalog coverage --out docs/catalog/coverage.md"
    )
