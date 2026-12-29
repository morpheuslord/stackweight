"""AWS types with a charge that no price list holds: the rest worked out by hand, the gap named."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from support.realism import estimate

EVALUATION = "aws_bedrockagentcore_online_evaluation_config.e"

CASES: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, str], set[str]]] = [
    # 5 million tokens read at 0.20 a million, half a million written at 1.00.
    (
        EVALUATION,
        {"online_evaluation_config_name": "e"},
        {"input_tokens_per_month": 5_000_000, "output_tokens_per_month": 500_000},
        {"input_tokens": "1.00", "output_tokens": "0.50"},
        {"tasks"},
    ),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0].split(".")[0])
def test_the_priced_part_is_right_and_the_gap_is_named(
    case: tuple[str, dict[str, Any], dict[str, Any], dict[str, str], set[str]],
) -> None:
    address, attributes, usage, lines, gaps = case
    items = estimate({address: attributes}, {address: usage}).line_items
    priced = {i.component_id: i.monthly_usd for i in items if i.priced}
    assert {k: round(v or Decimal(0), 2) for k, v in priced.items()} == {
        k: Decimal(v) for k, v in lines.items()
    }
    assert {i.component_id for i in items if not i.priced} == gaps
