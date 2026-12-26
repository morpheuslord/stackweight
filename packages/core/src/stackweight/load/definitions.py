"""Compiling and validating definition sets (design sections 10.2 and 10.5).

:func:`compile_definitions` turns definition YAML into :class:`CompiledDefinitions`: the
document, the compiled rate expressions and every amount converted to plain numbers (bytes
as bytes, durations as milliseconds). It checks the YAML shape, CEL compilation and limits,
driver references, operation names, unit consistency and relation cycles, and raises
:class:`DefinitionError` listing every error it found.

:func:`validate_against_graph` checks a compiled set against a scanned stack: targets that
match nothing are warnings (definitions should survive stack changes), and cycles between
matched resources are errors.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pydantic import ValidationError

from stackweight.expr import Expression, ExpressionError, ExprLimits, compile_expression
from stackweight.expr.limits import DEFAULT_LIMITS
from stackweight.load.expand import (
    Awaited,
    Expansion,
    RequestPlan,
    expand_calls,
    expand_request,
)
from stackweight.load.handoff import (
    NO_FIT,
    Fit,
    HandOff,
    chains,
    declared_handoffs,
    message_calls,
)
from stackweight.load.operations import (
    CONCURRENCY_OPERATIONS,
    AmountKind,
    Dimension,
    Operation,
    amount_kind,
    is_operation,
)
from stackweight.load.parts import Part, with_parts
from stackweight.load.relations import (
    cycle_errors,
    handoff_targets,
    relation_targets,
    request_targets,
    timeline_targets,
    validate_against_graph,
)
from stackweight.load.schema import (
    NAME_PATTERN,
    PEAK_FACTOR_DRIVER,
    ActionDef,
    DefinitionDoc,
    DefinitionError,
    Diagnostic,
    HopDef,
    RelationDef,
    Target,
)
from stackweight.load.services_schema import SERVICE_PREFIX
from stackweight.load.targets import target_key
from stackweight.providers import provider_of_type
from stackweight.units import UnitError, parse_ms, parse_size
from stackweight.yamlsafe import YamlLoadError, load_yaml, repeated_keys

__all__ = [
    "CompiledDefinitions",
    "DefinitionError",
    "Diagnostic",
    "Dimension",
    "Operation",
    "compile_definitions",
    "relation_targets",
    "validate_against_graph",
]


@dataclass(frozen=True, slots=True)
class CompiledDefinitions:
    """A checked definition set, ready for the load engine.

    Attributes:
        doc: The parsed document.
        source: The YAML text it was compiled from.
        rates: Each action's compiled ``rate`` expression.
        amounts: Each action's operation amounts per event: counts as numbers, byte
            operations in bytes, ``*_ms`` operations in milliseconds.
        latency_ms: Each action's ``latency_ms`` in milliseconds, or None when not given.
        bytes_each: Each relation's ``bytes_each`` in bytes, by relation index, where set.
        usage: The ``usage`` entries' targets and figures as plain numbers (sizes in bytes).
        generated: Relations made from the actions' requests, after the document's own.
        paths: Where each generated relation comes from in the document.
        factors: For generated relations, the part of the operation's units each takes, by
            index in :attr:`relations`.
        sizes: For steps of a request, the bytes one call sends and receives and whether they
            are assumed, by index in :attr:`relations`.
        call_ms: For steps that run another function, how long one call runs, by index in
            :attr:`relations`.
        plans: The requests with every figure filled in, by action.
        warnings: Problems that did not stop compilation.
        handoffs: Work actions hand to each other, written or shown by the code.
        order: The actions, each after everything that hands it work.
        fit: What the system told about the definition.
        written: The document as it is written; ``doc`` has an action whose requests go to
            several groups in one part for each (:mod:`stackweight.load.parts`).
        parts: Those parts, by name.
    """

    doc: DefinitionDoc
    source: str
    rates: dict[str, Expression]
    amounts: dict[str, dict[str, float]]
    latency_ms: dict[str, float | None] = field(default_factory=dict)
    bytes_each: dict[int, float] = field(default_factory=dict)
    usage: list[tuple[Target, dict[str, float]]] = field(default_factory=list)
    generated: tuple[RelationDef, ...] = ()
    paths: tuple[str, ...] = ()
    factors: dict[int, float] = field(default_factory=dict)
    sizes: dict[int, tuple[float, float, bool]] = field(default_factory=dict)
    call_ms: dict[int, float] = field(default_factory=dict)
    plans: dict[str, RequestPlan] = field(default_factory=dict)
    warnings: list[Diagnostic] = field(default_factory=list)
    handoffs: tuple[HandOff, ...] = ()
    order: tuple[str, ...] = ()
    fit: Fit = NO_FIT
    written: DefinitionDoc | None = None
    parts: dict[str, Part] = field(default_factory=dict)

    @property
    def original(self) -> DefinitionDoc:
        """The document as it is written."""
        return self.written or self.doc

    @property
    def relations(self) -> list[RelationDef]:
        """Every relation the router follows: the document's, then those of requests."""
        return [*self.doc.relations, *self.generated]

    def relation_path(self, index: int) -> str:
        """Return where the relation at ``index`` of :attr:`relations` is in the document."""
        own = len(self.doc.relations)
        return f"relations[{index}]" if index < own else self.paths[index - own]


