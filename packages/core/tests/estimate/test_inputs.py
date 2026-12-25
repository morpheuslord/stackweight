from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError
from support import realism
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


@pytest.mark.parametrize(
    ("template", "attributes", "usd"),
    [
        ("aws_launch_template", {"monitoring": [{"enabled": True}]}, "6.30"),
        ("aws_launch_template", {"monitoring": [{"enabled": False}]}, None),
        ("aws_launch_template", {}, None),
        # A launch configuration has detailed monitoring on unless it says otherwise.
        ("aws_launch_configuration", {}, "6.30"),
        ("aws_launch_configuration", {"enable_monitoring": False}, None),
    ],
)
def test_a_group_pays_for_detailed_monitoring(
    template: str, attributes: dict[str, object], usd: str | None
) -> None:
    """Seven metrics at 0.30 for each of three machines."""
    argument = template.removeprefix("aws_")
    found = realism.estimate(
        {
            f"{template}.web": {"instance_type": "m5.large", **attributes},
            "aws_autoscaling_group.web": {
                "min_size": 3,
                "operating_system": "Linux",
                argument: {"ref": f"{template}.web"},
            },
        }
    )
    lines = {i.component_id: i.monthly_usd for i in found.line_items}
    assert lines["instance_hours"] == 3 * 730 * Decimal("0.096")
    assert lines.get("detailed_monitoring") == (Decimal(usd) if usd else None)
