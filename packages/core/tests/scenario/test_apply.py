from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import resource
from support.scenarios import make_stack, scenario_catalog, small_stack

from stackweight.catalog import Catalog
from stackweight.models.values import Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.model import Scenario, ScenarioError


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return scenario_catalog()


def test_baseline_changes_nothing(catalog: Catalog) -> None:
    stack = small_stack()
    graph, excluded = apply_scenario(stack, Scenario(name="baseline", is_baseline=True), catalog)
    assert set(graph.resources) == {r.address for r in stack.resources}
    assert excluded == frozenset()


def test_override_sets_value_and_source(catalog: Catalog) -> None:
    s = Scenario(name="s", overrides={"aws_instance.web": {"instance_type": "m9.fictional"}})
    graph, _ = apply_scenario(small_stack(), s, catalog)
    attr = graph.resources["aws_instance.web"].attributes["instance_type"]
    assert (attr.value, attr.source) == ("m9.fictional", Source.OVERRIDE)


def test_override_placement(catalog: Catalog) -> None:
    s = Scenario(name="s", overrides={"aws_instance.web": {"placement.zone": "us-east-1b"}})
    graph, _ = apply_scenario(small_stack(), s, catalog)
    assert graph.zone_of("aws_instance.web") == "us-east-1b"


def test_toggle_off_excludes(catalog: Catalog) -> None:
    s = Scenario(name="s", toggles={"aws_instance.web": False, "aws_s3_bucket.media": True})
    graph, excluded = apply_scenario(small_stack(), s, catalog)
    assert excluded == frozenset({"aws_instance.web"})
    assert "aws_instance.web" in graph.resources


def test_toggle_group_by_base_address(catalog: Catalog) -> None:
    s = Scenario(
        name="s",
        attribute_fills={"aws_instance.api[*]": {"count": 2}},
        toggles={"aws_instance.api": False},
    )
    _, excluded = apply_scenario(small_stack(), s, catalog)
    assert excluded == frozenset({"aws_instance.api[0]", "aws_instance.api[1]"})


def test_count_fill_expands_placeholder(catalog: Catalog) -> None:
    s = Scenario(name="s", attribute_fills={"aws_instance.api[*]": {"count": 3}})
    graph, _ = apply_scenario(small_stack(), s, catalog)
    api = sorted(a for a in graph.resources if a.startswith("aws_instance.api"))
    assert api == [f"aws_instance.api[{i}]" for i in range(3)]
    sources = {e.source for e in graph.edges if e.target == "aws_s3_bucket.media"}
    assert sources == set(api)


def test_count_override_resizes_group(catalog: Catalog) -> None:
    s = Scenario(
        name="s",
        attribute_fills={"aws_instance.api[*]": {"count": 3}},
        overrides={"aws_instance.api": {"count": 1}},
    )
    graph, _ = apply_scenario(small_stack(), s, catalog)
    assert sorted(a for a in graph.resources if a.startswith("aws_instance.api")) == [
        "aws_instance.api[0]"
    ]


def test_count_grows_indexed_group(catalog: Catalog) -> None:
    stack = make_stack([resource(f"aws_instance.w[{i}]", "aws_instance") for i in range(2)])
    graph, _ = apply_scenario(
        stack, Scenario(name="s", overrides={"aws_instance.w": {"count": 4}}), catalog
    )
    assert sorted(graph.resources) == [f"aws_instance.w[{i}]" for i in range(4)]


@pytest.mark.parametrize("count", [1.5, -1, "3", True])
def test_bad_count_rejected(catalog: Catalog, count: object) -> None:
    s = Scenario(name="s", attribute_fills={"aws_instance.api[*]": {"count": count}})  # type: ignore[dict-item]
    with pytest.raises(ScenarioError, match="count"):
        apply_scenario(small_stack(), s, catalog)


def test_for_each_group_cannot_be_resized(catalog: Catalog) -> None:
    stack = make_stack([resource('aws_instance.w["a"]', "aws_instance")])
    with pytest.raises(ScenarioError, match="for_each"):
        apply_scenario(
            stack, Scenario(name="s", overrides={"aws_instance.w": {"count": 2}}), catalog
        )


def test_count_of_missing_group_rejected(catalog: Catalog) -> None:
    with pytest.raises(ScenarioError, match="no resource group"):
        apply_scenario(
            small_stack(), Scenario(name="s", overrides={"aws_lb.x": {"count": 2}}), catalog
        )


