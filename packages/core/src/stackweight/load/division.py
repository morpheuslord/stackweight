"""Load division and usage for pricing (design section 10.4).

The division matrix says how much of each resource's work each action causes: operations
per second at average load, per action and resource. It counts the ``count`` operations a
resource handles as a target, every hop included (an API request counts on the load
balancer and on the instance behind it; a replicated write counts on both copies). Byte,
millisecond and concurrency operations are left out, since they are not operations per
second. The evaluator fills ``usd_per_month`` once the estimate is known.

Usage for pricing turns load figures into the monthly usage keys cost models read, through
the catalog's usage mappings (see the catalog reference), and fills three keys for every type:
``bytes_processed_per_month`` on ``via`` resources, ``stored_bytes_growth_per_month`` where
data is stored and ``changed_bytes_per_month`` where databases are written; the estimate
engine derives storage from the last two (:mod:`stackweight.estimate.derived`). A
definition's ``usage`` figures are added on top and replace the load's figure for the same
resource and key.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Final, Protocol

from pydantic import BaseModel, ConfigDict

from stackweight.catalog import Catalog
from stackweight.estimate.derived import (
    CHANGED_KEY,
    DURATION_KEY,
    GROWTH_KEY,
    REQUEST_BILLED_TYPES,
    SERVING_KEY,
)
from stackweight.estimate.model import LineItem
from stackweight.graph.outside import DECLARED_PRICE, OUTSIDE_TYPE
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.operations import CONCURRENCY_OPERATIONS, Dimension, Operation, amount_kind
from stackweight.load.routing import RoutingResult
from stackweight.load.targets import resolve_target
from stackweight.models.resource import Resource
from stackweight.units import SECONDS_PER_MONTH

__all__ = [
    "BYTES_PROCESSED_KEY",
    "CHANGED_KEY",
    "EVERY",
    "GROWTH_KEY",
    "DivisionMatrix",
    "UsageGraph",
    "cost_weights",
    "counted",
    "definition_usage",
    "division_costs",
    "division_matrix",
    "load_figures",
    "usage_from_load",
    "with_definition_usage",
]

BYTES_PROCESSED_KEY: Final = "bytes_processed_per_month"
"""The usage key ``via`` flows fill on the resource they pass through."""


SENT_DIMENSION: Final = "sent_bytes_per_s"
"""Load figure: bytes a resource sends along every data flow that starts at it."""
RECEIVED_DIMENSION: Final = "received_bytes_per_s"
"""Load figure: bytes a resource receives along every data flow that ends at it."""
CALLS_DIMENSION: Final = "calls_per_s"
"""Load figure: every counted operation a resource handles, added up."""
EVERY: Final = ""
"""In place of an operation: every request of a resource."""
FUNCTION_BYTES_DIMENSION: Final = "function_bytes_per_s"
"""Load figure: bytes that pass between a hosting platform's network and its functions."""


_TIME_KEYS: Final = frozenset({DURATION_KEY, SERVING_KEY, "avg_duration_ms"})
"""Usage figures of work time, which follow how long each action keeps a resource busy."""


class UsageGraph(Protocol):
    """What usage mapping needs from a graph. ``StackGraph`` satisfies it."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...


class DivisionMatrix(BaseModel):
    """Operations per second (and cost) per action and resource.

    Attributes:
        actions: Row labels, sorted.
        resources: Column labels, sorted.
        ops_per_s: ``ops_per_s[i][j]``: operations per second action ``i`` causes on
            resource ``j``, at average load.
        usd_per_month: The same shape in monthly cost, each resource's cost divided by the
            actions' shares of its operations; None until the estimate is known.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    actions: list[str]
    resources: list[str]
    ops_per_s: list[list[float]]
    usd_per_month: list[list[Decimal]] | None = None


def counted(op: str) -> bool:
    """Whether an operation is a number of calls, not bytes, time or concurrency."""
    return amount_kind(op) == "count" and op not in CONCURRENCY_OPERATIONS


