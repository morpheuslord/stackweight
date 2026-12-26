"""What the system tells about a load definition that nobody has to write down.

Three things are read from the code before the load is worked out:

- who answers a request and in which shares: the rules of the load balancers
  (:mod:`stackweight.load.routes`);
- what starts what: an event source that reads a queue, a bucket that notifies a function, a
  topic with subscribers, a schedule. An action that has no rate and runs on what is started
  that way gets its work from the actions that put it there;
- how far a call goes: a step that uses something in another region or another cloud waits for
  the network as well (:mod:`stackweight.graph.distance`).

:func:`fitted` returns the definition with all of it filled in. It changes nothing that is written.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Final

from stackweight.graph.build import StackGraph
from stackweight.graph.distance import RoundTrip, round_trip
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.handoff import Fit, HandOff
from stackweight.load.operations import Operation
from stackweight.load.routes import routes_of
from stackweight.load.schedules import runs_per_second
from stackweight.load.targets import resolve_target
from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource

__all__ = ["Trigger", "between", "fitted", "place_of", "places", "puts", "triggers"]

_CLOUDS: Final = frozenset({"aws", "azure", "gcp"})
_MOST_HOPS: Final = 8

_DELIVERIES: Final[Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "aws_lambda_event_source_mapping": (("event_source_arn",), ("function_name",)),
    "aws_s3_bucket_notification": (("bucket",), ("lambda_function", "queue", "topic")),
    "aws_sns_topic_subscription": (("topic_arn",), ("endpoint",)),
    "aws_cloudwatch_event_target": (("rule", "event_bus_name"), ("arn",)),
    "aws_scheduler_schedule": ((), ("target",)),
    "aws_pipes_pipe": (("source",), ("target",)),
    "aws_dynamodb_kinesis_streaming_destination": (("table_name",), ("stream_arn",)),
    "azurerm_eventgrid_event_subscription": (
        ("scope",),
        ("azure_function_endpoint", "storage_queue_endpoint", "service_bus_queue_endpoint_id",
         "service_bus_topic_endpoint_id", "eventhub_endpoint_id", "webhook_endpoint"),
    ),
    "azurerm_eventgrid_system_topic_event_subscription": (
        ("system_topic",),
        ("azure_function_endpoint", "storage_queue_endpoint", "service_bus_queue_endpoint_id",
         "service_bus_topic_endpoint_id", "eventhub_endpoint_id", "webhook_endpoint"),
    ),
    "google_pubsub_subscription": (("topic",), ("push_config", "bigquery_config")),
    "google_storage_notification": (("bucket",), ("topic",)),
    "google_eventarc_trigger": (("transport", "matching_criteria"), ("destination",)),
    "google_cloud_scheduler_job": ((), ("http_target", "pubsub_target")),
}  # fmt: skip
"""Resources that carry events: the settings naming where from, and where to."""

_BOTH_WAYS: Final = frozenset({"google_pubsub_subscription"})
"""Carriers that something may also read from by itself."""
_SCHEDULES: Final = ("schedule_expression", "schedule")
_BATCH: Final = ("batch_size", "maximum_batching_size")
_ASSUMED_BATCH: Final = 1.0
_PUTS: Final = (
    Operation.QUEUE_MESSAGE, Operation.OBJECT_PUT, Operation.PUSH_NOTIFICATION, Operation.DB_WRITE,
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Trigger:
    """Something in the code that starts work.

    Attributes:
        source: Where the event comes from: a queue, a bucket, a topic. Empty for a schedule.
        target: What is started or gets the event.
        by: The resource that joins the two.
        per_s: How often a schedule runs, on average.
        schedule: The schedule as written.
    """

    source: str
    target: str
    by: str
    per_s: float | None = None
    schedule: str | None = None


def _text(resource: Resource, names: tuple[str, ...]) -> str | None:
    for name in names:
        value = resource.attributes.get(name)
        if value is not None and isinstance(value.value, str) and not value.is_unknown:
            return value.value
    return None


def triggers(graph: StackGraph) -> list[Trigger]:
    """Return every event delivery and schedule the code declares."""
    ends: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for edge in graph.edges:
        if edge.kind is not EdgeKind.REFERENCE or edge.attribute is None:
            continue
        found = graph.resources.get(edge.source)
        if found is not None and found.type in _DELIVERIES and edge.target in graph.resources:
            ends[edge.source][edge.attribute].append(edge.target)
    out: list[Trigger] = []
    for address, by_name in ends.items():
        joiner = graph.resources[address]
        froms, tos = _DELIVERIES[joiner.type]
        targets = [t for name in tos for t in by_name.get(name, ())]
        sources = [s for name in froms for s in by_name.get(name, ())]
        schedule = _text(joiner, _SCHEDULES)
        for source in sources:
            rule = graph.resources[source]
            timed = _text(rule, _SCHEDULES) if rule.type == "aws_cloudwatch_event_rule" else None
            for target in targets:
                per_s = runs_per_second(timed) if timed else None
                out.append(Trigger("" if timed else source, target, address, per_s, timed))
        if schedule is not None and not sources:
            per_s = runs_per_second(schedule)
            out += [Trigger("", target, address, per_s, schedule) for target in targets]
        if joiner.type in _BOTH_WAYS:
            out += [Trigger(source, address, address) for source in sources]
    return sorted(out, key=lambda t: (t.source, t.target, t.by))


def place_of(graph: StackGraph, address: str, clouds: Mapping[str, tuple[str, str]]) -> (
    tuple[str, str] | None
):  # fmt: skip
    """Return the cloud and region something runs in, when both are known."""
    given = clouds.get(address)
    if given is not None:
        return given
    resource = graph.resources.get(address)
    region = graph.region_of(address)
    if resource is None or region is None or resource.provider not in _CLOUDS:
        return None
    return resource.provider, region


def between(
    graph: StackGraph, sources: list[str], targets: list[str], clouds: Mapping[str, tuple[str, str]]
) -> RoundTrip | None:
    """Return the round trip between two groups of resources, or None inside one region.

    Members in several regions count alike, so the figure is the average over the pairs; the
    ways that are longest say where it comes from.
    """
    here = {p for a in sources if (p := place_of(graph, a, clouds)) is not None}
    there = {p for a in targets if (p := place_of(graph, a, clouds)) is not None}
    trips = [t for a in sorted(here) for b in sorted(there) if (t := round_trip(a, b)) is not None]
    if not trips:
        return None
    most = max(trips, key=lambda t: t.ms)
    return replace(most, ms=sum(t.ms for t in trips) / (len(here) * len(there)))


def _service_places(defs: CompiledDefinitions) -> dict[str, tuple[str, str]]:
    return {
        f"service.{name}": (service.cloud, service.region)
        for name, service in defs.doc.services.items()
        if service.cloud is not None and service.region is not None
    }


def places(
    defs: CompiledDefinitions, graph: StackGraph, addresses: Iterable[str]
) -> dict[str, tuple[str, str]]:
    """Return the cloud and region of each address, when they are not all in one place."""
    clouds = _service_places(defs)
    found = {a: p for a in sorted(addresses) if (p := place_of(graph, a, clouds)) is not None}
    return found if len(set(found.values())) > 1 else {}


def _delays(defs: CompiledDefinitions, graph: StackGraph) -> dict[tuple[str, int], float]:
    clouds = _service_places(defs)
    out: dict[tuple[str, int], float] = {}
    for name, plan in defs.plans.items():
        handlers = resolve_target(plan.at, graph.resources)
        for i, step in enumerate(plan.steps):
            if step.do == "compute":
                continue
            trip = between(graph, handlers, resolve_target(step.target, graph.resources), clouds)
            if trip is not None:
                out[name, i] = trip.ms
    return out


def _started_by(starts: list[Trigger], wanted: set[str]) -> list[tuple[Trigger, list[Trigger]]]:
    """Walk back from what an action runs on to where its events begin.

    Returns:
        Each first trigger with the way from it to the action.
    """
    into: dict[str, list[Trigger]] = defaultdict(list)
    for trigger in starts:
        into[trigger.target].append(trigger)
    found: list[tuple[Trigger, list[Trigger]]] = []
    ways = [[t] for address in sorted(wanted) for t in into.get(address, ())]
    while ways:
        way = ways.pop()
        first = way[0]
        found.append((first, way))
        if first.source and len(way) < _MOST_HOPS:
            met = {t.source for t in way}
            ways += [[t, *way] for t in into.get(first.source, ()) if t.source not in met]
    return found


def puts(defs: CompiledDefinitions, graph: StackGraph) -> dict[str, list[tuple[str, float]]]:
    """Return what each action puts on each address per event: messages, files, writes."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    named = defaultdict(set)
    for relation in defs.relations:
        for action in relation.actions or ():
            named[relation.op].add(action)
    for index, relation in enumerate(defs.relations):
        if relation.op not in _PUTS or relation.to is None:
            continue
        addresses = resolve_target(relation.to, graph.resources)
        for action, amounts in defs.amounts.items():
            amount = amounts.get(relation.op, 0.0) * defs.factors.get(index, 1.0)
            if amount <= 0 or not relation.applies_to(action, frozenset(named[relation.op])):
                continue
            for address in addresses:
                share = amount / len(addresses)
                out[address][action] = out[address].get(action, 0.0) + share
    return {address: sorted(found.items()) for address, found in out.items()}


