"""Working out the copies of a system: a test or staging system with its own total.

A copy is evaluated by itself, never as part of the live system. The load definition names the
live resources, so each name is first replaced by the copy's resource that stands for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from stackweight.estimate.model import UsageMap
from stackweight.history.matching import match_stacks
from stackweight.history.system import (
    aliases,
    copies,
    copy_stack,
    deployment_stack,
    live_stack,
    short_names,
)
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.rename import rename_targets
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

__all__ = ["CopyResult", "copy_definitions", "copy_names", "evaluate_copies"]


@dataclass(frozen=True, slots=True)
class CopyResult:
    """One copy, evaluated.

    Attributes:
        name: The deployment.
        copy_of: The deployment it stands for, or None for the whole live system.
        stack: The copy as a system of its own.
        evaluation: Its cost, and its load when there is a load definition.
    """

    name: str
    copy_of: str | None
    stack: ParsedStack
    evaluation: Evaluation


def copy_names(stack: ParsedStack, name: str) -> dict[str, str]:
    """Return, for each live resource, the copy's resource that stands for it.

    Names without the deployment in front are there too, when only one resource has them.
    """
    deployment = next(d for d in stack.deployments if d.name == name)
    live = live_stack(stack)
    if deployment.copy_of in {d.name for d in live.deployments}:
        live = deployment_stack(live, str(deployment.copy_of))
    names = match_stacks(live, copy_stack(stack, name)).pairs
    also = short_names(stack) | aliases(stack)
    return names | {other: names[to] for other, to in also.items() if to in names}


def copy_definitions(
    stack: ParsedStack, name: str, definitions: CompiledDefinitions
) -> CompiledDefinitions:
    """Return the load definition with the live resources replaced by those of a copy.

    Args:
        stack: The whole system.
        name: The copy.
        definitions: The definition, as written for the live system.
    """
    return rename_targets(definitions, copy_names(stack, name))


def evaluate_copies(
    evaluator: Evaluator,
    stack: ParsedStack,
    scenario: Scenario,
    definitions: CompiledDefinitions | None = None,
    usage: UsageMap | None = None,
) -> Iterator[CopyResult]:
    """Evaluate each copy of a system by itself, under the load of the live one.

    What the scenario changes on single resources of the live system is left out; its load and
    its pricing are kept.

    Args:
        evaluator: Prices the copies.
        stack: The whole system.
        scenario: The scenario.
        definitions: The load definition, as written for the live system.
        usage: Monthly usage entered by hand, by live address or by the copy's own.
    """
    plain = Scenario(name=scenario.name, load_inputs=scenario.load_inputs, pricing=scenario.pricing)
    originals = {d.name: d.copy_of for d in stack.deployments}
    for name in copies(stack):
        own = copy_stack(stack, name)
        names = copy_names(stack, name)
        known = {r.address for r in own.resources}
        by_hand = {names.get(a, a): keys for a, keys in (usage or {}).items()}
        yield CopyResult(
            name=name,
            copy_of=originals[name],
            stack=own,
            evaluation=evaluator.evaluate(
                own,
                plain,
                rename_targets(definitions, names) if definitions is not None else None,
                with_sweep=False,
                with_saturation=False,
                usage={a: keys for a, keys in by_hand.items() if a in known},
            ),
        )
