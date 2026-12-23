"""The cost part of the AI prompt names the free allowances the estimate took off."""

from __future__ import annotations

from decimal import Decimal

from stackweight.estimate.model import Coverage, Estimate, LineItem, ResourceState, Totals
from stackweight_server.ai.prompt import _cost


def test_cost_lines_name_free_allowances() -> None:
    items = [
        LineItem(
            address="aws_cloudfront_distribution.web",
            component_id="data_out",
            category="usage",
            quantity=Decimal(2000),
            unit="GB",
            unit_price_usd=Decimal("0.109"),
            monthly_usd=Decimal("218"),
            priced=True,
        ),
        LineItem(
            address="adjustment.aws",
            component_id="adjustment:free_allowance",
            category="usage",
            quantity=Decimal(1024),
            unit="GB",
            unit_price_usd=Decimal("-0.109"),
            monthly_usd=Decimal("-111.616"),
            priced=True,
            rule_id="aws.free.cloudfront_data_out",
            label="AWS free allowance: CloudFront 1 TB data out",
        ),
    ]
    estimate = Estimate(
        line_items=items,
        resource_states={"aws_cloudfront_distribution.web": ResourceState.PRICED},
        totals=Totals(
            total_usd=Decimal("106.384"),
            by_provider={"aws": Decimal("106.384")},
            by_category={"usage": Decimal("106.384")},
            by_service={"AmazonCloudFront": Decimal("106.384")},
        ),
        coverage=Coverage(counts=dict.fromkeys(ResourceState, 0), unpriced_reasons={}, score=1.0),
        snapshot_ids={},
    )
    lines, _ = _cost(estimate, None)
    free = [line for line in lines if line.startswith("Free allowances")]
    assert len(free) == 1
    assert "AWS free allowance: CloudFront 1 TB data out" in free[0]
