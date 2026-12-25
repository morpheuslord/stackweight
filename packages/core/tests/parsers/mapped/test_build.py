from typing import Any

import pytest
from pydantic import ValidationError

from stackweight.models.graph import EdgeKind
from stackweight.models.values import AttrValue, Origin, Source, Unknown
from stackweight.parsers.mapped.build import (
    Assumed,
    Built,
    Declared,
    Documented,
    MappedBuilder,
    Mappings,
    after_apply,
    is_absent,
    read_path,
    snake_case,
    type_paths,
)
from stackweight.parsers.mapped.schema import MappingFile, TypeSpec

ORIGIN = Origin(file="template.yaml", line=3)
REGION = AttrValue(value="eu-west-1", source=Source.CODE, origin=ORIGIN)
DOCS = "https://docs.example.com"

FILE = MappingFile.model_validate(
    {
        "format": "test",
        "provider": "aws",
        "docs": DOCS,
        "free": ["Meta::Wait"],
        "types": {
            "Net::Subnet": {
                "docs": DOCS,
                "type": "aws_subnet",
                "attributes": {"cidr_block": "Cidr"},
            },
            "Compute::Instance": {
                "docs": DOCS,
                "type": "aws_instance",
                "name_from": ["Name"],
                "attributes": {
                    "instance_type": "Type",
                    "ami": ["Image", "Template.Image"],
                    "tenancy": {"value": "default"},
                    "storage_type": {"from": "Class", "values": {"STD": "standard"}},
                    "mode": {"from": "Mode", "values": {"A": "a"}, "otherwise": "unknown"},
                    "gone": {"from": "Mode", "values": {"A": "a"}, "otherwise": "drop"},
                    "tags": {"tags": "Tags"},
                    "subnet_id": "Subnet",
                    "root_block_device": {"hook": "root"},
                    "ebs_block_device": {
                        "each": "Disks",
                        "object": {"volume_size": "Ebs.Size", "owner": "^Name"},
                    },
                    "options": {"object": {"cpu": "Cpu.Credits"}},
                },
                "placement": {"zone": ["Zone"], "subnet": ["Subnet"]},
                "children": [
                    {
                        "type": "aws_volume_attachment",
                        "each": "Attach",
                        "link": "instance_id",
                        "attributes": {"device_name": "Device"},
                    },
                    {"type": "aws_eip", "when": "PublicIp", "link": "instance"},
                ],
            },
            "Db::Instance": {
                "docs": DOCS,
                "type": "aws_db_instance",
                "type_choice": {"path": "Engine", "values": {"aurora": "aws_rds_cluster"}},
                "attributes": {"engine": "Engine"},
            },
            "Pool": {"docs": DOCS, "type": "aws_instance", "count": "Size"},
            "Rule": {
                "docs": DOCS,
                "type": "aws_lb_listener_rule",
                "attributes": {"server": "Server"},
                "references": [{"path": "Server", "type": "aws_instance", "attribute": "server"}],
            },
        },
    }
)


def declared(key: str, type_: str, properties: dict[str, Any], **kwargs: Any) -> Declared:
    return Declared(key, type_, properties, ORIGIN, REGION, **kwargs)


def build(*items: Declared, prefix: str = "") -> Built:
    hooks = {"root": lambda props: [{"volume_size": props["Root"]}] if "Root" in props else None}
    return MappedBuilder(Mappings([FILE]), prefix=prefix, hooks=hooks).build(items)


def values(built: Built, address: str) -> dict[str, Any]:
    return {k: v.value for k, v in built.resources[address].attributes.items()}