class _Collector:
    def __init__(self) -> None:
        self.items: list[Diagnostic] = []

    def error(self, path: str, message: str) -> None:
        self.items.append(Diagnostic(level="error", path=path, message=message))

    def warning(self, path: str, message: str) -> None:
        self.items.append(Diagnostic(level="warning", path=path, message=message))

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.level == "error"]


def _schema_path(data: Any, loc: tuple[int | str, ...], missing: bool) -> str:  # noqa: ANN401
    parts: list[str] = []
    current = data
    for part in loc:
        if isinstance(current, dict) and part in current:
            parts.append(f".{part}")
            current = current[part]
        elif isinstance(current, list) and isinstance(part, int) and 0 <= part < len(current):
            parts.append(f"[{part}]")
            current = current[part]
    if missing and loc:
        parts.append(f".{loc[-1]}")
    return "".join(parts).lstrip(".")


def _schema_diagnostics(data: Any, error: ValidationError) -> list[Diagnostic]:  # noqa: ANN401
    seen: dict[str, Diagnostic] = {}
    for item in error.errors(include_url=False):
        path = _schema_path(data, tuple(item["loc"]), item["type"] == "missing")
        if item["type"] == "extra_forbidden":
            message = "unknown field"
        elif item["type"] == "missing":
            message = "required field is missing"
        else:
            message = str(item["msg"]).removeprefix("Value error, ")
        seen.setdefault(path, Diagnostic(level="error", path=path, message=message))
    return list(seen.values())


def _amount(kind: AmountKind, value: int | float | str, op: str) -> float:
    """Convert one operation amount; raise ``ValueError`` with a plain message."""
    if kind == "bytes":
        try:
            return float(parse_size(value))
        except UnitError:
            msg = f"{op} is a byte operation; give a size such as 2KiB, got {value!r}"
            raise ValueError(msg) from None
    if kind == "ms":
        try:
            return parse_ms(value)
        except UnitError:
            msg = f"{op} is a duration operation; give milliseconds such as 40ms, got {value!r}"
            raise ValueError(msg) from None
    if isinstance(value, str):
        try:
            parse_size(value)
        except UnitError:
            msg = f"{op} counts events; give a number, got {value!r}"
        else:
            msg = f"{op} counts events; a size such as {value!r} cannot be used as a count"
        raise ValueError(msg)
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        msg = f"{op} counts events; give a number of zero or more, got {value!r}"
        raise ValueError(msg)
    return float(value)


