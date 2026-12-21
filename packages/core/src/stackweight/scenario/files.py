"""Read a scenario from a YAML or JSON file, for the command line.

The file holds the fields of :class:`~stackweight.scenario.model.Scenario`::

    name: double the users
    toggles: {aws_s3_bucket.media: false}
    load_inputs: {driver_values: {users: 2000}, peak_factor: 2.5}
    pricing: {discount_pct: {aws: 10}}

An empty file is the baseline scenario. A file without a name is called ``scenario``.
Numbers under ``pricing`` written with a decimal point are read as exact decimals.
"""

from __future__ import annotations

from typing import Final

from pydantic import ValidationError

from stackweight.estimate.files import (
    InputFileError,
    exact_decimals,
    load_data,
    validation_problems,
)
from stackweight.scenario.model import Scenario

__all__ = ["DEFAULT_NAME", "load_scenario"]

DEFAULT_NAME: Final = "scenario"
"""The name of a scenario whose file gives none."""


def load_scenario(text: str) -> Scenario:
    """Read a scenario file.

    Args:
        text: The file's text.

    Returns:
        The scenario; the baseline for an empty file.

    Raises:
        InputFileError: When the text is not a mapping or does not validate.
    """
    data = load_data(text)
    if data is None:
        return Scenario(name="baseline", is_baseline=True)
    if not isinstance(data, dict):
        msg = "a scenario file must be a mapping"
        raise InputFileError(msg)
    fields = {"name": DEFAULT_NAME, **data}
    if "pricing" in fields:
        fields["pricing"] = exact_decimals(fields["pricing"])
    try:
        return Scenario.model_validate(fields)
    except ValidationError as exc:
        raise InputFileError(validation_problems(exc)) from None