def test_every_attribute_form() -> None:
    built = build(
        declared(
            "web",
            "Compute::Instance",
            {
                "Name": "web-1",
                "Type": "m7g.large",
                "Template": {"Image": "ami-1"},
                "Class": "STD",
                "Mode": "A",
                "Tags": [{"Key": "env", "Value": "prod"}, "broken"],
                "Root": 20,
                "Disks": [{"Ebs": {"Size": 100}}, {}],
                "Cpu": {"Credits": "unlimited"},
            },
        )
    )
    assert values(built, "aws_instance.web") == {
        "instance_type": "m7g.large",
        "ami": "ami-1",
        "tenancy": "default",
        "storage_type": "standard",
        "mode": "a",
        "gone": "a",
        "tags": {"env": "prod"},
        "root_block_device": [{"volume_size": 20}],
        "ebs_block_device": [{"volume_size": 100, "owner": "web-1"}, {"owner": "web-1"}],
        "options": [{"cpu": "unlimited"}],
    }
    resource = built.resources["aws_instance.web"]
    assert resource.attributes["tenancy"].source is Source.DEFAULT
    assert resource.attributes["instance_type"].source is Source.CODE
    assert resource.placement.region.value == "eu-west-1"
    assert resource.source_ref == ORIGIN
    assert built.unknowns == []


def test_unlisted_lookup_values() -> None:
    built = build(declared("web", "Compute::Instance", {"Class": "io3", "Mode": "Z"}))
    attributes = built.resources["aws_instance.web"].attributes
    assert attributes["storage_type"].value == "io3"
    assert attributes["mode"].source is Source.UNKNOWN
    assert "gone" not in attributes


def test_reference_becomes_an_edge_and_no_unknown() -> None:
    built = build(
        declared("net", "Net::Subnet", {"Cidr": "10.0.0.0/24"}),
        declared("web", "Compute::Instance", {"Subnet": after_apply("aws_subnet.net")}),
    )
    assert [(e.source, e.target, e.kind) for e in built.edges] == [
        ("aws_instance.web", "aws_subnet.net", EdgeKind.REFERENCE)
    ]
    assert built.unknowns == []
    assert built.resources["aws_instance.web"].placement.subnet_id is not None


def test_reference_by_cloud_name() -> None:
    built = build(
        declared("web", "Compute::Instance", {"Name": "web-1"}),
        declared("rule", "Rule", {"Server": "web-1"}),
    )
    assert [(e.source, e.target) for e in built.edges] == [
        ("aws_lb_listener_rule.rule", "aws_instance.web")
    ]


def test_missing_parameter_is_a_fillable_unknown() -> None:
    size = Unknown.of("parameter Size has no value")
    built = build(
        declared(
            "web",
            "Compute::Instance",
            {"Type": size},
            missing={"Type": ["Size"]},
            variable_paths={"Type": "Size"},
        )
    )
    [record] = built.unknowns
    assert (record.address, record.attribute, record.variable, record.fillable) == (
        "aws_instance.web",
        "instance_type",
        "Size",
        True,
    )
    assert record.depends_on_vars == ["Size"]
    assert built.resources["aws_instance.web"].attributes["instance_type"].value is None


def test_parameter_and_default_sources() -> None:
    built = build(
        declared(
            "web",
            "Compute::Instance",
            {"Type": "t3.micro", "Image": "ami-1"},
            variable_paths={"Type": "Size", "Image": "Image"},
            default_paths=frozenset({"Image"}),
        )
    )
    attributes = built.resources["aws_instance.web"].attributes
    assert attributes["instance_type"].source is Source.VARIABLE
    assert attributes["ami"].source is Source.DEFAULT


def test_unknown_inside_a_block_keeps_the_known_part() -> None:
    disks = [{"Ebs": {"Size": Unknown.of("not known")}}, {"Ebs": {"Size": 8}}]
    built = build(declared("web", "Compute::Instance", {"Disks": disks, "Name": "n"}))
    block = built.resources["aws_instance.web"].attributes["ebs_block_device"]
    assert block.source is Source.UNKNOWN
    assert block.value == [{"volume_size": None, "owner": "n"}, {"volume_size": 8, "owner": "n"}]


def test_children() -> None:
    built = build(
        declared(
            "web",
            "Compute::Instance",
            {"Attach": [{"Device": "/dev/a"}, {"Device": "/dev/b"}], "PublicIp": True},
        )
    )
    assert sorted(built.resources) == [
        "aws_eip.web",
        "aws_instance.web",
        "aws_volume_attachment.web[0]",
        "aws_volume_attachment.web[1]",
    ]
    assert {(e.source, e.target) for e in built.edges} == {
        ("aws_eip.web", "aws_instance.web"),
        ("aws_volume_attachment.web[0]", "aws_instance.web"),
        ("aws_volume_attachment.web[1]", "aws_instance.web"),
    }