def _inferred(defs: CompiledDefinitions, graph: StackGraph) -> list[HandOff]:
    """Return the work the code shows reaching actions that say nothing about their rate."""
    fed = {h.target for h in defs.handoffs if h.path}
    waiting = {
        name: set(resolve_target(action.runs_on, graph.resources))
        for name, action in defs.doc.actions.items()
        if action.rate is None and action.runs_on is not None and name not in fed
    }
    if not waiting:
        return []
    starts = triggers(graph)
    given = puts(defs, graph)
    out: dict[tuple[str, str, str], HandOff] = {}
    for name, addresses in sorted(waiting.items()):
        # A function is started by itself; a server asks for work, so its queue starts it.
        for first, way in _started_by(starts, addresses):
            last = way[-1]
            batch = _batch(graph.resources[last.by])
            reason = _said(way, graph)
            if batch == 1 and first.source:
                reason += ", assumed one message a run"
            if not first.source:
                if first.per_s is not None:
                    out["", name, first.by] = HandOff(
                        "", name, reason=reason, per_s=first.per_s, counted=True
                    )
                continue
            for source, amount in given.get(first.source, ()):
                if source == name:
                    continue
                out[source, name, first.source] = HandOff(
                    source,
                    name,
                    times=amount,
                    batch=batch,
                    through=last.source,
                    reason=reason,
                    way=tuple(t.source for t in way),
                )
    return [out[k] for k in sorted(out)]


