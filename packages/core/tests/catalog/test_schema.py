import pytest
from pydantic import ValidationError

from stackweight.catalog.schema import (
    CostComponent,
    CostModel,
    DataSourceAssumption,
    DefaultRule,
    ExpansionRule,
    PriceSelector,
    UsageMapping,
)
from stackweight.pricing.selector import PriceSelector as PricingSelector
from stackweight.units import SECONDS_PER_MONTH

REF = "https://aws.amazon.com/vpc/pricing/"
PRICE = {"service": "AmazonEC2", "filters": {"productFamily": "NAT Gateway"}}


def component(**extra):
    data = {"id": "hours", "unit": "hour", "quantity": "730", "price": PRICE}
    data.update(extra)
    return data


def test_price_selector_is_the_pricing_model():
    assert PriceSelector is PricingSelector


def test_cost_model_requires_reference():
    with pytest.raises(ValidationError, match="references"):
        CostModel.model_validate(
            {
                "type": "aws_nat_gateway",
                "provider": "aws",
                "references": [],
                "components": [component()],
            }
        )
    with pytest.raises(ValidationError, match="references"):
        CostModel.model_validate(
            {"type": "aws_nat_gateway", "provider": "aws", "components": [component()]}
        )


def test_cost_model_rejects_unknown_keys_and_bad_urls():
    with pytest.raises(ValidationError, match="extra"):
        CostModel.model_validate(
            {
                "type": "t",
                "provider": "aws",
                "references": [REF],
                "components": [component(qty="1")],
            }
        )
    with pytest.raises(ValidationError, match="URL"):
        CostModel.model_validate(
            {
                "type": "t",
                "provider": "aws",
                "references": ["not a url"],
                "components": [component()],
            }
        )


def test_component_ids_unique_within_model():
    with pytest.raises(ValidationError, match="more than once"):
        CostModel.model_validate(
            {
                "type": "t",
                "provider": "aws",
                "references": [REF],
                "components": [component(), component()],
            }
        )


def test_component_category_from_usage_keys():
    assert CostComponent.model_validate(component()).category == "fixed"
    usage = CostComponent.model_validate(
        component(quantity="usage.gb_per_month", usage_keys=["gb_per_month"])
    )
    assert usage.category == "usage"


def test_usage_keys_are_identifiers_and_unique():
    with pytest.raises(ValidationError, match="lower case identifier"):
        CostComponent.model_validate(component(usage_keys=["Bad-Key"]))
    with pytest.raises(ValidationError, match="repeated"):
        CostComponent.model_validate(component(usage_keys=["a", "a"]))


def test_assumed_default_requires_reason():
    base = {"type": "aws_instance", "attribute": "x", "value": 8, "reference": REF}
    with pytest.raises(ValidationError, match="reason is required"):
        DefaultRule.model_validate({**base, "source": "assumed"})
    rule = DefaultRule.model_validate({**base, "source": "assumed", "reason": "AMI not known"})
    assert rule.reason == "AMI not known"
    assert DefaultRule.model_validate({**base, "source": "default"}).reason is None


def test_expansion_rule_ids_checked():
    base = {
        "type": "aws_db_instance",
        "when": "true",
        "derived_type": "aws_db_instance",
        "name_suffix": "standby",
        "placement": "other_zone",
        "reference": REF,
    }
    assert ExpansionRule.model_validate({**base, "id": "aws.rds_standby"}).cost == "parent"
    with pytest.raises(ValidationError, match="lower case"):
        ExpansionRule.model_validate({**base, "id": "Bad Id"})


def test_usage_mapping_named_factor():
    mapping = UsageMapping.model_validate(
        {
            "type": "aws_s3_bucket",
            "dimension": "object_put_per_s",
            "usage_key": "put_requests",
            "factor": "SECONDS_PER_MONTH",
        }
    )
    assert mapping.factor == SECONDS_PER_MONTH
    with pytest.raises(ValidationError):
        UsageMapping.model_validate(
            {"type": "t", "dimension": "d", "usage_key": "k", "factor": "DAYS_PER_YEAR"}
        )


def test_assumption_needs_values():
    with pytest.raises(ValidationError, match="needs attributes or regions"):
        DataSourceAssumption(type="aws_region", reason="r", reference=REF)
    with pytest.raises(ValidationError, match="at least one attribute"):
        DataSourceAssumption(
            type="aws_region", regions={"us-east-2": {}}, reason="r", reference=REF
        )


def test_assumption_values_for_region():
    zones = DataSourceAssumption(
        type="aws_availability_zones",
        attributes={"group_names": ["{region}"]},
        regions={"us-east-2": {"names": ["us-east-2a"]}},
        reason="r",
        reference=REF,
    )
    assert zones.values_for("us-east-2") == {"group_names": ["us-east-2"], "names": ["us-east-2a"]}
    assert zones.values_for("eu-west-1") == "no assumed values for region eu-west-1"
    assert zones.values_for(None) == "region not known"
    nested = DataSourceAssumption(
        type="aws_region",
        attributes={"tags": {"r": "{region}", "n": 1}},
        reason="r",
        reference=REF,
    )
    assert nested.values_for("ap-south-1") == {"tags": {"r": "ap-south-1", "n": 1}}
    assert nested.values_for(None) == "region not known"
    fixed = DataSourceAssumption(type="aws_region", attributes={"n": 1}, reason="r", reference=REF)
    assert fixed.values_for(None) == {"n": 1}


def test_assumption_fills_in_the_arguments_a_data_source_sets():
    image = DataSourceAssumption(
        type="google_compute_image",
        attributes={"self_link": "projects/{project}/global/images/family/{family}"},
        reason="r",
        reference=REF,
    )
    found = image.values_for(None, {"project": "rhel-cloud", "family": "rhel-9"})
    assert found == {"self_link": "projects/rhel-cloud/global/images/family/rhel-9"}
    assert image.values_for(None, {"project": "rhel-cloud"}) == "family not known"