def _check_drivers(doc: DefinitionDoc, out: _Collector) -> None:
    for name, driver in doc.drivers.items():
        path = f"drivers.{name}"
        if not NAME_PATTERN.match(name):
            out.error(path, "driver names are lower case letters, digits and underscores")
        if driver.per is None:
            continue
        target = doc.drivers.get(driver.per)
        if target is None:
            out.error(f"{path}.per", f"no driver named {driver.per!r}")
        elif target.kind != "count" or driver.per == name:
            out.error(f"{path}.per", f"{driver.per!r} must be a count driver")
    peak = doc.drivers.get(PEAK_FACTOR_DRIVER)
    if peak is not None and peak.kind != "count":
        out.error(f"drivers.{PEAK_FACTOR_DRIVER}", "the peak factor driver must be a count")


def _check_services(doc: DefinitionDoc, out: _Collector) -> None:
    for name, service in doc.services.items():
        path = f"services.{name}"
        if not NAME_PATTERN.match(name):
            out.error(path, "service names are lower case letters, digits and underscores")
        if service.type is not None and provider_of_type(service.type) is None:
            out.error(f"{path}.type", f"no platform has resources of type {service.type!r}")
        if service.price is None and service.kind is not None:
            out.warning(f"{path}.price", "no price is given, so its cost shows as unknown")
    named: list[tuple[Target, str]] = []
    for i, relation in enumerate(doc.relations):
        named.extend(relation_targets(relation, i))
    for action_name, action in doc.actions.items():
        if action.request is not None:
            named.extend(request_targets(action_name, action.request))
        named.extend(handoff_targets(action_name, action))
    named.extend(timeline_targets(doc))
    for target, path in named:
        if not isinstance(target, str) or not target.startswith(SERVICE_PREFIX):
            continue
        name = target.removeprefix(SERVICE_PREFIX)
        if name not in doc.services:
            out.error(path, f"no service named {name!r}")
        elif doc.services[name].resource is not None:
            address = doc.services[name].resource
            out.error(path, f"{name} prices {address}; name that address instead")


def _check_profile(doc: DefinitionDoc, out: _Collector) -> None:
    if doc.load_profile is None:
        return
    for name in doc.load_profile.per_action.keys() - doc.actions.keys():
        out.error(f"load_profile.per_action.{name}", f"no action named {name!r}")


def _compile_rate(
    doc: DefinitionDoc, name: str, source: str, limits: ExprLimits, out: _Collector
) -> Expression | None:
    path = f"actions.{name}.rate"
    try:
        expression = compile_expression(source, limits)
    except ExpressionError as e:
        out.error(path, e.message)
        return None
    ok = True
    for ref in sorted(expression.references):
        parts = ref.split(".")
        if parts[0] != "drivers":
            out.error(path, f"rates may only read drivers; {ref!r} is not a driver")
            ok = False
        elif len(parts) != 2:
            out.error(path, f"read drivers by name, such as drivers.users; got {ref!r}")
            ok = False
        elif parts[1] not in doc.drivers:
            out.error(path, f"no driver named {parts[1]!r}")
            ok = False
    return expression if ok else None


def _check_actions(
    doc: DefinitionDoc, limits: ExprLimits, out: _Collector
) -> tuple[dict[str, Expression], dict[str, dict[str, float]], dict[str, float | None]]:
    rates: dict[str, Expression] = {}
    amounts: dict[str, dict[str, float]] = {}
    latency: dict[str, float | None] = {}
    for name, action in doc.actions.items():
        path = f"actions.{name}"
        expression = _compile_rate(doc, name, action.rate or "0.0", limits, out)
        if expression is not None:
            rates[name] = expression
        converted: dict[str, float] = {}
        for op, value in action.ops.items():
            if not is_operation(op):
                out.error(f"{path}.ops.{op}", f"unknown operation {op!r}")
                continue
            try:
                converted[op] = _amount(amount_kind(op), value, op)
            except ValueError as e:
                out.error(f"{path}.ops.{op}", str(e))
        amounts[name] = converted
        latency[name] = None
        if action.latency_ms is not None:
            try:
                latency[name] = parse_ms(action.latency_ms)
            except UnitError:
                message = f"give a duration such as 40ms, got {action.latency_ms!r}"
                out.error(f"{path}.latency_ms", message)
        elif CONCURRENCY_OPERATIONS & converted.keys():
            out.warning(
                f"{path}.latency_ms",
                "memory_mb and db_connection need latency_ms; they get no demand without it",
            )
    return rates, amounts, latency


