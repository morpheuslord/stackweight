from support.resources import code, make_resource

from stackweight.catalog.activation import (
    plain_attributes,
    plain_value,
    resource_activation,
)
from stackweight.models.values import AttrValue, Source, Unknown


def test_plain_value_strips_provenance_and_keeps_unknown_reason() -> None:
    assert plain_value(code(3)) == 3
    assert plain_value(AttrValue.unknown("not set")) == Unknown.of("not set")


def test_flags_written_as_text_are_flags() -> None:
    attrs = {"monitoring": code("true"), "disks": code([{"encrypted": "false", "name": "truest"}])}
    assert plain_attributes(attrs) == {
        "monitoring": True,
        "disks": [{"encrypted": False, "name": "truest"}],
    }


def test_dotted_defaults_merge_into_first_block() -> None:
    attrs = {
        "root_block_device": code([{"volume_size": 30}, {"volume_size": 5}]),
        "root_block_device.volume_type": AttrValue(value="gp3", source=Source.DEFAULT),
        "root_block_device.volume_size": AttrValue(value=8, source=Source.DEFAULT),
    }
    assert plain_attributes(attrs) == {
        "root_block_device": [{"volume_size": 30, "volume_type": "gp3"}, {"volume_size": 5}]
    }


def test_dotted_default_creates_missing_block_and_nests() -> None:
    attrs = {
        "a.b.c": AttrValue(value=1, source=Source.DEFAULT),
        "m.k": AttrValue(value=2, source=Source.DEFAULT),
        "m": code({"x": 1}),
    }
    assert plain_attributes(attrs) == {"a": [{"b": [{"c": 1}]}], "m": {"x": 1, "k": 2}}


def test_dotted_default_leaves_unknown_and_scalar_blocks() -> None:
    unknown = AttrValue.unknown("known after apply")
    attrs = {
        "blk": unknown,
        "blk.size": AttrValue(value=1, source=Source.DEFAULT),
        "s": code("text"),
        "s.size": AttrValue(value=1, source=Source.DEFAULT),
    }
    out = plain_attributes(attrs)
    assert out["blk"] == Unknown.of("known after apply")
    assert out["s"] == "text"


def test_plain_attributes_in_name_order() -> None:
    attrs = {"z": code(1), "a.size": AttrValue(value=2, source=Source.DEFAULT), "m": code(3)}
    assert list(plain_attributes(attrs)) == ["m", "z", "a"]
    assert list(plain_attributes({"b": code(1), "a": code(2)})) == ["a", "b"]


def test_resource_activation_has_attrs_region_and_zone() -> None:
    resource = make_resource("aws_instance.a", {"instance_type": "t3.micro"}, zone="eu-west-1a")
    assert resource_activation(resource) == {
        "attrs": {"instance_type": "t3.micro"},
        "region": "eu-west-1",
        "zone": "eu-west-1a",
    }
    bare = make_resource("aws_instance.b", {}, region=None)
    activation = resource_activation(bare)
    assert activation["region"] == Unknown.of("not set")


def test_null_arguments_are_left_out() -> None:
    attributes = {
        "kms_key_id": AttrValue(value=None, source=Source.CODE),
        "disk": AttrValue(value=[{"size": 20, "type": None}], source=Source.CODE),
        "disk.type": AttrValue(value="standard", source=Source.DEFAULT),
    }
    assert plain_attributes(attributes) == {"disk": [{"size": 20, "type": "standard"}]}
