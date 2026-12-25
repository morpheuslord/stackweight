"""The one place where the server calls the core's history engine.

Everything the server knows about deployments, comparisons and merges comes through here, as
plain functions that hold no state, so they can run in a worker thread or another process.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final, Literal

from stackweight.estimate.model import Estimate
from stackweight.history.model import (
    AttributeChange,
    Change,
    ChangeSide,
    Move,
    ResourceChange,
    Step,
    StepKind,
)
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs, resolve_peak_factor
from stackweight.load.engine import LoadResult
from stackweight.load.schema import PEAK_FACTOR_DRIVER
from stackweight.models.parsed_stack import Deployment, ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight_server.history.views import SystemSettingsBody

__all__ = ["Side", "arrange", "content_id", "deployments", "explain", "users_held"]

_NOT_CONTENT: Final = frozenset({"created_at", "tool_version", "schema_version"})


def content_id(
    stack: ParsedStack,
    definitions_yaml: str | None,
    parents: Sequence[str],
    message: str,
    author: str,
    at: datetime,
) -> str:
    """Return the SHA-256 (hex) of everything a recorded version holds."""
    payload = {
        "stack": stack.model_dump(mode="json", exclude=set(_NOT_CONTENT)),
        "definitions": definitions_yaml,
        "parents": list(parents),
        "message": message,
        "author": author,
        "at": at.astimezone(UTC).isoformat(timespec="microseconds"),
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def arrange(stack: ParsedStack, settings: SystemSettingsBody) -> ParsedStack:
    """Return a system with the project's decisions about its deployments applied."""
    found = [
        d.model_copy(
            update={
                "role": settings.roles.get(d.name, "live"),
                "copy_of": settings.copy_of.get(d.name),
            }
        )
        for d in deployments(stack)
    ]
    return stack.model_copy(update={"deployments": found})


def deployments(stack: ParsedStack) -> list[Deployment]:
    """Return a stack's deployments. One read before they had names has one per framework."""
    if stack.deployments:
        return stack.deployments
    frameworks = stack.frameworks or (
        ["terraform", "ansible"] if stack.stack_kind == "mixed" else [stack.stack_kind]
    )
    return [
        Deployment(name="base" if i == 0 else f, root=".", framework=f)
        for i, f in enumerate(frameworks)
    ]


def users_held(
    load: LoadResult | None, definitions: CompiledDefinitions | None, inputs: LoadInputs
) -> tuple[float | None, float | None]:
    """Return the users a system holds and the users its load definition asks for."""
    if load is None or definitions is None:
        return None, None
    counts = {
        n: inputs.driver_values.get(n, d.value)
        for n, d in definitions.doc.drivers.items()
        if d.kind == "count" and n != PEAK_FACTOR_DRIVER
    }
    asked = counts.get("users", next(iter(counts.values())) if len(counts) == 1 else None)
    if asked is None:
        return None, None
    asked *= inputs.scale
    peak = resolve_peak_factor(definitions, inputs)
    full = max(
        (peak / u.holds_until if u.holds_until else u.use_peak for u in load.limits), default=0.0
    )
    return (asked / full if full > 0 else None), asked


@dataclass(frozen=True, slots=True)
class Side:
    """One version to compare: its system and what it was worked out with.

    Attributes:
        stack: The system, with the project's decisions about its deployments applied.
        definitions: Its load definition.
        scenario: The scenario it is looked at under.
        evaluator: Prices with the price list it was recorded with.
        estimate: The estimate that was stored when it was recorded, if there is one.
        load: The load result stored with it.
    """

    stack: ParsedStack
    definitions: CompiledDefinitions | None
    scenario: Scenario
    evaluator: Evaluator
    estimate: Estimate | None = None
    load: LoadResult | None = None


