"""A version to compare, and the causes a comparison is made of."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from stackweight.history.edits import Edit
from stackweight.history.measure import State
from stackweight.history.model import AttributeChange
from stackweight.load.definitions import CompiledDefinitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

__all__ = ["Leg", "Version"]


@dataclass(frozen=True, slots=True)
class Version:
    """One recorded version of a system, with what it was priced with.

    Attributes:
        stack: The assembled system.
        definitions: Its load definition.
        scenario: The scenario it is looked at under.
        evaluator: Prices with the price list the version was recorded with.
        evaluation: What was stored when it was recorded, by whatever release that was. Without
            it the version is priced now.
    """

    stack: ParsedStack
    definitions: CompiledDefinitions | None
    scenario: Scenario
    evaluator: Evaluator
    evaluation: Evaluation | None = None


@dataclass(slots=True)
class Leg:
    """One cause: the systems before and after it."""

    kind: Literal["priced", "price", "load", "edit"]
    before: State
    after: State
    edits: list[Edit] = field(default_factory=list)
    title: str = ""
    why: str = ""
    attributes: list[AttributeChange] = field(default_factory=list)
    undone: bool = False
    """The edits were applied the other way round."""
