from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError
from support.estimating import attr, resource

from stackweight.estimate.adjustments import Commitment, DisplayCurrency, PricingAdjustments
from stackweight.estimate.inputs import attribute_activation, input_sources
from stackweight.models.values import AttrValue, Source, Unknown


def test_dotted_default_into_map_block():
    out = attribute_activation(
        {"settings": attr({"tier": "a"}), "settings.size": attr(5, Source.DEFAULT)}
    )
    assert out["settings"] == {"tier": "a", "size": 5}


def test_dotted_default_never_overrides_code_value():
    out = attribute_activation(
        {
            "root_block_device": attr([{"volume_size": 30}]),
            "root_block_device.volume_size": attr(8, Source.DEFAULT),
            "root_block_device.volume_type": attr("gp3", Source.DEFAULT),
        }
    )
    assert out["root_block_device"] == [{"volume_size": 30, "volume_type": "gp3"}]


def test_dotted_default_nested_two_levels():
    out = attribute_activation({"a.b.c": attr(1, Source.DEFAULT)})
    assert out["a"] == [{"b": [{"c": 1}]}]


def test_dotted_default_under_unknown_block_stays_unknown():
    out = attribute_activation(
        {"block": AttrValue.unknown("dynamic"), "block.size": attr(1, Source.DEFAULT)}
    )
    assert out["block"] == Unknown.of("dynamic")


def test_dotted_default_under_scalar_left_alone():
    out = attribute_activation({"block": attr("x"), "block.size": attr(1, Source.DEFAULT)})
    assert out["block"] == "x"


def test_input_sources_for_hidden_rule_paths():
    r = resource("aws_instance.web", attrs={"public": True}, zone="us-east-1a")
    refs = {"resource.type", "resource.attrs.public", "resource.zone", "usage.gb", "unit_bytes"}
    assert input_sources(refs, r) == {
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
