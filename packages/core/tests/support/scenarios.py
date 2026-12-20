"""A small stack, catalog and prices for scenario tests. Prices are made up for tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from stackweight.catalog import Catalog
from stackweight.catalog.content import Located
from stackweight.catalog.schema import UsageMapping
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import InventoryStats, ParsedStack, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue
from support.estimating import MemoryPrices, component, cost_model, make_catalog, resource

INSTANCE = cost_model(
    "aws_instance",
    component(
        "hours",
        "730",
        filters={"instanceType": "${attrs.instance_type}", "usagetype": "*BoxUsage*"},
        unit="Hrs",
    ),
)
BUCKET = cost_model(
    "aws_s3_bucket",
    component(
        "puts",
        "usage.put_requests_per_month",
        service="AmazonS3",
        filters={"usagetype": "*Requests-Tier1"},
        unit="Requests",
        qty_unit="request",
        usage_keys=["put_requests_per_month"],
    ),
)


def scenario_catalog() -> Catalog:
    catalog = make_catalog([INSTANCE, BUCKET])
    content = catalog.content
    content.usage_maps = [
        Located(
            "aws/usage_map.yaml",
            "aws",
            UsageMapping(
                type="aws_s3_bucket",
                dimension="object_put_per_s",
                usage_key="put_requests_per_month",
                factor=1.0,
            ),
        )
    ]
    return Catalog(content)


def scenario_prices() -> MemoryPrices:
    return (
        MemoryPrices()
        .add("T9", "0.0416", instanceType="t9.fictional", usagetype="BoxUsage:t9.fictional")
        .add("M9", "0.2", instanceType="m9.fictional", usagetype="BoxUsage:m9.fictional")
        .add("PUT", "0.000005", service="AmazonS3", unit="Requests", usagetype="Requests-Tier1")
    )


def make_stack(
    resources: list[Resource],
    unknowns: Sequence[UnknownRecord] = (),
    edges: Sequence[Edge] = (),
) -> ParsedStack:
    return ParsedStack(
        schema_version="1.0",
        tool_version="test",
        stack_kind="terraform",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        resources=resources,
        edges=list(edges),
        unknowns=list(unknowns),
        inventory=InventoryStats(files_total=1, files_parsed=1, files_skipped=0),
        warnings=[],
    )


def small_stack() -> ParsedStack:
    """A web instance, a placeholder API group with unknown count and type, and a bucket."""
    placeholder = resource(
        "aws_instance.api[*]",
        "aws_instance",
        {
            "instance_type": AttrValue.unknown("var.api_type has no value"),
            "tag_name": AttrValue.unknown("depends on var.api_type"),
        },
    )
    return make_stack(
        [
            resource("aws_instance.web", attrs={"instance_type": "t9.fictional"}),
            placeholder,
            resource("aws_s3_bucket.media"),
        ],
        unknowns=[
            UnknownRecord(
                address="aws_instance.api[*]",
                attribute="count",
                reason="no value",
                fillable=True,
                variable="api_count",
            ),
            UnknownRecord(
                address="aws_instance.api[*]",
                attribute="instance_type",
                reason="no value",
                fillable=True,
                variable="api_type",
            ),
            UnknownRecord(
                address="aws_instance.api[*]",
                attribute="tag_name",
                reason="no value",
                fillable=True,
                depends_on_vars=["api_type"],
            ),
        ],
        edges=[
            Edge(
                source="aws_instance.api[*]", target="aws_s3_bucket.media", kind=EdgeKind.REFERENCE
            )
        ],
    )


UPLOADS_YAML = """
version: 1
drivers:
  users: {kind: count, value: 100}
actions:
  upload:
    rate: "drivers.users"
    ops: {object_put: 1}
relations:
  - op: object_put
    to: "aws_s3_bucket.media"
"""


def uploads() -> CompiledDefinitions:
    return compile_definitions(UPLOADS_YAML)
