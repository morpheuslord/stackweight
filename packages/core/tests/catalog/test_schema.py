import pytest
from pydantic import ValidationError

from stackweight.catalog.schema import (
    CostComponent,
    CostModel,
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
