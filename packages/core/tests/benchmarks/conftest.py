from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source

FIXTURES = Path(__file__).parent.parent / "fixtures" / "benchmarks"


def make_resource(type_: str, region: str | None = "eu-west-1", **attrs: object) -> Resource:
    return Resource(
        address=f"{type_}.x",
        provider="aws",
        type=type_,
        name="x",
        attributes={
            k: AttrValue.unknown("not known")
            if v is None
            else AttrValue(value=v, source=Source.CODE)  # type: ignore[arg-type]
            for k, v in attrs.items()
        },
        placement=Placement(
            region=AttrValue(value=region, source=Source.CODE)
            if region
            else AttrValue.unknown("region not known")
        ),
    )


@pytest.fixture(scope="session")
def library() -> LibraryBenchmarks:
    return LibraryBenchmarks.load_dir(FIXTURES)