@dataclass(slots=True)
class _Requests:
    """What the actions' requests add to the compiled set."""

    generated: list[RelationDef] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    factors: dict[int, float] = field(default_factory=dict)
    sizes: dict[int, tuple[float, float, bool]] = field(default_factory=dict)
    call_ms: dict[int, float] = field(default_factory=dict)
    plans: dict[str, RequestPlan] = field(default_factory=dict)


def _nowhere(action: ActionDef) -> bool:
    """Whether an action's requests go by a url that no stack has been asked about yet."""
    request = action.request
    return request is not None and request.at is None and action.runs_on is None


def _expand_requests(
    doc: DefinitionDoc,
    amounts: dict[str, dict[str, float]],
    latency: dict[str, float | None],
    out: _Collector,
    handoffs: Sequence[HandOff],
    order: Sequence[str],
    fit: Fit,
) -> _Requests:
    """Expand each action's request into operations and relations; see ``load.expand``.

    What hands work over comes after the work it hands over, so that a request that waits for
    another action knows how long that takes.
    """
    found = _Requests()
    expansions: dict[str, Expansion] = {}
    for name in reversed(order):
        action = doc.actions[name]
        mine = [h for h in handoffs if name in (h.source, h.target)]
        calls = message_calls(name, action, mine)
        if action.request is None or _nowhere(action):
            if calls:
                expansions[name] = expand_calls(name, calls)
            continue
        awaits = [
            Awaited(
                h.target,
                h.times
                / h.batch
                * ((latency.get(h.target) or 0.0) + fit.far.get((name, h.target), 0.0)),
                h.share,
                h.times / h.batch,
            )
            for h in mine
            if h.source == name and h.wait
        ]
        expansions[name] = expand_request(
            name, action, doc.services, calls=calls, awaits=awaits, delays=fit.delays
        )
        plan = expansions[name].plan
        if plan is not None and latency.get(name) is None:
            latency[name] = plan.handler_ms
    for name, action in doc.actions.items():
        expansion = expansions.get(name)
        if expansion is None:
            continue
        for op in sorted(expansion.amounts.keys() & amounts[name].keys()):
            out.error(f"actions.{name}.ops.{op}", f"{op} is also in the request; keep one of them")
        amounts[name].update(expansion.amounts)
        first = len(doc.relations) + len(found.generated)
        found.generated.extend(expansion.relations)
        found.paths.extend(expansion.paths)
        for i, factor in enumerate(expansion.factors):
            found.factors[first + i] = factor
        for i, size in expansion.sizes.items():
            found.sizes[first + i] = size
        for i, ms in expansion.call_ms.items():
            found.call_ms[first + i] = ms
        if expansion.plan is not None:
            found.plans[name] = expansion.plan
        for i, step in enumerate(action.request.steps if action.request is not None else []):
            unsized = step.send is None and step.receive is None
            if step.do in ("object_get", "object_put") and unsized:
                path = f"actions.{name}.request.steps[{i}]"
                message = "give 'receive' or 'send'; without a size no data is counted"
                out.warning(path, message)
    return found


_MOST_REACH: Final = 1e12
"""Runs one event may set off, over a whole chain; more is a mistake in the fan-outs."""


def _check_reach(handoffs: Sequence[HandOff], order: Sequence[str], out: _Collector) -> None:
    """Refuse a chain whose fan-outs multiply to more work than anything could do."""
    reach = dict.fromkeys(order, 1.0)
    into: dict[str, list[HandOff]] = {}
    for h in handoffs:
        into.setdefault(h.target, []).append(h)
    for name in order:
        coming = into.get(name, [])
        reach[name] = max(1.0, sum(reach.get(h.source, 0.0) * h.runs for h in coming))
        if reach[name] > _MOST_REACH:
            path = coming[0].path or f"actions.{name}"
            message = f"one event sets off {name} more than {_MOST_REACH:,.0f} times"
            out.error(path, message)
            return


