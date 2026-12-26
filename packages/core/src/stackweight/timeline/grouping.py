"""Which resources work as one group, in what order requests pass them, and their capacity."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import pairwise
from typing import Final

from stackweight.benchmarks.model import CapacityFigure
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.estimate.serving import BY_REQUEST
from stackweight.load.capacity import capacity_for
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.operations import Dimension, Operation
from stackweight.load.routing import RoutingResult
from stackweight.load.targets import resolve_target
from stackweight.load.targets_schema import Target
from stackweight.load.walk import EXTERNAL
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue
from stackweight.pricing.source import InstanceSpec, PriceSource
from stackweight.timeline.dispatch import Dispatch
from stackweight.timeline.dispatch_rules import dispatch_of, with_balancing
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import read_group, spec_of
from stackweight.timeline.links import Links, LoadGraph
from stackweight.timeline.model import Pool, Station
from stackweight.timeline.names import base_of, group_words
from stackweight.timeline.readers.azure_units import shared_units
from stackweight.timeline.rules import beside
from stackweight.timeline.schema import RuntimeDef

__all__ = ["MACHINES", "Grouping", "base_of"]

type _Key = tuple[str, str]
"""The base of a group's addresses, and its type."""

MACHINES: Final = re.compile(
    r"^(aws_(instance|autoscaling_group|db_instance|rds_cluster|rds_cluster_instance|ecs_service"
    r"|elasticache_\w+|eks_node_group|opensearch_domain|redshift_cluster|msk_cluster"
    r"|launch_template|spot_fleet_request|sagemaker_endpoint|apprunner_service|elastic_beanstalk_environment"
    r"|neptune_cluster_instance|docdb_cluster_instance)"
    r"|azurerm_((linux|windows|orchestrated)_)?virtual_machine(_scale_set)?|azurerm_service_plan"
    r"|azurerm_app_service(_plan)?"
    r"|azurerm_(linux|windows)_(web|function)_app|azurerm_function_app\w*|azurerm_\w*(postgresql|mysql|mssql|mariadb|redis)\w*"
    r"|azurerm_kubernetes_cluster_node_pool|azurerm_container_app"
    r"|google_compute_(instance|region_instance)\w*|google_sql_\w+|google_redis_\w+"
    r"|google_container_node_pool|google_cloud_run\w*|google_cloudfunctions2?_function"
    r"|google_alloydb_instance|google_vertex_ai_index_endpoint_deployed_index|google_app_engine_(standard|flexible)_app_version"
    r"|kubernetes_(deployment|stateful_set|daemonset|replica_set|replication_controller|rollout|pod))$"
)
_OWN: Final = frozenset(
    {
        "arn", "availability_zone", "computer_name", "custom_data", "host_name", "hostname", "id",
        "identifier", "instance_id", "key_name", "labels", "name", "network_interface",
        "network_interface_ids", "private_ip", "private_ip_address", "security_groups",
        "subnet_id", "tags", "tags_all", "user_data", "user_data_base64", "volume_tags",
        "vpc_security_group_ids", "zone",
    }
)  # fmt: skip
"""Attributes in which servers that share one job may differ: their names and where they stand."""
_LABELS: Final[Mapping[str, str]] = {
    "cpu_ms_per_s": "CPU",
    "memory_mb": "memory",
    "network_bps": "bandwidth",
    "connections": "connections",
    "disk_io_per_s": "disk operations",
    "disk_bytes_per_s": "disk throughput",
    "queries": "query capacity",
    "api_request_per_s": "requests per second",
    "function_invocation_per_s": "function starts per second",
    "queue_message_per_s": "messages per second",
    "service_call_per_s": "calls per second",
    "object_get_per_s": "reads per second",
    "object_put_per_s": "writes per second",
    "db_read_per_s": "read capacity",
    "request_units_per_s": "request units",
    "db_write_per_s": "write capacity",
    "cache_read_per_s": "reads per second",
    "cache_write_per_s": "writes per second",
}
_UNITS: Final[Mapping[str, str]] = {
    "network_bps": "B/s",
    "disk_bytes_per_s": "B/s",
    "cpu_ms_per_s": "ms/s",
    "memory_mb": "MB",
    "connections": "connections",
}


