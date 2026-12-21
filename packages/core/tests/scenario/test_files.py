"""Reading a scenario from a YAML or JSON file."""

from decimal import Decimal

import pytest

from stackweight.estimate.files import InputFileError
from stackweight.scenario.files import load_scenario
from stackweight.scenario.model import Scenario


def test_empty_file_is_the_baseline() -> None:
    assert load_scenario("") == Scenario(name="baseline", is_baseline=True)


def test_scenario_fields_are_read() -> None:
    scenario = load_scenario(
        "name: double users\n"
        "toggles: {aws_s3_bucket.media: false}\n"
        "load_inputs: {driver_values: {users: 2000}, peak_factor: 2.5}\n"
        "pricing: {discount_pct: {aws: 7.1}}\n"
    )
    assert scenario.name == "double users"
    assert scenario.toggles == {"aws_s3_bucket.media": False}
    assert scenario.load_inputs.driver_values == {"users": 2000}
    assert scenario.pricing.discount_pct == {"aws": Decimal("7.1")}


def test_json_is_accepted() -> None:
    assert load_scenario('{"name": "j"}').name == "j"


def test_a_name_is_given_when_missing() -> None:
    assert load_scenario("toggles: {a: false}").name == "scenario"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- a\n", "a scenario file must be a mapping"),
        ("name: x\nunknown_field: 1\n", "unknown_field: Extra inputs are not permitted"),
        ("name: [\n", "not valid YAML or JSON"),
    ],
)
def test_bad_files_are_rejected(text: str, message: str) -> None:
    with pytest.raises(InputFileError, match=message):
        load_scenario(text)
