from pathlib import Path

import pytest
from support.resources import make_resource

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_attributes
from stackweight.catalog.defaults import apply_defaults
from stackweight.models.values import AttrValue, Source, Unknown

FIXTURE = Path(__file__).parents[1] / "fixtures" / "catalog"


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load_dir(FIXTURE)


def test_fixture_catalog_is_valid(catalog: Catalog) -> None:
    assert catalog.validate() == []


def test_default_fills_missing_attribute(catalog: Catalog) -> None:
    out = apply_defaults(make_resource("aws_instance.api", {"instance_type": "t3.micro"}), catalog)
    tenancy = out.attributes["tenancy"]
    assert tenancy.value == "default"
    assert tenancy.source is Source.DEFAULT
    assert out.attributes["instance_type"].source is Source.CODE


def test_default_never_overrides_code_value(catalog: Catalog) -> None:
    variable = AttrValue(value="dedicated", source=Source.VARIABLE)
    out = apply_defaults(
        make_resource(
            "aws_instance.api", {"tenancy": variable, "root_block_device": [{"volume_type": "io2"}]}
        ),
        catalog,
    )
    assert out.attributes["tenancy"] == variable
    assert "root_block_device.volume_type" not in out.attributes


def test_override_and_unknown_values_stay(catalog: Catalog) -> None:
    override = AttrValue(value="host", source=Source.OVERRIDE)
    unknown = AttrValue.unknown("variable has no value: blocks")
    out = apply_defaults(
        make_resource("aws_instance.api", {"tenancy": override, "root_block_device": unknown}),
        catalog,
    )
    assert out.attributes["tenancy"] == override
    assert out.attributes["root_block_device"] == unknown
    assert "root_block_device.volume_size" not in out.attributes


def test_assumed_default_carries_reason(catalog: Catalog) -> None:
    out = apply_defaults(make_resource("aws_instance.api", {}), catalog)
    size = out.attributes["root_block_device.volume_size"]
    assert size.value == 8
    assert size.source is Source.ASSUMED
    assert size.reason == "the root volume size comes from the image, which needs a live lookup"
    assert out.attributes["root_block_device.volume_type"].value == "gp3"


def test_nested_default_fills_block_written_without_the_key(catalog: Catalog) -> None:
    out = apply_defaults(
        make_resource("aws_instance.api", {"root_block_device": [{"volume_size": 30}]}), catalog
    )
    assert "root_block_device.volume_size" not in out.attributes
    assert out.attributes["root_block_device.volume_type"].value == "gp3"


def test_conditional_defaults_pick_the_rule_that_applies(catalog: Catalog) -> None:
    with_iops = apply_defaults(make_resource("aws_db_instance.a", {"iops": 3000}), catalog)
    without = apply_defaults(make_resource("aws_db_instance.b", {}), catalog)
    assert with_iops.attributes["storage_type"].value == "io1"
    assert without.attributes["storage_type"].value == "gp2"
    assert without.attributes["multi_az"].value is False


def test_a_block_with_one_unknown_part_still_gets_its_defaults() -> None:
    catalog = Catalog.load_builtin()
    block = [{"volume_size": 50, "kms_key_id": "${aws_kms_key.main.arn}"}]
    partly = AttrValue(
        value=block, source=Source.UNKNOWN, reason="known after apply: aws_kms_key.main.arn"
    )
    out = apply_defaults(make_resource("aws_instance.api", {"root_block_device": partly}), catalog)
    (root,) = plain_attributes(out.attributes)["root_block_device"]
    assert root["volume_size"] == 50
    assert root["volume_type"] == "gp3"
    assert isinstance(root["kms_key_id"], Unknown)


def test_condition_on_unknown_makes_the_default_unknown(catalog: Catalog) -> None:
    engine = AttrValue.unknown("variable has no value: engine")
    out = apply_defaults(make_resource("aws_db_instance.a", {"engine": engine}), catalog)
    port = out.attributes["port"]
    assert port.is_unknown
    assert port.reason is not None and "variable has no value: engine" in port.reason


def test_condition_false_leaves_attribute_absent(catalog: Catalog) -> None:
    out = apply_defaults(make_resource("aws_db_instance.a", {"engine": "mysql"}), catalog)
    assert "port" not in out.attributes


def test_condition_error_becomes_unknown(catalog: Catalog) -> None:
    # The port rule reads attrs.engine; without it CEL reports a missing key.
    out = apply_defaults(make_resource("aws_db_instance.a", {}), catalog)
    assert out.attributes["port"].is_unknown
    assert "port" in (out.attributes["port"].reason or "")


def test_types_without_defaults_and_data_sources_are_unchanged(catalog: Catalog) -> None:
    bucket = make_resource("aws_s3_bucket.b", {"bucket": "b"})
    assert apply_defaults(bucket, catalog) is bucket
    data = make_resource("aws_instance.x", {}, mode="data")
    assert apply_defaults(data, catalog) is data


def test_null_counts_as_not_set(catalog: Catalog) -> None:
    out = apply_defaults(make_resource("aws_db_instance.a", {"multi_az": None}), catalog)
    assert out.attributes["multi_az"].value is False