def division_matrix(routing: RoutingResult) -> DivisionMatrix:
    """Build the division matrix from the operations each resource handles."""
    cells: dict[tuple[str, str], float] = {}
    for (address, op), by_action in routing.op_rates.items():
        if not counted(op):
            continue
        for action, rate in by_action.items():
            cells[(action, address)] = cells.get((action, address), 0.0) + rate
    actions = sorted({a for a, _ in cells})
    resources = sorted({r for _, r in cells})
    return DivisionMatrix(
        actions=actions,
        resources=resources,
        ops_per_s=[[cells.get((a, r), 0.0) for r in resources] for a in actions],
    )


def division_costs(
    matrix: DivisionMatrix, costs: Mapping[str, Sequence[tuple[Decimal, Mapping[str, float]]]]
) -> DivisionMatrix:
    """Return ``matrix`` with ``usd_per_month`` filled from the parts of each resource's cost.

    Args:
        matrix: The operations per action and resource.
        costs: By address, the parts of its monthly cost, each with what the actions cause of
            it (see :func:`cost_weights`). A part no action causes more than another, or that
            nothing is known about, has no weights: it is divided by the actions' shares of the
            resource's operations. A resource with no entry counts as zero.
    """
    columns = list(zip(*matrix.ops_per_s, strict=True)) if matrix.ops_per_s else []
    usd: list[list[Decimal]] = [[Decimal(0)] * len(matrix.resources) for _ in matrix.actions]
    for j, address in enumerate(matrix.resources):
        column: Sequence[float] = columns[j] if columns else ()
        for cost, weights in costs.get(address, ()):
            shares = [weights.get(action, 0.0) for action in matrix.actions]
            if sum(shares) <= 0:
                shares = list(column)
            total = sum(shares)
            if total <= 0 or cost == 0:
                continue
            for i, share in enumerate(shares):
                usd[i][j] += cost * Decimal(repr(share / total))
    return matrix.model_copy(update={"usd_per_month": usd})


def cost_weights(
    item: LineItem, resource_type: str, routing: RoutingResult, catalog: Catalog
) -> Mapping[str, float]:
    """Return how much of a line item each action causes, in any unit; empty when not known.

    Traffic follows the bytes each action moves between the two ends, and a usage figure the
    load gives follows the demand it is made from. Two actions on one function or bucket then
    each pay for what they do, not half each.
    """
    if item.flow is not None:
        return routing.flow_bytes.get((item.flow.source, item.flow.target), {})
    read = {k.removeprefix("usage.") for k in item.input_sources if k.startswith("usage.")}
    if not read.isdisjoint(_TIME_KEYS):
        worked = routing.demand.get((item.address, Dimension.FUNCTION_MS_PER_S))
        if worked is not None:
            return worked.by_action
        for op in (Operation.FUNCTION_INVOCATION, Operation.API_REQUEST):
            if busy := routing.busy_ms.get((item.address, op)):
                return busy
        return {}
    if len(read) != 1:
        return {}
    (key,) = read
    named = [m.dimension for m in catalog.usage_mappings(resource_type) if m.usage_key == key]
    if len(named) != 1:
        return {}
    (dimension,) = named
    demand = routing.demand.get((item.address, dimension))
    if demand is not None:
        return demand.by_action
    return routing.op_rates.get((item.address, dimension.removesuffix("_per_s")), {})