def _hand_over(doc: DefinitionDoc, fit: Fit, out: _Collector) -> tuple[list[HandOff], list[str]]:
    """Check what actions hand to each other and put the actions in order."""
    declared = declared_handoffs(doc)
    for h in declared:
        if h.target not in doc.actions:
            out.error(f"{h.path}.action", f"no action named {h.target!r}")
        elif doc.actions[h.target].runs_on is None:
            message = f"{h.target} is handed work, so say where it runs with 'runs_on'"
            out.error(f"{h.path}.action", message)
    handoffs = [h for h in declared if h.target in doc.actions]
    handoffs += [h for h in fit.inferred if h.target in doc.actions]
    order, circle = chains(doc.actions, handoffs)
    if circle is not None:
        ways = {(h.source, h.target): h.path for h in handoffs}
        path = ways.get((circle[-2], circle[-1]), "") or f"actions.{circle[0]}.then"
        message = f"actions hand work around in a circle: {' -> '.join(circle)}"
        out.error(path, message)
    else:
        _check_reach(handoffs, order, out)
    fed = {h.target for h in handoffs}
    for name, action in doc.actions.items():
        if action.rate is None and name not in fed:
            message = (
                "has no rate and no action hands it work; it runs only when the code shows "
                "what starts it"
            )
            out.warning(f"actions.{name}.rate", message)
    return handoffs, order


def _check_relations(doc: DefinitionDoc, out: _Collector) -> dict[int, float]:
    used = {op for action in doc.actions.values() for op in action.ops}
    bytes_each: dict[int, float] = {}
    for i, relation in enumerate(doc.relations):
        path = f"relations[{i}]"
        if not is_operation(relation.op):
            out.error(f"{path}.op", f"unknown operation {relation.op!r}")
            continue
        if relation.op not in used:
            out.warning(f"{path}.op", f"no action causes {relation.op}")
        for j, name in enumerate(relation.actions or []):
            action = doc.actions.get(name)
            if action is None:
                out.error(f"{path}.actions[{j}]", f"no action named {name!r}")
            elif relation.op not in action.ops:
                out.warning(f"{path}.actions[{j}]", f"{name} causes no {relation.op}")
        if relation.consistency is not None and relation.op not in (
            Operation.DB_READ,
            Operation.DB_WRITE,
        ):
            out.error(f"{path}.consistency", "consistency is for db_read and db_write")
        elif relation.op == Operation.DB_WRITE and relation.consistency not in (
            None,
            "transactional",
        ):
            out.error(f"{path}.consistency", "a write's consistency is 'transactional' or unset")
        if relation.bytes_each is None:
            continue
        if amount_kind(relation.op) == "bytes":
            out.error(f"{path}.bytes_each", f"{relation.op} already carries bytes")
        else:
            try:
                bytes_each[i] = _amount("bytes", relation.bytes_each, "bytes_each")
            except ValueError as e:
                out.error(f"{path}.bytes_each", str(e))
    out.items += cycle_errors(doc.relations, lambda t: [target_key(t)], "relations")
    return bytes_each


def _usage_amount(value: int | float | str) -> float:
    """Convert one usage figure: a number, or a size literal in bytes."""
    if isinstance(value, str):
        try:
            return float(parse_size(value))
        except UnitError:
            msg = f"give a number or a size such as 800GiB, got {value!r}"
            raise ValueError(msg) from None
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        msg = f"give a number of zero or more, got {value!r}"
        raise ValueError(msg)
    return float(value)