def _without_own(value: JSONValue) -> JSONValue:
    """Return a value without the names and places of one server, in a fixed order."""
    if isinstance(value, dict):
        return {k: _without_own(value[k]) for k in sorted(value) if k not in _OWN}
    if isinstance(value, list):
        return [_without_own(v) for v in value]
    return value


class Grouping:
    """The stack's loaded resources as pools, and what the router put on them."""

    def __init__(
        self,
        graph: LoadGraph,
        defs: CompiledDefinitions,
        routed: RoutingResult,
        rates: Mapping[str, float],
        benchmarks: BenchmarkSource,
        prices: PriceSource,
        stored: Mapping[str, float],
    ) -> None:
        """Read the runtime settings; see :func:`~stackweight.timeline.build.build_model`."""
        self.graph = graph
        self.defs = defs
        self.routed = routed
        self.rates = {a: r for a, r in rates.items() if r > 0}
        self.benchmarks = benchmarks
        self.prices = prices
        self.stored = stored
        self.links = Links(graph)
        self.names = sorted(self.rates)
        self.position = {a: i for i, a in enumerate(self.names)}
        self.pools: list[Pool] = []
        self.pool_of: dict[str, int] = {}
        self.stations: list[Station] = []
        self.facts: set[str] = set()
        self.gaps: list[tuple[str, str, str]] = []
        self.runtime: dict[str, list[RuntimeDef]] = {}
        for entry in defs.doc.runtime:
            for address in resolve_target(entry.target, graph.resources):
                self.runtime.setdefault(address, []).append(entry)
        clients = defs.doc.clients
        self.service_scv = self._squared(None, "app.service_cv")
        self.wait_scv = self._squared(clients.waits, "app.wait_cv")
        self.resolved: dict[str, list[str]] = {}
        self.connection_limits: dict[int, float] = {}

    def _squared(self, given: float | None, fact_id: str) -> float:
        if given is not None:
            return given * given
        self.facts.add(fact_id)
        return value_of(fact_id) ** 2

    def matched(self, target: Target) -> list[str]:
        """Return the addresses a target matches, looked up once."""
        key = repr(target)
        found = self.resolved.get(key)
        if found is None:
            found = resolve_target(target, self.graph.resources)
            self.resolved[key] = found
        return found

    def first_pool(self, addresses: Iterable[str]) -> int:
        """Return the pool of the first address that has one, or -1."""
        return next((self.pool_of[a] for a in addresses if a in self.pool_of), -1)

    # Pools -----------------------------------------------------------------------------------

    def routes(self) -> dict[str, list[str]]:
        """Return the addresses each action's requests pass, from the client inwards."""
        steps: dict[str, dict[str, list[str]]] = {}
        for hop in self.routed.hops:
            if hop.operation != Operation.API_REQUEST:
                continue
            for action in hop.by_action:
                steps.setdefault(action, {}).setdefault(hop.source, []).append(hop.target)
        out: dict[str, list[str]] = {}
        for action, following in steps.items():
            seen: list[str] = []
            layer = following.get(EXTERNAL, [])
            while layer:
                fresh = [a for a in dict.fromkeys(layer) if a not in seen]
                seen.extend(fresh)
                layer = [t for a in fresh for t in following.get(a, [])]
            out[action] = seen
        return out

    def make_pools(self, routes: Mapping[str, list[str]]) -> dict[str, list[str]]:
        """Group the loaded addresses and order the pools, callers before what they call.

        Returns:
            Where each action is handled.
        """
        loaded: dict[str, set[str]] = {}
        for (address, _), figure in self.routed.demand.items():
            if address in self.graph.resources:
                loaded.setdefault(address, set()).update(figure.by_action)
        members: dict[tuple[str, str], list[str]] = {}
        for address in sorted(loaded):
            resource = self.graph.resources[address]
            shared = shared_units(address, self.links)
            key = (shared, "") if shared is not None else (base_of(address), resource.type)
            members.setdefault(key, []).append(address)
        handled: dict[str, list[str]] = {}
        for action in self.names:
            route = [a for a in routes.get(action, []) if a in loaded]
            doc = self.defs.doc.actions[action]
            plan = self.defs.plans.get(action)
            if doc.runs_on is not None:
                at = [a for a in self.matched(doc.runs_on) if a in self.graph.resources]
            elif plan is not None:
                at = [a for a in self.matched(plan.at) if a in self.graph.resources]
            else:
                at = self._ends(route, action)
            handled[action] = at
        self._join_alike(members, handled)
        for key in self._as_asked(members, loaded, routes, handled):
            self._add_pool(key[0], members[key])
        # A handler that no operation touches (all its work is waiting) still needs a pool.
        for at in handled.values():
            for address in at:
                if address not in self.pool_of:
                    self._add_pool(
                        base_of(address), [a for a in at if base_of(a) == base_of(address)]
                    )
        self._note_shared_plans()
        return handled

    def _as_asked(
        self,
        members: Mapping[_Key, list[str]],
        loaded: Mapping[str, set[str]],
        routes: Mapping[str, list[str]],
        handled: Mapping[str, list[str]],
    ) -> list[_Key]:
        """Order the groups as requests come to them.

        What one group refuses never asks for the next, so whoever asks stands before those it
        asks, and the first it asks before the second, with everything the first one asks itself.
        Groups that no request connects stand in the order of their actions in the definition, and
        only those of one action by their names.
        """
        key_of = {address: key for key, found in members.items() for address in found}
        after: dict[_Key, dict[_Key, None]] = {key: {} for key in sorted(members)}
        written = {action: n for n, action in enumerate(self.defs.doc.actions)}
        turn: dict[_Key, int] = {}
        for action, at in handled.items():
            plan = self.defs.plans.get(action)
            asks: list[str] = []
            if plan is not None:
                asks += [a for step in plan.steps for a in self.matched(step.target)]
                asks += [a for work in plan.awaits for a in handled.get(work.action, ())]
            asks += [a for h in self.defs.handoffs if h.source == action
                     for a in handled.get(h.target, ())]  # fmt: skip
            asks += [a for a in sorted(loaded) if action in loaded[a]]
            before = [a for a in routes.get(action, []) if a not in at]
            layers = [*([a] for a in before), at, [a for a in asks if a not in {*before, *at}]]
            keys = [[key_of[a] for a in layer if a in key_of] for layer in layers]
            for key in (key for layer in keys for key in layer):
                turn[key] = min(turn.get(key, len(written)), written[action])
            for asking, asked in pairwise([layer for layer in keys if layer]):
                for key in asking:
                    after[key].update((other, None) for other in asked if other != key)
        first = after.keys() - {key for asked in after.values() for key in asked}
        ended: dict[_Key, None] = {}
        begun: set[_Key] = set()
        # Those that nobody asks begin; the others are left only where groups ask each other.
        by_turn = sorted(after, key=lambda k: (k in first, turn.get(k, len(written)), k))
        stack = [(key, False) for key in by_turn]
        while stack:
            key, done = stack.pop()
            if done:
                ended[key] = None
            elif key not in begun:
                begun.add(key)
                stack.append((key, True))
                stack.extend((other, False) for other in after[key])
        return list(reversed(ended))

    def _note_shared_plans(self) -> None:
        """Say so where several apps under load run on the instances of one plan."""
        on: dict[str, list[str]] = {}
        for pool in self.pools:
            if pool.group.payer is not None:
                on.setdefault(pool.group.payer, []).append(pool.label)
        for plan, apps in on.items():
            for app in apps if len(apps) > 1 else ():
                others = ", ".join(a for a in apps if a != app)
                why = (
                    f"it shares the instances of {plan} with {others}, and is played alone on them"
                )
                self.gaps.append((app, "cpu_ms_per_s", why))

    def _join_alike(
        self, members: dict[tuple[str, str], list[str]], handled: Mapping[str, list[str]]
    ) -> None:
        """Join servers that are written one by one but share the work of one selector.

        Each request goes to one of them, as in a group made with ``count``.
        """
        shared = list(handled.values())
        for plan in self.defs.plans.values():
            shared += [self.matched(step.target) for step in plan.steps]
        work: dict[str, list[tuple[str, str, str]]] = {}
        for (address, dimension), figure in self.routed.demand.items():
            work.setdefault(address, []).extend(
                (dimension, action, f"{amount:.6g}") for action, amount in figure.by_action.items()
            )
        looks: dict[str, str] = {}
        first_of: dict[tuple[str, str], tuple[str, str]] = {}
        for addresses in sorted({tuple(sorted(found)) for found in shared if len(found) > 1}):
            alike: dict[str, tuple[str, str]] = {}
            for address in addresses:
                resource = self.graph.resources.get(address)
                if resource is None or not MACHINES.match(resource.type):
                    continue
                key = (base_of(address), resource.type)
                key = first_of.get(key, key)
                if key not in members or address not in members[key]:
                    continue
                if address not in looks:
                    looks[address] = self._looks(resource, sorted(work.get(address, ())))
                first = alike.setdefault(looks[address], key)
                if first != key:
                    members[first] = sorted(members[first] + members.pop(key))
                    first_of[key] = first

    def _looks(self, resource: Resource, work: list[tuple[str, str, str]]) -> str:
        """Return what makes a server what it is, and the work that it gets."""
        group = read_group(
            resource.address, self.links, self.prices, self.runtime.get(resource.address, ()), 0.0
        )
        # A group that scales does so by itself.
        alone = resource.address if group.scaling is not None else ""
        given = {
            k: _without_own(v.value)
            for k, v in sorted(resource.attributes.items())
            if k not in _OWN
        }
        entries = [id(entry) for entry in self.runtime.get(resource.address, ())]
        parts = (resource.type, alone, self.graph.region_of(resource.address), given, entries, work)
        return repr(parts)

    def _ends(self, route: list[str], action: str) -> list[str]:
        """Return the last resources on a request's way: those that pass it to nobody."""
        passing = {
            h.source
            for h in self.routed.hops
            if h.operation == Operation.API_REQUEST and action in h.by_action
        }
        ends = [a for a in route if a not in passing]
        kinds = [a for a in ends if MACHINES.match(self.graph.resources[a].type)]
        return kinds or ends

    def _add_pool(self, base: str, addresses: list[str]) -> None:
        groups = [
            read_group(a, self.links, self.prices, self.runtime.get(a, ()), self.stored.get(a, 0.0))
            for a in addresses
        ]
        index = len(self.pools)
        alike = any(base_of(a) != base for a in addresses)
        address = addresses[0] if len(addresses) == 1 or alike else base
        label = group_words(address, addresses)
        group = groups[0]
        shared = shared_units(addresses[0], self.links)
        if shared is not None:
            label, group.payer = shared, shared
        count = sum(g.instances for g in groups)
        if group.scaling is not None:
            count = min(max(count, group.scaling.min), group.scaling.max)
        group.dispatch = self._dispatch(addresses, count)
        if group.dispatch is None and group.concurrency == 1 and BY_REQUEST.match(group.type):
            # An instance with a request gets no other: each goes to one that is free.
            group.dispatch = Dispatch("the platform", "least_requests")
        pool = Pool(label, tuple(addresses), group, count)
        if group.elastic is None or group.elastic.kind == "container":
            pool.workers = group.concurrency
        for entry in self.runtime.get(addresses[0], ()):
            if entry.queue_limit is not None:
                pool.queue_limit = entry.queue_limit
        if group.dispatch is not None:
            self.facts.update(group.dispatch.facts)
            self.gaps.extend((label, "balancing", f"{u.what}: {u.why}")
                             for u in group.dispatch.unread)  # fmt: skip
        self.pools.append(pool)
        for address in addresses:
            self.pool_of[address] = index
        self.gaps.extend((label, "disk_bytes_per_s", note) for note in group.notes)
        self.facts.update(group.facts)
        if group.scaling is not None:
            self.facts.update(group.scaling.facts)
        missed = group.scaling.unread if group.scaling is not None else ()
        for part in (*missed, *beside(addresses[0], self.links)):
            of = f" ({part.source})" if part.source not in (None, *addresses) else ""
            self.gaps.append((label, "scaling", f"{part.what}{of} is not followed: {part.why}"))
        if group.elastic is not None:
            self.facts.update(group.elastic.facts)
            kept = group.elastic.kept
            if kept is not None:
                rule = kept.scaling
                self.facts.update(rule.facts if rule is not None else ())
                for part in (*kept.unread, *(rule.unread if rule is not None else ())):
                    of = f" ({part.source})" if part.source not in (None, *addresses) else ""
                    self.gaps.append((label, "scaling", f"{part.what}{of}: {part.why}"))

    def _dispatch(self, addresses: list[str], count: float) -> Dispatch | None:
        """Return how requests reach a group, from the code and the definition."""
        found = dispatch_of(addresses, self.links, count)
        for entry in self.runtime.get(addresses[0], ()):
            if entry.balancing is not None:
                found = with_balancing(found, entry.balancing, count)
        return found

    # Stations --------------------------------------------------------------------------------

    def spread_of(self, pool: Pool) -> float:
        """Return the squared variation of one piece of work of a pool."""
        spread = self.service_scv
        for entry in self.runtime.get(pool.members[0], ()):
            if entry.variability is not None:
                spread = entry.variability**2
        return spread

    def add_station(self, station: Station) -> int:
        """Add a station to its pool and return its position."""
        index = len(self.stations)
        station.label = station.label or _LABELS.get(station.dimension, station.dimension)
        station.unit = station.unit or _UNITS.get(station.dimension, "per second")
        self.stations.append(station)
        self.pools[station.pool].stations.append(index)
        if station.dimension == Dimension.CPU_MS_PER_S:
            self.pools[station.pool].cpu = index
        if station.fact is not None:
            self.facts.add(station.fact)
        return index

    def figure(self, resource: Resource, dimension: str) -> CapacityFigure | str:
        """Return the library's capacity of a resource, or why there is none."""
        spec: InstanceSpec | None = None
        pool = self.pools[self.pool_of[resource.address]]
        if pool.group.machine is not None:
            region = self.graph.region_of(resource.address)
            spec = spec_of(pool.group.machine, resource.provider, region, self.prices)
        return capacity_for(resource, dimension, spec, self.benchmarks)

    def per_event(
        self, pool: Pool, dimension: str, routed: RoutingResult | None = None
    ) -> dict[int, float]:
        """Return the units one event of each action puts on a dimension of the pool."""
        out: dict[int, float] = {}
        for address in pool.members:
            demand = (routed or self.routed).demand.get((address, dimension))
            if demand is None:
                continue
            for action, amount in demand.by_action.items():
                if action in self.position and amount > 0:
                    i = self.position[action]
                    out[i] = out.get(i, 0.0) + amount / self.rates[action]
        return out

    def calls(self, pool: Pool, operations: Iterable[str]) -> dict[int, float]:
        """Return the calls one event of each action makes to the pool."""
        out: dict[int, float] = {}
        for address in pool.members:
            for op in operations:
                for action, rate in self.routed.op_rates.get((address, op), {}).items():
                    if action in self.position and rate > 0:
                        i = self.position[action]
                        out[i] = out.get(i, 0.0) + rate / self.rates[action]
        return out
