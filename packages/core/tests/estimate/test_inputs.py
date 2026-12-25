from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError
from support.estimating import SimpleGraph, resource

from stackweight.estimate.adjustments import Commitment, DisplayCurrency, PricingAdjustments
from stackweight.estimate.inputs import ResourceFacts, input_sources
from stackweight.models.values import Source


def test_input_sources_for_hidden_rule_paths():
    r = resource("aws_instance.web", attrs={"public": True}, zone="us-east-1a")
    refs = {"resource.type", "resource.attrs.public", "resource.zone", "usage.gb", "unit_bytes"}
    assert input_sources(refs, ResourceFacts(r, SimpleGraph([r]))) == {
        "public": Source.CODE,
        "usage.gb": Source.USAGE,
        "zone": Source.CODE,
    }


def test_adjustment_validation():
    with pytest.raises(ValidationError, match="between 0 and 100"):
        PricingAdjustments(discount_pct={"aws": Decimal(101)})
    with pytest.raises(ValidationError, match="range_low"):
        PricingAdjustments(range_low=2, range_high=1)
    commitment = Commitment(
        provider="aws",
        kind="reserved",
        coverage_pct=Decimal(50),
        term_years=1,
        payment="no_upfront",
    )
    with pytest.raises(ValidationError, match="more than one"):
        PricingAdjustments(commitments=[commitment, commitment])
    with pytest.raises(ValidationError, match="between 0 and 100"):
        commitment.model_validate({**commitment.model_dump(), "coverage_pct": "150"})
    with pytest.raises(ValidationError, match="three capital letters"):
        DisplayCurrency(code="eur", usd_rate=Decimal(1), rate_date=date(2026, 12, 1))
    with pytest.raises(ValidationError, match="greater than zero"):
        DisplayCurrency(code="EUR", usd_rate=Decimal(0), rate_date=date(2026, 12, 1))