def load_figures(routing: RoutingResult) -> dict[str, dict[str, float]]:
    """Return the per-resource figures usage mappings can name, at average load.

    Each resource gets its demand dimensions (``storage_bytes`` as growth per month, every
    other one per second), ``<operation>_per_s`` for each operation it handles, and
    ``db_read_units_per_s`` and ``db_write_units_per_s`` for the request units its database
    calls count (see :attr:`~stackweight.load.routing.RoutingResult.request_units`),
    ``sent_bytes_per_s`` and ``received_bytes_per_s`` for the data flows that start and end
    at it, ``calls_per_s`` for every counted operation together, and
    ``function_bytes_per_s`` for the bytes its functions take in and give back.
    """
    out: dict[str, dict[str, float]] = {}
    for (address, dimension), demand in routing.demand.items():
        out.setdefault(address, {})[dimension] = demand.per_s_avg
    for (address, op), by_action in routing.op_rates.items():
        if op in CONCURRENCY_OPERATIONS:
            continue
        figures = out.setdefault(address, {})
        figures[f"{op}_per_s"] = sum(by_action.values())
        if counted(op):
            figures[CALLS_DIMENSION] = figures.get(CALLS_DIMENSION, 0.0) + sum(by_action.values())
    for (address, op), units in routing.request_units.items():
        out.setdefault(address, {})[f"{op}_units_per_s"] = units
    for (address, op), moved in routing.call_bytes.items():
        out.setdefault(address, {})[f"{op}_bytes_per_s"] = moved
    for (address, op), busy in routing.call_ms.items():
        out.setdefault(address, {})[f"{op}_ms_per_s"] = busy
    callers = {(edge.source, edge.target) for edge in routing.edges}
    for flow in routing.flows:
        if flow.source in out:
            figures = out[flow.source]
            sent = flow.bytes_per_month / SECONDS_PER_MONTH
            figures[SENT_DIMENSION] = figures.get(SENT_DIMENSION, 0.0) + sent
        if flow.target in out:
            figures = out[flow.target]
            got = flow.bytes_per_month / SECONDS_PER_MONTH
            figures[RECEIVED_DIMENSION] = figures.get(RECEIVED_DIMENSION, 0.0) + got
        if flow.via in out:
            figures = out[flow.via]
            out_of_caller = (flow.source, flow.via) in callers
            name = RECEIVED_DIMENSION if out_of_caller else SENT_DIMENSION
            figures[name] = figures.get(name, 0.0) + flow.bytes_per_month / SECONDS_PER_MONTH
    for address, behind in _function_bytes(routing).items():
        out.setdefault(address, {})[FUNCTION_BYTES_DIMENSION] = behind
    return out


def _function_bytes(routing: RoutingResult) -> dict[str, float]:
    """Return the bytes per second that pass between a platform's network and its functions.

    On a platform that serves files and runs functions behind one address, only requests that
    call a function carry bytes to and from it: each action's bytes times its function calls
    per request.
    """
    out: dict[str, float] = {}
    for (address, op), calls in routing.op_rates.items():
        if op != Operation.FUNCTION_INVOCATION:
            continue
        arriving = routing.op_rates.get((address, Operation.API_REQUEST), {})
        for name in (Operation.BYTES_IN, Operation.BYTES_OUT):
            for action, moved in routing.op_rates.get((address, name), {}).items():
                called = calls.get(action, 0.0)
                asked = arriving.get(action, 0.0)
                share = min(1.0, called / asked) if asked > 0 else float(called > 0)
                if moved * share > 0:
                    out[address] = out.get(address, 0.0) + moved * share
    return out


def _without_refused(
    figures: dict[str, dict[str, float]], taken: Mapping[tuple[str, str], float]
) -> None:
    """Take what services refused out of their figures.

    The bytes that flows bring are not told apart by operation: they fall as its requests do.
    """
    for (address, op), share in taken.items():
        found = figures.get(address)
        if found is None:
            continue
        asked = found.get(CALLS_DIMENSION, 0.0)
        if op == EVERY:
            figures[address] = {
                d: n if d == Dimension.STORAGE_BYTES else n * share for d, n in found.items()
            }
            continue
        gone = found.get(f"{op}_per_s", 0.0) * (1 - share)
        for name in (f"{op}{part}_per_s" for part in ("", "_units", "_bytes", "_ms")):
            if name in found:
                found[name] *= share
        for name in (CALLS_DIMENSION, SENT_DIMENSION, RECEIVED_DIMENSION):
            if name in found and asked > 0:
                found[name] *= max(1 - gone / asked, 0.0)