def explain(
    before: Side,
    after: Side,
    *,
    same_inputs: bool = False,
    progress: Callable[[int, int], None] | None = None,
) -> Change:
    """Return everything that differs between two versions, and why the total moved."""
    sides = []
    for i, side in enumerate((before, after)):
        used = after if same_inputs else side
        if side.estimate is not None and not same_inputs:
            sides.append((side.stack, side.estimate, side.load))
        else:
            found = used.evaluator.evaluate(
                side.stack, used.scenario, used.definitions, with_sweep=False
            )
            sides.append((side.stack, found.estimate, found.load))
        if progress is not None:
            progress(i + 1, 2)
    return _difference(sides[0], sides[1], same_inputs)


type _Seen = tuple[ParsedStack, Estimate, LoadResult | None]


def _costs(estimate: Estimate) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for item in estimate.line_items:
        if item.monthly_usd is not None:
            out[item.address] = out.get(item.address, Decimal(0)) + item.monthly_usd
    return out


def _plain(resource: Resource) -> dict[str, JSONValue]:
    return {k: v.value for k, v in resource.attributes.items()}


def _difference(before: _Seen, after: _Seen, same_inputs: bool) -> Change:
    old = {r.address: r for r in before[0].resources}
    new = {r.address: r for r in after[0].resources}
    was, now = _costs(before[1]), _costs(after[1])
    steps: list[Step] = []
    resources: list[ResourceChange] = []
    for address in sorted(old.keys() | new.keys() | was.keys() | now.keys()):
        a, b = old.get(address), new.get(address)
        usd = now.get(address, Decimal(0)) - was.get(address, Decimal(0))
        edits: list[AttributeChange] = []
        kind: StepKind = "follow"
        if a is None and b is not None:
            kind = "add"
        elif b is None and a is not None:
            kind = "remove"
        elif a is not None and b is not None:
            x, y = _plain(a), _plain(b)
            edits = [
                AttributeChange(name=n, before=x.get(n), after=y.get(n))
                for n in sorted(x.keys() | y.keys())
                if x.get(n) != y.get(n)
            ]
            kind = "change" if edits else "follow"
        if kind == "follow" and not usd:
            continue
        shown = b or a
        label = (shown.name if shown is not None else address).replace("_", "-")
        words = {"add": "added", "remove": "removed", "change": "changed"}.get(kind, "moved")
        where = shown.source_ref if shown is not None else None
        step = Step(
            id=f"s{len(steps) + 1}",
            kind=kind,
            address=address if shown is not None else None,
            label=label,
            title=f"{label} {words}",
            why=", ".join(f"{e.name}: {e.before} to {e.after}" for e in edits),
            usd=usd,
            attributes=edits,
            file=where.file if where is not None else None,
            line=where.line if where is not None else None,
            deployment=shown.deployment if shown is not None else None,
        )
        steps.append(step)
        if shown is not None:
            status: Literal["added", "removed", "changed", "follows"] = "follows"
            if kind in ("add", "remove", "change"):
                status = {"add": "added", "remove": "removed", "change": "changed"}[kind]  # type: ignore[assignment]
            resources.append(
                ResourceChange(
                    address=address,
                    label=label,
                    type=shown.type,
                    provider=shown.provider,
                    deployment=shown.deployment,
                    status=status,
                    before_usd=was.get(address) if a is not None else None,
                    after_usd=now.get(address) if b is not None else None,
                    attributes=edits,
                    steps=[step.id],
                )
            )
    return Change(
        before=_side(before),
        after=_side(after),
        delta_usd=after[1].totals.total_usd - before[1].totals.total_usd,
        same_inputs=same_inputs,
        steps=steps,
        resources=resources,
        match=Move(
            matched=len(old.keys() & new.keys()),
            renamed=0,
            only_before=len(old.keys() - new.keys()),
            only_after=len(new.keys() - old.keys()),
        ),
        summary=f"{len(steps)} causes." if steps else "Nothing differs.",
    )


def _side(seen: _Seen) -> ChangeSide:
    stack, estimate, _ = seen
    return ChangeSide(
        total_usd=estimate.totals.total_usd,
        coverage=estimate.coverage.score,
        resources=len(stack.resources),
        unpriced=[],
        frameworks=[d.framework for d in deployments(stack)],
    )