def _check_usage(doc: DefinitionDoc, out: _Collector) -> list[tuple[Target, dict[str, float]]]:
    usage: list[tuple[Target, dict[str, float]]] = []
    for i, entry in enumerate(doc.usage):
        path = f"usage[{i}].figures"
        figures: dict[str, float] = {}
        for key, value in entry.figures.items():
            if not NAME_PATTERN.match(key):
                message = "usage keys are lower case letters, digits and underscores"
                out.error(f"{path}.{key}", message)
                continue
            try:
                figures[key] = _usage_amount(value)
            except ValueError as e:
                out.error(f"{path}.{key}", str(e))
        usage.append((entry.target, figures))
    return usage


def _weighted(doc: DefinitionDoc, fit: Fit) -> DefinitionDoc:
    """Give the hops of relations the shares that the code has and the definition leaves out."""
    if not fit.weights:
        return doc
    relations = list(doc.relations)
    for (index, hop), found in fit.weights.items():
        relations[index] = _with_weights(relations[index], hop, dict(found.weights))
    return doc.model_copy(update={"relations": relations})


def _with_weights[H: (RelationDef, HopDef)](hop: H, position: int, weights: dict[str, float]) -> H:
    if position == 0:
        return hop.model_copy(update={"split": "weighted", "weights": weights})
    if hop.then is None:
        return hop
    return hop.model_copy(update={"then": _with_weights(hop.then, position - 1, weights)})


def compile_definitions(
    yaml_text: str, limits: ExprLimits = DEFAULT_LIMITS, *, fit: Fit = NO_FIT
) -> CompiledDefinitions:
    """Parse, check and compile a definition set.

    Args:
        yaml_text: The definition file.
        limits: Limits for the rate expressions.
        fit: What the system it is used with tells about it (:mod:`.fitting`).

    Returns:
        The compiled definitions; warnings are in ``warnings``.

    Raises:
        DefinitionError: With every error found, and the warnings.
    """
    out = _Collector()
    try:
        data = load_yaml(yaml_text)
    except YamlLoadError as e:
        raise DefinitionError([Diagnostic(level="error", path="", message=str(e))]) from None
    if not isinstance(data, dict):
        message = "a definition file is a mapping with version, drivers, actions and relations"
        raise DefinitionError([Diagnostic(level="error", path="", message=message)])
    try:
        doc = DefinitionDoc.model_validate(data)
    except ValidationError as e:
        raise DefinitionError(_schema_diagnostics(data, e)) from None
    for path, line in repeated_keys(yaml_text):
        out.warning(path, f"given twice; only the last one, on line {line}, counts")
    for name in doc.actions:
        if not NAME_PATTERN.match(name):
            message = "action names are lower case letters, digits and underscores"
            out.error(f"actions.{name}", message)
    _check_drivers(doc, out)
    _check_services(doc, out)
    _check_profile(doc, out)
    written = doc
    routes = {name: parts for name, parts in fit.routes.items() if name in doc.actions}
    doc = _weighted(with_parts(doc, routes), fit)
    rates, amounts, latency = _check_actions(doc, limits, out)
    handoffs, order = _hand_over(doc, fit, out)
    if out.errors:  # a circle has no order to work the requests out in
        _check_relations(doc, out)
        _check_usage(doc, out)
        raise DefinitionError(out.items)
    requests = _expand_requests(doc, amounts, latency, out, handoffs, order, fit)
    bytes_each = _check_relations(doc, out)
    usage = _check_usage(doc, out)
    if out.errors:
        raise DefinitionError(out.items)
    return CompiledDefinitions(
        doc=doc,
        source=yaml_text,
        rates=rates,
        amounts=amounts,
        latency_ms=latency,
        bytes_each=bytes_each,
        usage=usage,
        generated=tuple(requests.generated),
        paths=tuple(requests.paths),
        factors=requests.factors,
        sizes=requests.sizes,
        call_ms=requests.call_ms,
        plans=requests.plans,
        warnings=out.items,
        handoffs=tuple(handoffs),
        order=tuple(order),
        fit=fit,
        written=written if doc is not written else None,
        parts={part.name: part for parts in routes.values() for part in parts},
    )
