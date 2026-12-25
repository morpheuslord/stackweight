"""Default regions from the project settings fill unknown regions before pricing."""

import uuid
from pathlib import Path

from server_support.scans import parsed_stack

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Source
from stackweight.parsers.regions import DEFAULT_REGION_REASON, apply_default_regions
from stackweight_server.evaluation.evaluator import (
    EvaluationInputs,
    input_hash,
)
from stackweight_server.evaluation.scenario import ScenarioSpec


def _without_region(stack: ParsedStack, address: str) -> ParsedStack:
    resources = []
    for resource in stack.resources:
        if resource.address == address:
            placement = resource.placement.model_copy(
                update={"region": AttrValue.unknown("not set")}
            )
            resource = resource.model_copy(update={"placement": placement})
        resources.append(resource)
    return stack.model_copy(update={"resources": resources})


def test_unknown_region_filled_and_marked_default(tmp_path: Path) -> None:
    stack = _without_region(parsed_stack(tmp_path), "aws_instance.api")
    filled = apply_default_regions(stack, [("aws", "ap-south-1")])
    by_address = {r.address: r for r in filled.resources}
    region = by_address["aws_instance.api"].placement.region
    assert region.value == "ap-south-1"
    assert region.source is Source.DEFAULT
    assert region.reason == DEFAULT_REGION_REASON
    known = by_address["aws_vpc.main"].placement.region
    assert known.value == "us-east-1" and known.source is not Source.DEFAULT
    original = {r.address: r for r in stack.resources}["aws_instance.api"].placement.region
    assert original.is_unknown


def test_other_providers_and_known_regions_untouched(tmp_path: Path) -> None:
    stack = _without_region(parsed_stack(tmp_path), "aws_instance.api")
    assert apply_default_regions(stack, [("gcp", "asia-south1")]) is stack
    assert apply_default_regions(stack, []) is stack
    known = parsed_stack(tmp_path)
    assert apply_default_regions(known, [("aws", "ap-south-1")]) is known


def test_input_hash_names_default_regions_only_when_set() -> None:
    common = {
        "stack_id": uuid.UUID(int=1),
        "scenario": ScenarioSpec(),
        "adjustments": PricingAdjustments(),
        "snapshot_ids": {"aws": "s1"},
        "engine_id": "core/test",
    }
    plain = input_hash(**common, inputs=EvaluationInputs())  # type: ignore[arg-type]
    assert plain == input_hash(**common)  # type: ignore[arg-type]
    one = input_hash(**common, inputs=EvaluationInputs(default_regions=(("aws", "eu-west-1"),)))  # type: ignore[arg-type]
    two = input_hash(**common, inputs=EvaluationInputs(default_regions=(("aws", "us-east-1"),)))  # type: ignore[arg-type]
    assert len({plain, one, two}) == 3
