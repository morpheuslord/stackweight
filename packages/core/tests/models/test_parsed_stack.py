import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import (
    InventoryStats,
    ParsedStack,
    StackWarning,
    UnknownRecord,
)
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Origin, Source


def _resource(address: str, type_: str, name: str) -> Resource:
    return Resource(
        address=address,
        provider="aws",
        type=type_,
        name=name,
        attributes={"instance_type": AttrValue(value="t3.micro", source=Source.CODE)},
        placement=Placement(region=AttrValue(value="eu-west-1", source=Source.CODE)),
        source_ref=Origin(file="main.tf", line=4),
    )


@pytest.fixture
def sample_stack() -> ParsedStack:
    return ParsedStack(
        schema_version="1.0",
        tool_version="0.0.0",
        stack_kind="terraform",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        resources=[
            _resource("aws_instance.api[0]", "aws_instance", "api"),
            _resource("aws_subnet.a", "aws_subnet", "a"),
            _resource("aws_vpc.main", "aws_vpc", "main"),
        ],
        edges=[
            Edge(source="aws_instance.api[0]", target="aws_subnet.a", kind=EdgeKind.REFERENCE),
            Edge(source="aws_subnet.a", target="aws_vpc.main", kind=EdgeKind.REFERENCE),
        ],
        unknowns=[
            UnknownRecord(
                address=None,
                attribute=None,
                reason="variable has no value: env",
                fillable=True,
                variable="env",
            )
        ],
        inventory=InventoryStats(files_total=3, files_parsed=2, files_skipped=1),
        warnings=[StackWarning(code="hcl_syntax", message="bad", origin=Origin(file="x.tf"))],
    )


def test_round_trip_canonical(sample_stack: ParsedStack) -> None:
    data = sample_stack.to_canonical_json()
    assert ParsedStack.model_validate_json(data).to_canonical_json() == data


def test_canonical_json_is_compact_and_sorted(sample_stack: ParsedStack) -> None:
    data = sample_stack.to_canonical_json()
    assert b"\n" not in data
    assert b'", "' not in data
    assert data == json.dumps(json.loads(data), sort_keys=True, separators=(",", ":")).encode()


def test_rejects_unknown_fields(sample_stack: ParsedStack) -> None:
    d = json.loads(sample_stack.to_canonical_json())
    d["extra"] = 1
    with pytest.raises(ValidationError):
        ParsedStack.model_validate(d)


def test_rejects_wrong_schema_version(sample_stack: ParsedStack) -> None:
    d = json.loads(sample_stack.to_canonical_json())
    d["schema_version"] = "2.0"
    with pytest.raises(ValidationError):
        ParsedStack.model_validate(d)


def test_edge_serialises_from_to() -> None:
    e = Edge(source="a", target="b", kind=EdgeKind.REFERENCE)
    assert json.loads(e.model_dump_json(by_alias=True)) == {
        "from": "a",
        "to": "b",
        "kind": "reference",
        "attribute": None,
    }


def test_edge_validates_from_alias() -> None:
    e = Edge.model_validate({"from": "a", "to": "b", "kind": "network"})
    assert (e.source, e.target, e.kind) == ("a", "b", EdgeKind.NETWORK)


def test_resource_lookup(sample_stack: ParsedStack) -> None:
    assert sample_stack.resource("aws_subnet.a").name == "a"
    with pytest.raises(KeyError):
        sample_stack.resource("aws_subnet.missing")


def test_placement_defaults_unknown() -> None:
    p = Placement()
    for field in (p.region, p.zone, p.network_id, p.subnet_id):
        assert field.is_unknown
        assert field.reason == "not set"