def test_unknown_children_are_one_placeholder() -> None:
    built = build(declared("web", "Compute::Instance", {"Attach": Unknown.of("no value")}))
    assert "aws_volume_attachment.web[*]" in built.resources
    assert [(u.address, u.attribute) for u in built.unknowns] == [
        ("aws_volume_attachment.web[*]", "count")
    ]


@pytest.mark.parametrize(
    ("size", "addresses"),
    [
        (2, ["aws_instance.p[0]", "aws_instance.p[1]"]),
        ("1", ["aws_instance.p[0]"]),
        (0, []),
        (None, ["aws_instance.p"]),
        (Unknown.of("no value"), ["aws_instance.p[*]"]),
        (1_000_000, ["aws_instance.p[*]"]),
    ],
)
def test_count(size: object, addresses: list[str]) -> None:
    assert sorted(build(declared("p", "Pool", {"Size": size})).resources) == addresses


def test_type_choice_changes_type_and_address() -> None:
    builder = MappedBuilder(Mappings([FILE]), prefix="stack.")
    assert builder.address("db", "Db::Instance", {"Engine": "aurora"}) == "stack.aws_rds_cluster.db"
    assert builder.address("db", "Db::Instance", {}) == "stack.aws_db_instance.db"
    assert builder.address("x", "Nope", {}) is None
    built = build(declared("db", "Db::Instance", {"Engine": "aurora"}), prefix="stack.")
    assert list(built.resources) == ["stack.aws_rds_cluster.db"]


def test_unmapped_types_are_counted_and_free_ones_are_not() -> None:
    built = build(
        declared("a", "Odd::Thing", {}),
        declared("b", "Odd::Thing", {}),
        declared("c", "Meta::Wait", {}),
    )
    assert built.unmapped == {"Odd::Thing": 2}
    assert built.resources == {}


def test_fold_case_and_duplicates() -> None:
    assert Mappings([FILE], fold_case=True).get("net::SUBNET") is not None
    assert Mappings([FILE]).get("net::SUBNET") is None
    with pytest.raises(ValueError, match="mapped twice"):
        Mappings([FILE, FILE])


def test_read_path() -> None:
    value = {"A": [{"B": 1}, {"C": 2}, {"B": 3}], "U": Unknown.of("why")}
    assert read_path(value, "A.*.B") == [1, 3]
    assert read_path(value, "A.1.C") == 2
    assert isinstance(read_path(value, "U.X.Y"), Unknown)
    assert is_absent(read_path(value, "A.9.B"))
    assert is_absent(read_path(value, "Z"))


def test_mapping_file_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        MappingFile.model_validate({"format": "x", "provider": "aws", "docs": DOCS, "typos": {}})


# Values written as text, properties kept by name, and what a hook may return

LOOSE = MappingFile.model_validate(
    {
        "format": "test",
        "provider": "aws",
        "docs": DOCS,
        "rest": True,
        "types": {
            "Loose": {
                "docs": DOCS,
                "type": "aws_thing",
                "type_choice": {"path": "Express", "present": "aws_express_thing"},
                "attributes": {
                    "size": {"from": "Size", "as": "number"},
                    "count_of": {"from": "CountOf", "as": "number", "default": 1},
                    "public": {"from": "Public", "as": "bool"},
                    "version": {"from": "Version", "as": "text"},
                    "groups": {"from": ["Groups", "Group"], "as": "list"},
                    "policy": {"from": "Policy", "as": "json"},
                    "zone": {"hook": "zone", "reads": ["Zone"]},
                    "mode": {"hook": "mode"},
                    "disks": {"each": "Disks", "object": {"size": "Ebs.Size", "owner": "^Name"}},
                },
                "children": [
                    {"type": "aws_part", "each": "Parts", "attributes": {"port": "Port"}},
                ],
            }
        },
    }
)


def loose(**properties: Any) -> Built:
    hooks = {
        "zone": lambda props: Assumed(f"{props.get('Zone', 'a')}", "the first zone"),
        "mode": lambda props: Documented("standard"),
    }
    return MappedBuilder(Mappings([LOOSE]), hooks=hooks).build(
        [declared("x", "Loose", properties, prefix="nested.")]
    )