def _batch(joiner: Resource) -> float:
    value = joiner.attributes.get("batch_size")
    if value is None or value.is_unknown or not isinstance(value.value, int | float):
        return _ASSUMED_BATCH
    # A batch is the most messages a run may take. With little waiting there is one each, so
    # runs are not assumed to be full unless the code makes them wait to fill up.
    window = joiner.attributes.get("maximum_batching_window_in_seconds")
    waits = window is not None and isinstance(window.value, int | float) and window.value > 0
    return max(1.0, float(value.value)) if waits else _ASSUMED_BATCH


def _said(way: list[Trigger], graph: StackGraph) -> str:
    first = way[0]
    if not first.source:
        return f"{first.by} runs on the schedule {first.schedule}"
    names = [first.source, *(t.target for t in way)]
    short = [re.sub(r"^.*?:", "", n) for n in names if n in graph.resources]
    return " starts ".join(short)


def fitted(defs: CompiledDefinitions, graph: StackGraph) -> CompiledDefinitions:
    """Return ``defs`` with what the system tells about it; the same object when that is nothing.

    Args:
        defs: The compiled definitions, as written.
        graph: The graph they are used on.
    """
    routed = routes_of(defs, graph)
    if routed.routes or routed.weights or routed.notes:
        fit = Fit(routes=routed.routes, weights=routed.weights, notes=tuple(routed.notes))
        defs = _with_fit(defs, fit)
    inferred = _inferred(defs, graph)
    delays = _delays(defs, graph)
    clouds = _service_places(defs)
    far: dict[tuple[str, str], float] = {}
    why: dict[tuple[str, str], str] = {}
    for handoff in (*defs.handoffs, *inferred):
        here, there = (_runs_at(defs, graph, n) for n in (handoff.source, handoff.target))
        trip = between(graph, here, there, clouds)
        if trip is not None:
            far[handoff.source, handoff.target] = trip.ms
            why[handoff.source, handoff.target] = trip.reason
    if not inferred and not delays and not far:
        return defs
    fit = replace(defs.fit, delays=delays, inferred=tuple(inferred), far=far, why=why)
    return defs if fit == defs.fit else _with_fit(defs, fit)


def _with_fit(defs: CompiledDefinitions, fit: Fit) -> CompiledDefinitions:
    data = defs.original.model_dump_json(exclude_unset=True, by_alias=True)
    return replace(compile_definitions(data, fit=fit), source=defs.source)


def _runs_at(defs: CompiledDefinitions, graph: StackGraph, name: str) -> list[str]:
    action = defs.doc.actions.get(name)
    if action is None:
        return []
    at = action.runs_on or (action.request.at if action.request is not None else None)
    return resolve_target(at, graph.resources) if at is not None else []
