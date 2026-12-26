"""What the reports say about the deployments of a system and its copies."""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from stackweight.cli.estimate_table import money
from stackweight.estimate.model import Estimate
from stackweight.history.model import Capacity
from stackweight.history.plain import whole_users
from stackweight.history.words import FRAMEWORK_NAMES, number
from stackweight.models.parsed_stack import Deployment, ParsedStack

__all__ = ["system_lines", "with_copies"]


def _by_deployment(
    stack: ParsedStack, estimate: Estimate
) -> tuple[dict[str | None, Decimal], dict[str | None, set[str]]]:
    """Return what each deployment costs, and which of its resources have a part unpriced."""
    owner = {r.address: r.deployment for r in stack.resources}
    costs: dict[str | None, Decimal] = {}
    gaps: dict[str | None, set[str]] = {}
    for item in estimate.line_items:
        address = item.address.partition("#")[0]
        name = owner.get(address)
        if item.monthly_usd is not None:
            costs[name] = costs.get(name, Decimal(0)) + item.monthly_usd
        else:
            gaps.setdefault(name, set()).add(address)
    return costs, gaps


def _cost(
    name: str, costs: Mapping[str | None, Decimal], gaps: Mapping[str | None, set[str]]
) -> str:
    count = len(gaps.get(name, ()))
    unpriced = f"{count} {'resource has' if count == 1 else 'resources have'} a part not priced"
    if name not in costs:
        return f"not priced ({unpriced})" if count else f"{money(Decimal(0))} USD per month"
    return f"{money(costs[name])} USD per month" + (f" ({unpriced})" if count else "")


def _what(deployment: Deployment) -> str:
    return f"{deployment.name} ({FRAMEWORK_NAMES[deployment.framework]})"


def system_lines(
    stack: ParsedStack,
    live: Estimate,
    others: Mapping[str, Estimate],
    holds: Mapping[str, Capacity | None] | None = None,
) -> list[str]:
    """Return a line for each deployment and each copy; none for a system of one deployment.

    Args:
        stack: The whole system.
        live: The estimate of the live system.
        others: The estimate of each copy.
        holds: What each copy holds, when there is a load.
    """
    if len(stack.deployments) < 2:
        return []
    costs, gaps = _by_deployment(stack, live)
    lines = ["Deployments of the live system:"]
    lines += [
        f"  {_what(d)}: {_cost(d.name, costs, gaps)}" for d in stack.deployments if d.role != "copy"
    ]
    if (shared := costs.get(None, Decimal(0))) != 0:
        lines.append(f"  not on one deployment: {money(shared)} USD per month")
    for d in stack.deployments:
        estimate = others.get(d.name)
        if estimate is None:
            continue
        of = f" of {d.copy_of}" if d.copy_of else ""
        load = ", with the live system's load" if holds is not None else ""
        line = f"Copy{of} {_what(d)}: {money(estimate.totals.total_usd)} USD per month{load}"
        found = holds.get(d.name) if holds is not None else None
        if found is not None and found.holds_users is not None:
            line += f"; holds {number(whole_users(found.holds_users))} users"
        lines.append(f"{line} (not in the total)")
    return lines


def with_copies(text: str, stack: ParsedStack, others: Mapping[str, Any]) -> str:
    """Return a report's JSON with a ``copies`` entry; the same text when there is no copy."""
    if not others:
        return text
    copy_of = {d.name: d.copy_of for d in stack.deployments}
    data = json.loads(text)
    data["copies"] = [
        {"name": name, "copy_of": copy_of.get(name), **report} for name, report in others.items()
    ]
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