def usage_from_load(
    routing: RoutingResult,
    graph: UsageGraph,
    catalog: Catalog,
    taken: Mapping[tuple[str, str], float] | None = None,
) -> dict[str, dict[str, float]]:
    """Turn load figures into monthly usage per resource address.

    Args:
        routing: The routing result.
        graph: The stack graph, for resource types.
        catalog: Supplies the usage mappings.
        taken: The share of its requests that a service didn't refuse, by address and operation
            (:data:`EVERY` for all of them); what it refuses is not paid for.

    Returns:
        Usage key to monthly quantity, per address; a :data:`~stackweight.estimate.model.UsageMap`.
    """
    figures = load_figures(routing)
    _without_refused(figures, taken or {})
    usage: dict[str, dict[str, float]] = {}
    for address in sorted(figures):
        resource = graph.resources.get(address)
        if resource is None:
            continue
        mappings = list(catalog.usage_mappings(resource.type))
        if DECLARED_PRICE in resource.attributes and resource.type != OUTSIDE_TYPE:
            mappings += catalog.usage_mappings(OUTSIDE_TYPE)
        for mapping in mappings:
            value = figures[address].get(mapping.dimension)
            if value is None:
                continue
            keys = usage.setdefault(address, {})
            keys[mapping.usage_key] = keys.get(mapping.usage_key, 0.0) + value * mapping.factor
    for address in sorted(figures):
        resource = graph.resources.get(address)
        if resource is None:
            continue
        mine = figures[address]
        growth = mine.get(Dimension.STORAGE_BYTES, 0.0)
        written = mine.get(f"{Operation.DB_WRITE}_bytes_per_s", 0.0)
        # Function time: the work routed to it as function_ms, else its invocations' latency.
        duration = mine.get(Dimension.FUNCTION_MS_PER_S, 0.0) or mine.get(
            f"{Operation.FUNCTION_INVOCATION}_ms_per_s", 0.0
        )
        serving = mine.get(f"{Operation.API_REQUEST}_ms_per_s", 0.0)
        if growth > 0:
            usage.setdefault(address, {})[GROWTH_KEY] = growth
        if written > 0:
            usage.setdefault(address, {})[CHANGED_KEY] = written * SECONDS_PER_MONTH
        if duration > 0:
            usage.setdefault(address, {})[DURATION_KEY] = duration * SECONDS_PER_MONTH
        if serving > 0 and resource.type in REQUEST_BILLED_TYPES:
            usage.setdefault(address, {})[SERVING_KEY] = serving * SECONDS_PER_MONTH
    via_bytes: dict[str, float] = {}
    for flow in routing.flows:
        if flow.via is not None and flow.via in graph.resources:
            via_bytes[flow.via] = via_bytes.get(flow.via, 0.0) + flow.bytes_per_month
    for via, total in sorted(via_bytes.items()):
        keys = usage.setdefault(via, {})
        keys.setdefault(BYTES_PROCESSED_KEY, total)
    return {a: dict(sorted(k.items())) for a, k in sorted(usage.items())}


def definition_usage(defs: CompiledDefinitions, graph: UsageGraph) -> dict[str, dict[str, float]]:
    """Return the definition's ``usage`` figures by resource address.

    A target that matches several resources gives each of them the figures; a later entry
    replaces an earlier one's figure for the same resource and key.
    """
    out: dict[str, dict[str, float]] = {}
    for target, keys in defs.usage:
        for address in resolve_target(target, graph.resources):
            out.setdefault(address, {}).update(keys)
    return {a: dict(sorted(k.items())) for a, k in sorted(out.items())}


def with_definition_usage(
    usage: Mapping[str, Mapping[str, float]], defs: CompiledDefinitions, graph: UsageGraph
) -> dict[str, dict[str, float]]:
    """Return ``usage`` with the definition's figures added or replacing its own."""
    merged = {address: dict(keys) for address, keys in usage.items()}
    for address, keys in definition_usage(defs, graph).items():
        merged.setdefault(address, {}).update(keys)
    return {a: dict(sorted(k.items())) for a, k in sorted(merged.items())}