@pytest.mark.parametrize(
    ("name", "attribute", "written", "read"),
    [
        ("Size", "size", "20", 20),
        ("Size", "size", " 2.50 ", 2.5),
        ("Size", "size", 7, 7),
        ("Public", "public", "True", True),
        ("Public", "public", False, False),
        ("Version", "version", 16, "16"),
        ("Group", "groups", "one", ["one"]),
        ("Groups", "groups", ["one", "two"], ["one", "two"]),
        ("Policy", "policy", {"Version": 1, "Statement": []}, '{"Version":1,"Statement":[]}'),
        ("Policy", "policy", '{"a": 1}', '{"a": 1}'),
    ],
)
def test_text_is_read_as_what_it_stands_for(
    name: str, attribute: str, written: object, read: object
) -> None:
    found = loose(**{name: written}).resources["nested.aws_thing.x"].attributes[attribute]
    assert (found.value, found.source) == (read, Source.CODE)


@pytest.mark.parametrize(
    ("name", "attribute", "written", "reason"),
    [
        ("Size", "size", "big", "'big' is not a number"),
        ("Size", "size", "nan", "'nan' is not a number"),
        ("Size", "size", True, "'True' is not a number"),
        ("Public", "public", "maybe", "'maybe' is neither true nor false"),
    ],
)
def test_text_of_another_kind_is_unknown(
    name: str, attribute: str, written: object, reason: str
) -> None:
    found = loose(**{name: written}).resources["nested.aws_thing.x"].attributes[attribute]
    assert found.is_unknown
    assert found.reason == reason


def test_a_document_with_an_unknown_part_keeps_its_text() -> None:
    bucket = Unknown(frozenset({"known after apply: b"}), text="${b.arn}")
    found = loose(Policy={"Resource": bucket}).resources["nested.aws_thing.x"].attributes["policy"]
    assert found.is_unknown
    assert found.value == '{"Resource":"${b.arn}"}'


def test_defaults_and_assumptions_say_what_they_are() -> None:
    attributes = loose(Zone="b").resources["nested.aws_thing.x"].attributes
    assert (attributes["count_of"].value, attributes["count_of"].source) == (1, Source.DEFAULT)
    assert (attributes["mode"].value, attributes["mode"].source) == ("standard", Source.DEFAULT)
    zone = attributes["zone"]
    assert (zone.value, zone.source, zone.reason) == ("b", Source.ASSUMED, "the first zone")


def test_other_properties_are_kept_without_secrets() -> None:
    properties = {
        "DBClusterArn": "arn",
        "KmsKey": "alias/a",
        "MasterUserPassword": "p1",
        "ApiKey": "p2",
        "Inner": {"SomeValue": 1, "AccessKey": "p3", "List": [{"AToken": "p4", "B": 2}]},
        "Parts": [{"Port": 1}],
    }
    built = loose(**properties)
    attributes = values(built, "nested.aws_thing.x")
    assert attributes["db_cluster_arn"] == "arn"
    assert attributes["kms_key"] == "alias/a"
    assert attributes["inner"] == [{"some_value": 1, "list": [{"b": 2}]}]
    assert "parts" not in attributes
    assert not {"p1", "p2", "p3", "p4"} & set(str(attributes).replace("'", " ").split())
    assert "nested.aws_part.x[0]" in built.resources


def test_a_type_chosen_by_what_is_set() -> None:
    assert list(loose(Express={}).resources) == ["nested.aws_express_thing.x"]


def test_every_path_a_mapping_reads() -> None:
    spec: TypeSpec = LOOSE.types["Loose"]
    assert set(type_paths(spec)) == {
        *("Size", "CountOf", "Public", "Version", "Groups", "Group", "Policy", "Zone", "Express"),
        *("Disks", "Disks.*.Ebs.Size", "Name", "Parts", "Parts.*.Port"),
    }


@pytest.mark.parametrize(
    ("name", "snake"),
    [
        ("DBClusterArn", "db_cluster_arn"),
        ("VpcId", "vpc_id"),
        ("EC2SecurityGroups", "ec_2_security_groups"),
        ("name", "name"),
    ],
)
def test_snake_case(name: str, snake: str) -> None:
    assert snake_case(name) == snake