def test_variable_fill_applies_only_to_bare_variable_records(catalog: Catalog) -> None:
    s = Scenario(name="s", variable_fills={"api_count": 2, "api_type": "t9.fictional"})
    graph, _ = apply_scenario(small_stack(), s, catalog)
    api = graph.resources["aws_instance.api[1]"]
    assert api.attributes["instance_type"].value == "t9.fictional"
    assert api.attributes["instance_type"].source is Source.OVERRIDE
    assert api.attributes["tag_name"].is_unknown


def test_attribute_fill_wins_over_variable_fill(catalog: Catalog) -> None:
    s = Scenario(
        name="s",
        variable_fills={"api_count": 1, "api_type": "t9.fictional"},
        attribute_fills={"aws_instance.api[*]": {"instance_type": "m9.fictional"}},
    )
    graph, _ = apply_scenario(small_stack(), s, catalog)
    assert (
        graph.resources["aws_instance.api[0]"].attributes["instance_type"].value == "m9.fictional"
    )


def test_added_resource_gets_prefix_and_override_source(catalog: Catalog) -> None:
    new = resource("aws_instance.cache", attrs={"instance_type": "t9.fictional"})
    graph, _ = apply_scenario(small_stack(), Scenario(name="s", added_resources=[new]), catalog)
    added = graph.resources["added.aws_instance.cache"]
    assert added.attributes["instance_type"].source is Source.OVERRIDE


def test_added_resource_address_collision(catalog: Catalog) -> None:
    new = resource("added.aws_instance.web")
    s = Scenario(name="s", added_resources=[new, new])
    with pytest.raises(ScenarioError, match="already has the address"):
        apply_scenario(small_stack(), s, catalog)


def test_override_of_derived_resource_after_expansion() -> None:
    catalog = Catalog.load_dir(Path(__file__).parent.parent / "fixtures" / "catalog")
    stack = make_stack(
        [
            resource(
                "aws_db_instance.main", attrs={"instance_class": "db.t3.medium", "multi_az": True}
            )
        ]
    )
    s = Scenario(
        name="s", overrides={"aws_db_instance.main#standby": {"placement.zone": "us-east-1c"}}
    )
    graph, _ = apply_scenario(stack, s, catalog)
    assert graph.zone_of("aws_db_instance.main#standby") == "us-east-1c"


@pytest.mark.parametrize(
    "scenario",
    [
        Scenario(name="s", overrides={"aws_lb.missing": {"x": 1}}),
        Scenario(name="s", toggles={"aws_lb.missing": False}),
    ],
)
def test_missing_address_rejected(catalog: Catalog, scenario: Scenario) -> None:
    with pytest.raises(ScenarioError, match="no resource at"):
        apply_scenario(small_stack(), scenario, catalog)


def test_stack_is_not_changed(catalog: Catalog) -> None:
    stack = small_stack()
    before = stack.to_canonical_json()
    s = Scenario(
        name="s",
        attribute_fills={"aws_instance.api[*]": {"count": 3}},
        overrides={"aws_instance.web": {"instance_type": "m9.fictional"}},
    )
    apply_scenario(stack, s, catalog)
    assert stack.to_canonical_json() == before


def test_one_answer_sets_the_region_of_the_whole_stack(catalog: Catalog, tmp_path: Path) -> None:
    text = "Resources: {A: {Type: AWS::S3::Bucket}, B: {Type: AWS::SQS::Queue}}\n"
    (tmp_path / "t.yaml").write_text(text, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    s = Scenario(name="s", variable_fills={"AWS::Region": "eu-west-3"})
    graph, _ = apply_scenario(stack, s, catalog)
    regions = {r.placement.region.value for r in graph.resources.values()}
    assert regions == {"eu-west-3"}


def test_a_variable_reaches_the_region_of_a_provider_block(
    catalog: Catalog, tmp_path: Path
) -> None:
    text = """
        variable "region" {}
        provider "aws" { region = var.region }
        resource "aws_s3_bucket" "media" {}
    """
    (tmp_path / "main.tf").write_text(text, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    s = Scenario(name="s", variable_fills={"region": "eu-west-3"})
    graph, _ = apply_scenario(stack, s, catalog)
    assert graph.resources["aws_s3_bucket.media"].placement.region.value == "eu-west-3"
